"""The blocks of the screen (screen.py): a line that opens on a click (Item), a paragraph (Para), a step with its work
under it (Section), the box the user writes in (Prompt), text selected and copied with the mouse. From the tiger of
Mario Alviano (branch tiger-pydantic-ai, tiger/tui.py)."""

import difflib
import io
import os
import re
import shutil
import subprocess
import time
from types import SimpleNamespace

from rich.console import Console, Group
from rich.markdown import Heading, Markdown
from rich.padding import Padding
from rich.style import Style
from rich.table import Table
from rich.text import Span, Text
from textual._ansi_sequences import ANSI_SEQUENCES_KEYS
from textual.app import App
from textual.containers import Vertical
from textual.geometry import Offset
from textual.message import Message
from textual.selection import Selection
from textual.widgets import Static, TextArea

from support import highlight

SPINNERS = {  # each kind of work moves its own way
    "waiting": "◜◝◞◟",  # the server reads the prompt
    "thinking": "·✢✳✶✻✽✻✶✳✢",
    "writing": "··••●●••",
    "call": "◐◓◑◒",  # a tool, or an encoding, running
    "step": "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏",  # a folded step running
}
TITLE_CHARS = 110  # of a call's line


def spinner(kind: str, frame: int) -> str:
    return SPINNERS[kind][frame % len(SPINNERS[kind])]


def counted(count: int, word: str) -> str:
    return f"{count:,} {word}" + ("" if count == 1 else "s")


def clock(seconds: float) -> str:
    minutes, seconds = divmod(int(seconds), 60)
    return f"{minutes // 60}:{minutes % 60:02d}:{seconds:02d}" if minutes >= 60 else f"{minutes}:{seconds:02d}"


def short(text: str, room: int = TITLE_CHARS) -> str:
    text = " ".join(text.split())
    return text if len(text) <= room else text[:room - 1] + "…"


def tokens(count: int) -> str:
    return f"{count / 1000:.1f}k" if count >= 1000 else str(count)


def diff_lines(old: str, new: str) -> list[Text]:
    """An edit as Claude Code shows it: the lines removed (red, -) and added (green, +), with the lines kept
    between them (dim)."""
    a, b = old.rstrip("\n").splitlines(), new.rstrip("\n").splitlines()
    shown: list[Text] = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag == "equal":
            shown += [Text(f"  {line}", style="dim") for line in a[i1:i2]]
            continue
        shown += [Text(f"- {line}", style="red") for line in a[i1:i2]]
        shown += [Text(f"+ {line}", style="green") for line in b[j1:j2]]
    return shown


def more(count: int) -> Text:
    return Text(f"… +{count} line{'s' if count != 1 else ''}", style="dim")  # under a program or a change


def under(*parts) -> Group:
    """What goes under a call's line: its ⎿ under the bullet, so that the text after it is under the tool's name."""
    return Group(*parts)


def hang(text: Text) -> Table:
    """A result's line after its ⎿: wrapped under its own start, not under the ⎿."""
    grid = Table.grid()
    grid.add_column(width=2, no_wrap=True)
    grid.add_column(ratio=1)
    grid.add_row(Text("⎿ ", style="dim"), text)
    return grid


def after(*parts) -> Padding:
    """What goes under the ⎿ line, as far in as its text (and the tool's name)."""
    return Padding(Group(*parts), (0, 0, 0, 2))


class LeftHeading(Heading):
    """A heading of the model's markdown: bold, on the left (Rich centres them, h1 in a box)."""

    def __rich_console__(self, console, options):
        text = self.text.copy()
        text.justify = "left"
        text.stylize("bold" if self.tag != "h1" else "bold underline")
        yield text


class Written(Markdown):
    elements = {**Markdown.elements, "heading_open": LeftHeading}


def lines_kept(text: str) -> str:
    """Markdown whose line breaks stay (a model writes one thought per line): each one a hard break, but in fenced
    code (kept as it is) and at the end of a block (a blank line next)."""
    out, fenced = [], False
    lines = text.split("\n")
    for i, line in enumerate(lines):
        if line.lstrip().startswith(("```", "~~~")):
            fenced = not fenced
        elif not fenced and line.strip() and i + 1 < len(lines) and lines[i + 1].strip():
            line = line.rstrip() + "  "  # two spaces: a hard break
        out.append(line)
    return "\n".join(out)


def md(text: str, style: str = "") -> Markdown:
    """What the model wrote (its thinking, its text), as markdown: headings, lists, emphasis, code; its line breaks
    kept."""
    return Written(lines_kept(text), style=style, code_theme="ansi_dark", inline_code_theme="ansi_dark")


RENDER_WIDTH = 100  # the width a block is laid out at before it is on the screen (then: its own, on each resize)


def as_text(renderable, width: int = RENDER_WIDTH) -> Text:
    """A renderable (code, a diff, padding) as one Text with its colours, laid out at width (so that a long line
    wraps under its own indent): Textual selects text only (a drag of the mouse, then ctrl+c to copy)."""
    console = Console(width=max(width, 20), color_system="truecolor", file=io.StringIO(), legacy_windows=False)
    shown = Text()
    for line in console.render_lines(renderable, console.options, pad=False):
        row = Text()
        for segment in line:
            if not segment.control:
                row.append(segment.text, segment.style)
        row.rstrip()
        shown.append_text(row)
        shown.append("\n")
    shown.rstrip()
    return shown


WORD = re.compile(r"[\w.@/'-]+")  # what a double click selects: a name, a number, an atom's name, a path


class Selectable(Static):
    """Text in which a double click selects a word and a triple click a line, and a drag after them selects whole
    words or whole lines (Textual's own select the whole widget and its container, and drag by characters)."""

    _drag: tuple[bool, Offset] | None = None  # a drag by words (False) or lines (True), from this offset
    _moved = False  # the drag moved: the click that ends it selects nothing more
    _unclicked = False  # the first click's toggle undone already (at the second press)
    last_click: tuple[int, float, Offset] | None = None  # of any of them: its chain, when, where on the screen

    def unclick(self) -> None:
        """Undoes what the first click of a double click did (opened or folded it), before the word is selected: the
        word double-clicked is in what was shown before."""

    def selectable_text(self) -> str:
        return str(self._render())

    def _selecting(self) -> bool:
        return self.allow_select and self.screen.allow_select and self.app.ALLOW_SELECT

    def _chain_coming(self, event) -> int:
        """Which click of a chain this press starts (Textual counts the chain at the release: 2 for a double click),
        from the last click, as Textual counts it: at the same place, soon enough."""
        last = Selectable.last_click
        if (last is None or last[2] != event.screen_offset
                or time.monotonic() - last[1] > self.app.CLICK_CHAIN_TIME_THRESHOLD):
            return 1
        return last[0] + 1

    def _on_mouse_down(self, event) -> None:
        self._drag, self._moved, self._unclicked = None, False, False
        if not self._selecting() or (chain := self._chain_coming(event)) < 2:
            return
        if chain == 2:
            self.unclick()
            self._unclicked = True
        if (offset := event.get_content_offset(self)) is None:
            return
        self.screen._selecting, self.screen._select_state = False, None  # not Textual's drag by characters
        self._drag = (chain >= 3, offset)
        self.capture_mouse()
        self.select_between(offset, offset, line=chain >= 3)

    def _on_mouse_move(self, event) -> None:
        if self._drag is None:
            return
        line, anchor = self._drag
        at = event.get_content_offset_capture(self)
        self._moved = self._moved or at != anchor
        self.select_between(anchor, at, line=line)

    def _on_mouse_up(self, event) -> None:
        if self._drag is not None:
            self._drag = None
            self.release_mouse()

    def _on_click(self, event) -> None:  # Textual calls Widget's too, unless the default is prevented
        Selectable.last_click = (event.chain, time.monotonic(), event.screen_offset)
        if event.widget is self and event.chain in (2, 3) and self._selecting():
            event.prevent_default()  # neither Textual's selection nor on_click: nothing opens or folds
            if event.chain == 2 and not self._unclicked:
                self.unclick()
            self._unclicked = False
            if not self._moved and (offset := event.get_content_offset(self)) is not None:
                self.select_between(offset, offset, line=event.chain == 3)

    def select_between(self, one: Offset, other: Offset, line: bool = False) -> None:
        """Selects from one offset (column, line of the text) to the other, widened to whole words, or whole lines;
        offsets outside the text are taken at its start or end."""
        lines = self.selectable_text().split("\n")

        def at(o: Offset) -> tuple[int, int]:
            if o.y < 0:
                return 0, 0
            if o.y >= len(lines):
                return len(lines) - 1, len(lines[-1])
            return o.y, max(0, min(o.x, len(lines[o.y])))

        (y0, x0), (y1, x1) = sorted((at(one), at(other)))
        if line:
            x0, x1 = 0, len(lines[y1].rstrip())
        else:
            first = next((m for m in WORD.finditer(lines[y0]) if m.start() <= x0 < m.end()), None)
            last = next((m for m in WORD.finditer(lines[y1]) if m.start() <= x1 < m.end()), None)
            if (y0, x0) == (y1, x1) and first is None:  # a double click off any word: nothing
                return
            x0 = first.start() if first else x0
            x1 = last.end() if last else x1
        self.screen.selections = {self: Selection(Offset(x0, y0), Offset(x1, y1))}


# alt+enter as a key of its own: a terminal without the kitty keyboard protocol sends it as escape then a carriage return,
# which Textual reads as enter
ANSI_SEQUENCES_KEYS.setdefault("\x1b\r", (SimpleNamespace(value="alt+enter"),))


class Prompt(TextArea):
    """The box where the user writes a note for the model, after a ❯ under a thin line: enter sends;
    alt+enter a new line (ctrl+j too, and shift+enter where the terminal tells it apart); a paste keeps its lines."""

    NEW_LINE = ("alt+enter", "ctrl+j", "shift+enter")

    class Submitted(Message):
        def __init__(self, prompt: "Prompt", value: str):
            super().__init__()
            self.prompt, self.value = prompt, value

    def __init__(self, placeholder: str = "", id: str | None = None):
        super().__init__(id=id, soft_wrap=True, show_line_numbers=False, compact=True, placeholder=placeholder,
                         tab_behavior="focus")

    @property
    def value(self) -> str:
        return self.text

    @value.setter
    def value(self, text: str) -> None:
        self.load_text(text)

    async def _on_key(self, event) -> None:  # before TextArea's own (Textual calls the subclass's first)
        if event.key == "escape" and not getattr(self.app, "stopping", 0):  # out of the box: the keys work (?, x…)
            event.stop()
            event.prevent_default()
            self.screen.AUTO_FOCUS = ""  # (None: the app's) out it stays, also when a panel closes (enter or a click: back in)
            self.screen.set_focus(None)
        elif event.key == "enter":
            event.stop()
            event.prevent_default()
            value, self.value = self.text, ""
            self.post_message(self.Submitted(self, value))
        elif event.key in self.NEW_LINE:
            event.stop()
            event.prevent_default()
            self.insert("\n")


class Item(Selectable):
    """A line that opens on a click: a call (its short form shown under it, the whole when open) or a thought (only
    its line, the reasoning when open)."""

    def __init__(self, title: Text, short=None, whole=None, opened: bool = False, classes: str = ""):
        self.title, self.short, self.whole, self.opened = title, short, whole, opened
        super().__init__(self.content(), classes=("item " + classes).strip())

    def content(self) -> Text:
        shown = self.whole if self.opened and self.whole is not None else self.short
        return as_text(Group(self.title, shown) if shown is not None else self.title, _width(self))

    def on_resize(self) -> None:
        self.refresh_content()

    def refresh_content(self) -> None:
        self.update(self.content())

    def plain(self, width: int = 160) -> str:
        """What it shows, as text."""
        console = Console(width=width, color_system=None, record=True, file=io.StringIO())
        console.print(self.content())
        return console.export_text()

    def set(self, title: Text | None = None, short=None, whole=None) -> None:
        self.title = title if title is not None else self.title
        self.short, self.whole = short if short is not None else self.short, whole if whole is not None else self.whole
        self.refresh_content()

    @property
    def collapsed(self) -> bool:
        return not self.opened

    @collapsed.setter
    def collapsed(self, value: bool) -> None:
        self.opened = not value
        self.refresh_content()

    def selectable_text(self) -> str:
        return self.content().plain

    def unclick(self) -> None:
        self.collapsed = not self.collapsed

    def on_click(self, event) -> None:
        if self.screen.selections or event.chain > 1:  # the end of a drag, or a double click: they select
            return
        self.collapsed = not self.collapsed


def _width(widget) -> int:
    """The columns a widget's content has: its own once laid out, else the default."""
    try:
        return widget.content_region.width or RENDER_WIDTH
    except Exception:  # noqa: BLE001 - not on a screen yet
        return RENDER_WIDTH


class Para(Selectable):
    """A line of text after a mark (● what the model says, ◦ a note): wrapped under its own start."""

    def __init__(self, mark: Text, text, classes: str = "line"):
        self.mark, self.text = mark, text
        super().__init__(self.content(), classes=classes)

    def content(self) -> Text:
        grid = Table.grid()
        grid.add_column(width=len(self.mark.plain), no_wrap=True)
        grid.add_column(ratio=1)
        grid.add_row(self.mark, self.text)
        return as_text(grid, _width(self))

    def selectable_text(self) -> str:
        return self.content().plain

    def on_resize(self) -> None:
        self.update(self.content())



class Clipboard:
    """Text copied to every clipboard within reach: the terminal's (OSC 52, which tmux or the terminal may drop), a
    tool of the system (wl-copy, xclip, xsel, pbcopy), else X's through tkinter (served while the screen is open), and tmux's
    paste buffer."""

    TOOLS = (("WAYLAND_DISPLAY", ["wl-copy"]), ("DISPLAY", ["xclip", "-selection", "clipboard"]),
             ("DISPLAY", ["xsel", "--clipboard", "--input"]), ("", ["pbcopy"]))

    def __init__(self):
        self.tk = None  # the hidden window that owns X's clipboard: kept, as X asks its owner for the text

    def copy(self, app: App, text: str) -> list[str]:
        app.copy_to_clipboard(text)  # the terminal's: no word back on whether it took it
        reached = []
        for env, command in self.TOOLS:
            if (not env or os.environ.get(env)) and shutil.which(command[0]):
                try:
                    subprocess.run(command, input=text, text=True, timeout=3, check=True,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    reached.append("the clipboard")
                    break
                except (OSError, subprocess.SubprocessError):
                    continue
        if not reached and os.environ.get("DISPLAY") and self._tk(text):
            reached.append("the clipboard")
        if os.environ.get("TMUX") and shutil.which("tmux"):
            try:
                subprocess.run(["tmux", "load-buffer", "-w", "-"], input=text, text=True, timeout=3, check=True,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                reached.append("tmux's buffer")
            except (OSError, subprocess.SubprocessError):
                pass
        return reached

    def _tk(self, text: str) -> bool:
        try:
            if self.tk is None:
                import tkinter
                self.tk = tkinter.Tk()
                self.tk.withdraw()
            self.tk.clipboard_clear()
            self.tk.clipboard_append(text)
            self.tk.update()
            return True
        except Exception:  # noqa: BLE001 - no tkinter, no X server reachable
            self.tk = None
            return False

    def serve(self) -> None:
        """X asks the owner of the clipboard for its text: answered on the screen's timer."""
        if self.tk is not None:
            try:
                self.tk.update()
            except Exception:  # noqa: BLE001
                self.tk = None



def numbered(code: str) -> Text:
    """code coloured as the screen colours programs, with dim line numbers, and no background of its own (the pane's
    shows through, uniform: the syntax's "default" one is the terminal's, darker)."""
    text = highlight.syntax(code.rstrip()).highlight(code.rstrip())
    text.style = ""
    styles = ((s, Style.parse(s.style) if isinstance(s.style, str) else s.style) for s in text.spans)
    text.spans = [Span(s.start, s.end, Style(color=style.color, bold=style.bold, italic=style.italic))
                  for s, style in styles if style.color is not None or style.bold or style.italic]
    text.rstrip()
    lines = text.split("\n", allow_blank=True)
    width = len(str(len(lines)))
    return Text("\n").join(Text.assemble((f"{i:>{width}} ", "dim"), line) for i, line in enumerate(lines, 1))


class SectionTitle(Selectable):
    def unclick(self) -> None:
        self.parent.collapsed = not self.parent.collapsed

    def on_click(self, event) -> None:
        if event.chain > 1:  # a double or triple click selects
            return
        self.parent.collapsed = not self.parent.collapsed


class Section(Vertical):
    """A step: its title line, and its work indented under it."""

    def __init__(self, title: str, classes: str = ""):
        self.title_text, self.ended, self._collapsed = title, "", False
        self.started = time.monotonic()
        self.heading = SectionTitle(self.heading_text(), classes="section-title")
        self.body = Vertical(classes="section-body")
        super().__init__(self.heading, self.body, classes=f"section {classes}".strip())

    def heading_text(self, spin: str = "") -> Text:
        """Its title; folded while it runs, a spinner for its mark and how long it has run."""
        if spin and self._collapsed and not self.ended:
            return Text.assemble((f"{spin} ", "bold cyan"), (self.title_text, "bold"),
                                 (f"  running, {clock(time.monotonic() - self.started)}", "dim"))
        mark = "▸" if self._collapsed else "▾"
        return Text(f"{mark} {self.title_text}", style="bold") + Text(self.ended, style="dim")

    def show_title(self) -> None:
        self.heading.update(self.heading_text())

    @property
    def collapsed(self) -> bool:
        return self._collapsed

    @collapsed.setter
    def collapsed(self, value: bool) -> None:
        self._collapsed = value
        self.body.display = not value
        self.show_title()
