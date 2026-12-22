"""tiger's work in a Textual screen (tiger solve, tiger examples, at a terminal), as Claude Code shows its own work.

Each tool call is a line, `● edit(1 line → 1 line)`, coloured by how it went, with its short form under it: an
edit's lines removed and added, the first lines of a program written, the first line of what came back and how many
more (`⎿ 1 of 2 examples pass` ... `+3 lines`). A click on it (or e, for all) shows it whole: the program, every line
of the result, tiger's reminders. The model's reasoning is a line, `✻ thought for 12s`, opened the same way. A
session is a title line with its work indented under it; a session inside it (a subproblem) is indented under the
call that started it, and folds once it ended (a click on its title opens it). At the bottom, one line per session
running says what it does now: the model thinking or writing, or the call running and the examples it checks.

The session runs in a thread of its own and reports to the screen through call_from_thread. When it ends, the
screen stays for browsing until q; then the same lines display.Rich prints are printed to the terminal, so that
its scrollback keeps the record. Ctrl-C stops the session (KeyboardInterrupt in its thread, as at the terminal).
"""

import ctypes
import io
import queue
import random
import difflib
import re
import threading
import time
from pathlib import Path

from rich.console import Console, Group
from rich.markdown import Heading, Markdown
from rich.padding import Padding
from rich.table import Table
from rich.style import Style
from rich.text import Span, Text
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.geometry import Offset
from textual.selection import Selection
from textual.css.query import NoMatches
from textual.screen import ModalScreen
from textual.message import Message
from textual.widgets import Static, TextArea, Tree

from tiger import highlight
from tiger.display import (resumed_title, AGENT_TOOLS, Display, Rich, _split_reminders, call_line,
                           fork as rich_fork)

SPINNER = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"  # a folded session running (at rest: ▸)
# what the line of the reasoning says while the model reasons (a turn keeps its verb): nothing else is playful
REASONING_VERBS = ("pondering", "mulling", "noodling", "untangling", "zigzagging", "musing", "puzzling",
                   "weighing", "chewing on it", "turning it over", "percolating", "brewing", "sifting", "piecing",
                   "tinkering", "deliberating", "ruminating", "sketching", "connecting dots", "wrangling",
                   "unknotting", "simmering", "scheming", "figuring", "reckoning", "cogitating", "contemplating",
                   "hatching", "juggling", "circling")
STILL_AFTER = 60.0  # seconds of reasoning after which the verb says still

SPINNERS = {  # each kind of work moves its own way, and at rest is the same kind of symbol, still
    "waiting": "◜◝◞◟",  # the server reads the prompt (then the thinking takes the block)
    "thinking": "·✢✳✶✻✽✻✶✳✢",  # at rest: ✻ thought for…
    "writing": "··••●●••",  # at rest: ● what the model said
    "call": "◐◓◑◒",  # at rest: ● coloured by its result
    "session": SPINNER,
}


def spinner(kind: str, frame: int) -> str:
    frames = SPINNERS.get(kind, SPINNER)
    return frames[frame % len(frames)]
LIVE_LINES = 12  # the last lines the model thinks or writes, in its block while it does (3 times as many with
# --verbose)
PREVIEW = 4  # lines of a program written, shown under its call before it is opened
DIFF_LINES = 10  # lines of an edit's change, shown under its call before it is opened
STEP = re.compile(r"\bStep (\d+) of (\d+): ([^.\n]+)")  # in a result: the step of the plan written now
STEP_VIEW = re.compile(r"\bStep \d+ of \d+ \([^)\n]*\), on the smallest example")  # what the step derives
ALL_STEPS = re.compile(r"\bAll (\d+) steps are written")
PASSING = re.compile(r"\b(?:(\d+) of (\d+)|All (\d+)) examples pass")  # in a result: how the draft does
OUTCOME_COLOUR = {"done": "green", "ask": "yellow", "waiting": "yellow"}  # any other end: red
TITLE_CHARS = 110  # of a call's line
CHARS_PER_TOKEN = 3.5  # of the tool results sent: to guess how many new tokens the model reads
READ_SPEEDS = 8  # the latest turns whose reading speed (new tokens / seconds to the first token) is kept
STATE_COLOUR = {"working": "cyan", "good": "green", "bad": "red", "warned": "yellow", "plain": "white"}
HELP = (  # the help panel: (keys or click, what it does), in groups separated by None
    ("click", "open or fold a call, a thought or a session"),
    ("e  /  c", "open all  /  fold all"),
    ("ctrl+end", "the bottom (scrolled up, the screen stays where it is)"),
    None,
    ("t", "the tokens: where they went (or click them in the bar)"),
    ("x", "the examples: their state, and the solution or the draft (or click them)"),
    ("m", "the time: where it went (or click the clock)"),
    ("l", "the calls: each tool's (or click them)"),
    ("p", "the plan: its parts, the step written now, the to-do list (or click the step)"),
    ("n", "the subproblems: each one's interface, what its predicates mean, how its parent applies it (or click "
          "the problem's name)"),
    ("s", "the state: every node's files (problem.md, spec, solution, examples, attempts, ...)"),
    None,
    ("the box below", "write to the model: enter sends; alt+enter, a new line"),
    ("esc  /  enter", "out of the box (then the keys here work)  /  back into it (or click it)"),
    None,
    ("drag, ctrl+c", "select text, copy it"),
    ("2 / 3 clicks", "select a word / a line; held and dragged: whole words / whole lines"),
    ("ctrl+c", "stop the session (nothing selected): before its next turn; again: now"),
    ("esc", "go on (after a first ctrl+c)"),
    ("q", "leave (when it ended)"),
    ("?", "this help (or click ? help)"),
)


def _style(line: str) -> str:
    """As display.Rich colours a line of a result."""
    if " fail" in line or "does not run" in line or line.startswith("Not "):
        return "red"
    if ("pass" in line and "fail" not in line) or line.startswith(("Recorded", "Done", "All")):
        return "green"
    return ""


def _klass(line: str) -> str:
    """How a call went, by the first line of its result: some examples passing is a warning."""
    m = PASSING.search(line)
    if m and m[1] and m[1] != m[2]:
        return "bad" if m[1] == "0" else "warned"
    return {"red": "bad", "green": "good"}.get(_style(line), "plain")


def _keys(*keys: str, close: bool = False) -> str:
    """A panel's keys, for its bottom border: "p the draft", then the keys that close it ("esc / x close")."""
    doing = [k for k in keys if " " in k]
    closing = [k for k in keys if " " not in k]
    return " · ".join(doing + ([" / ".join(closing) + " close"] if close and closing else []))


def _n(count: int, word: str) -> str:
    return f"{count:,} {word}" + ("" if count == 1 else "s")


def _clock(seconds: float) -> str:
    minutes, seconds = divmod(int(seconds), 60)
    return f"{minutes // 60}:{minutes % 60:02d}:{seconds:02d}" if minutes >= 60 else f"{minutes}:{seconds:02d}"


def _short(text: str, room: int = TITLE_CHARS) -> str:
    text = " ".join(text.split())
    return text if len(text) <= room else text[:room - 1] + "…"


def _tokens(count: int) -> str:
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


def _more(count: int) -> Text:
    return Text(f"… +{count} line{'s' if count != 1 else ''}", style="dim")  # under a program or a change


def _under(*parts) -> Group:
    """What goes under a call's line: its ⎿ under the bullet, so that the text after it is under the tool's name."""
    return Group(*parts)


def _hang(text: Text) -> Table:
    """A result's line after its ⎿: wrapped under its own start, not under the ⎿."""
    grid = Table.grid()
    grid.add_column(width=2, no_wrap=True)
    grid.add_column(ratio=1)
    grid.add_row(Text("⎿ ", style="dim"), text)
    return grid


def _after(*parts) -> Padding:
    """What goes under the ⎿ line, as far in as its text (and the tool's name)."""
    return Padding(Group(*parts), (0, 0, 0, 2))


class _Heading(Heading):
    """A heading of the model's markdown: bold, on the left (Rich centres them, h1 in a box)."""

    def __rich_console__(self, console, options):
        text = self.text.copy()
        text.justify = "left"
        text.stylize("bold" if self.tag != "h1" else "bold underline")
        yield text


class _Markdown(Markdown):
    elements = {**Markdown.elements, "heading_open": _Heading}


def _lines_kept(text: str) -> str:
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


def _md(text: str, style: str = "") -> Markdown:
    """What the model wrote (its thinking, its text), as markdown: headings, lists, emphasis, code; its line breaks
    kept."""
    return _Markdown(_lines_kept(text), style=style, code_theme="ansi_dark", inline_code_theme="ansi_dark")


WRITTEN = {"ask": ("question", "evidence"), "done": ("reason", "report"), "remember": ("note",)}  # the model's prose
TODO_LINE = re.compile(r"^\[( |>|x)\] (.*)$")  # an item of the to-do list, as the todo tool lists it
TODO_STATUS = {" ": "pending", ">": "in_progress", "x": "done"}


def _todo_line(line: str) -> Text | None:
    """An item of the to-do list in a result ([x] text), marked as the checklist marks it; None for another line."""
    m = TODO_LINE.match(line)
    return checklist([{"text": m[2], "status": TODO_STATUS[m[1]]}]) if m else None


SKILL_START = re.compile(r"^(?:The skill \S+:|.*: the skill `\S+` applies\.)$", re.M)  # a skill's text follows


def _lines(text: str, style: str = "", skill: bool = False) -> list:
    """A result (or a reminder) to show whole: its lines, coloured as display.Rich colours them; a skill's text in it
    (the skill tool's answer, or after the line that says a skill applies) as the markdown it is."""
    if skill:
        return [_md(text.strip())]
    m = SKILL_START.search(text)
    head, tail = (text[:m.end()], text[m.end():]) if m else (text, "")
    lines = [line for line in head.strip().splitlines() if line.strip()]
    shown: list = [Text("\n").join(_todo_line(line) or Text(line, style=style or _style(line))
                                    for line in lines)] if lines else []
    if tail.strip():
        shown.append(_md(tail.strip(), style))
    return shown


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


def _alt_enter() -> None:
    """alt+enter as a key of its own: a terminal without the kitty keyboard protocol sends it as escape then a carriage
    return, which Textual reads as enter (the alt lost)."""
    from types import SimpleNamespace
    from textual._ansi_sequences import ANSI_SEQUENCES_KEYS
    ANSI_SEQUENCES_KEYS.setdefault("\x1b\r", (SimpleNamespace(value="alt+enter"),))


_alt_enter()


class Prompt(TextArea):
    """The box where the user writes (tiger chat, tiger solve), after a ❯ under a thin line: enter sends;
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
        super().__init__(self.content(), classes=("item " + classes).strip())  # built in the session's thread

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
    except Exception:  # noqa: BLE001 - not on a screen yet (built in the session's thread)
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
    tool of the system (wl-copy, xclip, xsel, pbcopy), else X's through tkinter (served while tiger runs), and tmux's
    paste buffer."""

    TOOLS = (("WAYLAND_DISPLAY", ["wl-copy"]), ("DISPLAY", ["xclip", "-selection", "clipboard"]),
             ("DISPLAY", ["xsel", "--clipboard", "--input"]), ("", ["pbcopy"]))

    def __init__(self):
        self.tk = None  # the hidden window that owns X's clipboard: kept, as X asks its owner for the text

    def copy(self, app: App, text: str) -> list[str]:
        import os
        import shutil
        import subprocess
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


class TurnTokens:
    """One turn of a session: what the model read (its prompt) and what it generated, by kind."""

    def __init__(self, session: str, number: int, context: int):
        self.session, self.number, self.context = session, number, context
        self.thinking = self.text = self.total = 0
        self.calls: list[tuple[str, int]] = []  # the tools called, and the length of their arguments
        self.first_token: float | None = None
        self.seconds = 0.0
        self.started, self.answered = time.monotonic(), None  # the turn asked, its answer complete
        self.ran: list[tuple[str, float, str]] = []  # each tool called: how long it ran, its result (_klass)
        self.level = 0  # the session's depth: 0 the root

    def generated(self) -> int:
        """Its tokens: the answer's (the server's count), or what streamed so far of a turn still answering."""
        return max(self.total, self.thinking + self.text)

    def tools(self) -> dict[str, int]:
        """The tokens of the tool calls (the rest of the answer), shared by their arguments' length."""
        rest = max(self.total - self.thinking - self.text, 0)
        size = sum(n for _, n in self.calls)
        shares: dict[str, int] = {}
        for name, n in self.calls:
            shares[name] = shares.get(name, 0) + (round(rest * n / size) if size else rest // len(self.calls))
        return shares


def _numbered(code: str) -> Text:
    """code coloured as the screen colours programs, with dim line numbers, and no background of its own (the pane's
    shows through, uniform: the syntax's "default" one is the terminal's, darker)."""
    text = highlight.syntax(code.rstrip()).highlight(code.rstrip())
    text.style = ""
    styles = ((s, Style.parse(s.style) if isinstance(s.style, str) else s.style) for s in text.spans)
    text.spans = [Span(s.start, s.end, Style(color=style.color, bold=style.bold, italic=style.italic))
                  for s, style in styles if style.color is not None or style.bold or style.italic]
    lines = text.split("\n", allow_blank=True)
    width = len(str(len(lines)))
    return Text("\n").join(Text.assemble((f"{i:>{width}} ", "dim"), line) for i, line in enumerate(lines, 1))


class ExamplesPanel(ModalScreen):
    """The examples of each node, as last checked: pass or not, how long, and why not; under them, scrollable, the
    program of the node checked last: the solution (solution.lp, the best attempt) or, after p, the draft the model
    works on (n: the next node's). esc, x or a click outside closes it."""

    BINDINGS = [Binding("escape", "app.pop_screen", "close"), Binding("x", "app.pop_screen", "close"),
                Binding("q", "app.pop_screen", "close"), Binding("p", "program", "the solution or the draft"),
                Binding("n", "next_node", "the next node's program")]
    DEFAULT_CSS = """
    ExamplesPanel { align: center middle; }
    ExamplesPanel > #frame { width: 120; max-width: 95%; height: 92%; padding: 0 1;
                             background: $panel; border: round $primary; border-title-color: $text-muted;
                             border-subtitle-color: $text-muted; }
    ExamplesPanel #examples { height: auto; max-height: 40vh; padding: 1 1 0 1; }
    ExamplesPanel #which { height: 1; padding: 0 1; }
    ExamplesPanel #code { height: 1fr; background: $surface; padding: 0 1; margin: 0 0 1 0; }
    """
    DETAILS = 3  # lines of a failure's details

    def __init__(self, seen: dict[str, dict], nodes: dict | None = None):
        super().__init__()
        self.seen = seen
        self.nodes = nodes if nodes is not None else {}  # node -> its Node (its files: the program shown)
        self.draft = False  # the draft shown, not the solution
        self.chosen: str | None = None  # the node whose program is shown (n), None: the one checked last
        self.shown: tuple | None = None  # what the program pane shows: redrawn only when it changes (scroll kept)

    def compose(self) -> ComposeResult:
        with Vertical(id="frame") as frame:
            frame.border_title = "The examples, as last checked in this run (by write, edit, check…), failures first"
            with VerticalScroll(id="examples"):
                yield Static(self.render_panel(), id="panel")
            yield Static(id="which")
            with VerticalScroll(id="code"):
                yield Static(id="program")

    def on_mount(self) -> None:
        self.refresh_panel()
        self.set_interval(1.0, self.refresh_panel)

    def on_click(self, event) -> None:
        if event.widget is self:  # outside the frame
            self.app.pop_screen()

    def action_program(self) -> None:
        self.draft = not self.draft
        self.refresh_panel()

    def action_next_node(self) -> None:
        names = [n for n in self.seen if n in self.nodes]
        if names:
            now = self.node_shown()
            self.chosen = names[(names.index(now) + 1) % len(names)] if now in names else names[0]
            self.refresh_panel()

    def refresh_panel(self) -> None:
        try:
            self.query_one("#panel", Static).update(self.render_panel())
            which, code = self.render_program()
            self.query_one("#which", Static).update(which)
            if (key := (self.node_shown(), self.draft, code)) != self.shown:
                self.shown = key
                self.query_one("#program", Static).update(_numbered(code))
            others = len([n for n in self.seen if n in self.nodes]) > 1
            self.query_one("#frame").border_subtitle = _keys(
                f"p the {'solution' if self.draft else 'draft'}", *(["n the next node's"] if others else []),
                "esc", "x", close=True)
        except NoMatches:  # closing
            pass

    def node_shown(self) -> str | None:
        """The node whose program is shown: the one chosen with n, else the one checked last."""
        if self.chosen in self.nodes:
            return self.chosen
        latest = [(max((when for _, when, _ in examples.values()), default=0.0), name)
                  for name, examples in self.seen.items() if name in self.nodes]
        return max(latest)[1] if latest else None

    def render_program(self) -> tuple[Text, str]:
        """The line over the program, and the program: the solution or the draft of the node shown."""
        from tiger.tools import DRAFT
        name = self.node_shown()
        if name is None:
            return Text(""), ""
        node = self.nodes[name]
        try:
            solution = node.solution or ""
            file = node.path / DRAFT
            draft = file.read_text() if file.exists() else ""
        except Exception:  # noqa: BLE001 - the panel never stops the work
            return Text(""), ""
        code, other = (draft, solution) if self.draft else (solution, draft)
        what = "The draft" if self.draft else "The solution (solution.lp, the best attempt)"
        if not code.strip():
            return Text.assemble((what, "bold"), (f" of {name}: none yet", "dim")), ""
        same = (" · the same as the " + ("solution" if self.draft else "draft")) if code == other else ""
        return Text.assemble((what, "bold"), (f" of {name} · {_n(code.count(chr(10)) + 1, 'line')}{same}", "dim")), code

    def render_panel(self):
        parts: list = []
        if not self.seen:
            parts.append(Text("No example checked yet in this run (looking at the solution…)", style="dim"))
        now = time.monotonic()
        for node, examples in self.seen.items():
            rows = sorted(examples.values(), key=lambda e: (e[0].ok, e[0].example))  # failures first
            ok = sum(1 for o, _, _ in rows if o.ok)
            colour = "green" if ok == len(rows) else "red" if ok == 0 else "yellow"
            parts.append(Text.assemble((node, "bold"), "  ", (f"{ok}/{len(rows)} pass", f"bold {colour}")))
            table = Table(box=None, padding=(0, 1), show_header=False)
            table.add_column(no_wrap=True)
            table.add_column(no_wrap=True)
            table.add_column(justify="right", style="dim", no_wrap=True)
            table.add_column(ratio=1)
            for outcome, when, call in rows:
                mark, style = ("✓", "green") if outcome.ok else ("✗", "red") if outcome.status != "timeout" else (
                    "⏱", "yellow")
                why = Text(outcome.reason or "", style="dim" if outcome.ok else "")
                for line in outcome.details[:self.DETAILS] if not outcome.ok else []:
                    why.append("\n" + _short(line, 120), style="dim")
                if not outcome.ok and len(outcome.details) > self.DETAILS:
                    why.append(f"\n… +{len(outcome.details) - self.DETAILS} lines", style="dim")
                table.add_row(Text(f"{mark} {outcome.example}", style=style), Text(outcome.status, style=style),
                              f"{outcome.seconds:.1f}s",
                              why + Text(f"  ({call}, {_clock(now - when)} ago)" if call else "", style="dim"))
            parts += [table, Text("")]
        return Group(*parts)


class PlanPanel(ModalScreen):
    """The root's plan: its parts (what each does, defines, applies), the step written now, and the to-do list as
    the session keeps it. esc, p, q or a click outside closes it."""

    BINDINGS = [Binding("escape", "app.pop_screen", "close"), Binding("p", "app.pop_screen", "close"),
                Binding("q", "app.pop_screen", "close")]
    DEFAULT_CSS = """
    PlanPanel { align: center middle; }
    PlanPanel > VerticalScroll { width: 110; max-width: 95%; height: auto; max-height: 90%; padding: 1 2;
                                 background: $panel; border: round $primary; border-title-color: $text-muted;
                                 border-subtitle-color: $text-muted; }
    """
    MARKS = {"done": ("✓", "green"), "in_progress": ("▸", "bold cyan"), "pending": ("·", "dim")}

    def __init__(self, app):
        super().__init__()
        self.tiger = app

    def compose(self) -> ComposeResult:
        with VerticalScroll() as frame:
            frame.border_title = "The plan"
            frame.border_subtitle = _keys("esc", "p", close=True)
            yield Static(self.render_panel(), id="panel")

    def on_mount(self) -> None:
        self.set_interval(1.0, lambda: self.query_one("#panel", Static).update(self.render_panel()))

    def on_click(self, event) -> None:
        if event.widget is self:  # outside the frame
            self.app.pop_screen()

    def todo(self) -> list[dict]:
        from tiger.tools import todo_items
        try:
            return [i for i in todo_items(self.tiger.root) if isinstance(i, dict)] if self.tiger.root else []
        except Exception:  # noqa: BLE001 - the panel never stops the work
            return []

    VIEW_LINES = 12  # of what the open step derives

    def draft(self) -> str:
        """The program the root's session works on (its draft, else its solution): which templates it applies."""
        from tiger.tools import DRAFT
        root = self.tiger.root
        try:
            file = root.path / DRAFT
            return (file.read_text() if file.exists() else "") or root.solution or ""
        except Exception:  # noqa: BLE001 - the panel never stops the work
            return ""

    def render_panel(self):
        from tiger.templates import CALLED
        kept = self.tiger.plan()
        plan = kept.get("parts") or self.tiger.plan_parts
        stepwise = kept.get("stepwise", bool(plan and self.tiger.step.startswith(("step", "all "))))
        step = kept.get("step", -1) if kept else -1
        if not kept:  # only what the screen saw (a plan of a tiger without state.json)
            m = re.match(r"step (\d+)/", self.tiger.step)
            step = int(m[1]) - 1 if m else len(plan) if self.tiger.step.startswith("all ") else -1
        applied = set(CALLED.findall(self.draft()))
        parts: list = []
        if plan:
            how = ("a split into subproblems" if kept.get("split") else "written step by step" if stepwise
                   else "written whole")
            head = Text.assemble((f"{_n(len(plan), 'part')}, {how}", "bold"))
            if stepwise and 0 <= step < len(plan):
                head.append(f"  ·  step {step + 1} of {len(plan)} open", style="bold cyan")
            elif stepwise and step == len(plan):
                head.append("  ·  every step written", style="bold green")
            about = ([f"a {kept['kind']} problem"] if kept.get("kind") else []) + (
                [f"planned in {Path(str(kept['session'])).name}"] if kept.get("session") else [])
            if about:
                head.append("  ·  " + "  ·  ".join(about), style="dim")
            parts.append(head)
            if kept.get("set_aside"):
                parts.append(Text(f"Set aside: {kept['set_aside']}", style="yellow"))
            if kept.get("kind_refused"):
                parts.append(Text("A first plan named no template: it was refused once, with the templates of "
                                  "this kind of problem", style="dim"))
            table = Table(box=None, padding=(0, 1), show_header=True, header_style="dim", expand=True)
            table.add_column("", no_wrap=True, width=2)
            table.add_column("Part", ratio=3)
            table.add_column("Template", ratio=2)
            table.add_column("Defines", ratio=1)
            for i, p in enumerate(plan):
                done, open_ = stepwise and i < step, stepwise and i == step
                mark = (Text("✓", "green") if done else Text("▸", "bold cyan") if open_ else Text("·", "dim")
                        ) if stepwise else Text("")
                cell = Text.assemble((f"{i + 1}. {p.get('name', '')}", "bold" if open_ or not stepwise else ""))
                if does := " ".join(str(p.get("does", "")).split()):
                    cell.append("\n" + does, style="dim")
                template = " ".join(str(p.get("template") or "").split()).strip('"')
                if template and template.lower() != "none":
                    used = Text.assemble((template, ""), ("\n✓ applied" if template in applied else
                                                          "\nnot applied yet", "green" if template in applied
                                                          else "yellow"))
                else:
                    used = Text("rules of its own", style="dim")
                defines = p.get("defines") or []
                defines = defines if isinstance(defines, list) else [defines]
                table.add_row(mark, cell, used, Text(", ".join(map(str, defines)) or "-", style="dim"))
            parts += [Text(""), table]
            if applied:
                parts += [Text(""), Text.assemble(("The draft applies  ", "bold"),
                                                  (", ".join(sorted(applied)), "green"))]
            if twice := kept.get("twice"):
                parts += [Text(""), Text("Needed more than once", style="bold")]
                parts += [Text(f"· {t}") for t in twice]
            if reason := kept.get("reason"):
                parts += [Text(""), Text("Why this plan", style="bold"), Text(reason, style="dim")]
            if stepwise and 0 <= step < len(plan):
                parts += self.open_step(step, len(plan))
        said = {f"step {i}: {' '.join(str(p.get('name', '')).split())}" for i, p in enumerate(plan, 1)}
        said |= {f"{' '.join(str(p.get('name', '')).split())}: {' '.join(str(p.get('does', '')).split())}"
                 for p in plan} | {f"written once, applied per use: {t}" for t in kept.get("twice") or []}
        todo = [i for i in self.todo() if " ".join(str(i.get("text", "")).split()) not in said]  # shown above
        if todo:
            parts += [Text("")] * bool(parts) + [Text("The to-do list", style="bold")]
            for item in todo:
                mark, style = self.MARKS.get(str(item.get("status")), ("·", "dim"))
                parts.append(Text.assemble((f"{mark} ", style), (str(item.get("text", "")),
                                                                 "" if item.get("status") != "done" else "dim")))
        if not parts:
            parts.append(Text("No plan yet, and no to-do list", style="dim"))
        return Group(*parts)

    def open_step(self, step: int, total: int) -> list:
        """The open step, as the session's results last said it: the templates tiger suggested, what it derives."""
        found: list = []
        brief, view = self.tiger.step_brief, self.tiger.step_view
        if f"Step {step + 1} of {total}:" in brief:
            lines = [x for x in brief.splitlines() if x.startswith(("No template planned", "Other templates",
                                                                    "It applies", "There is no template"))]
            if lines:
                found += [Text(""), Text("Templates for the open step", style="bold")]
                found += [Text(_short(x, 600), style="dim") for x in lines]
        if (m := STEP_VIEW.search(view)) and m[0].startswith(f"Step {step + 1} of {total} "):
            lines = view[m.start():].splitlines()[1:]
            shown = [x for x in lines if x.strip()][:self.VIEW_LINES]
            found += [Text(""), Text("What it derives on the smallest example, at the last change", style="bold")]
            found += [Text(_short(x, 160), style="dim") for x in shown]
            if len([x for x in lines if x.strip()]) > len(shown):
                found.append(Text("…", style="dim"))
        return found


def _artifacts(node) -> list[tuple[str, Path]]:
    """The files and folders of a node worth reading, in the order of its work, with what each is: only those that
    exist. A folder is listed whole under it (TreePanel)."""
    from tiger import node as layout
    from tiger.tools import DRAFT, TODO
    found = [("problem.md", layout.PROBLEM), ("spec.md, the model's specification", layout.SPEC),
             ("solution.lp, the best attempt", layout.SOLUTION), ("the draft", DRAFT), ("the to-do list", TODO),
             ("examples", "examples"), ("holdout", "holdout"),
             ("question.md, to a human", layout.QUESTION), ("answer.md, the human's answers", layout.ANSWERS),
             ("memory.md, notes of every session", layout.MEMORY), ("brief.md, from the parent's session", layout.BRIEF),
             ("report.md, to whoever applies it", layout.REPORT), ("attempts.md, the log", layout.ATTEMPTS),
             ("attempts", layout.ATTEMPT_FOLDER), ("state.json", layout.STATE),
             ("oracle, compare's encoding and generator", layout.ORACLE),
             ("accepted, answers a judge accepted", layout.ACCEPTED)]
    return [(label, node.path / where) for label, where in found if (node.path / where).exists()]


def _meanings(node) -> dict[str, str]:
    """What each predicate of node's interface means (name/arity -> text), as its sessions read it: the spec's
    vocabulary, else a bullet of its text naming it; '' when nothing says (its sessions guess the arguments)."""
    from tiger import spec, splits
    found = {}
    for signature in node.inputs + node.outputs:
        name = signature.split("/")[0]
        meaning = spec.meaning(node, name)
        if not meaning:
            lines = splits.format_lines(node, name)  # its bullets, else (a problem's text) a line naming it
            meaning = lines[0].lstrip("-* ").strip() if lines else ""
        found[signature] = meaning.replace("`", "")
    return found


def _applications(parent, child) -> tuple[str, list[str]]:
    """How parent's program (its solution, else its draft) applies child's template: (which program, the calls,
    each mapping its predicates: "at → state, next → state"); ("", []) when it has no program."""
    from tiger import templates
    from tiger.tools import DRAFT
    for which, code in (("solution", parent.solution or ""),
                        ("draft", (parent.path / DRAFT).read_text() if (parent.path / DRAFT).exists() else "")):
        if not code.strip():
            continue
        try:
            calls = templates.calls(code)
        except Exception:  # noqa: BLE001 - a program that does not parse: its calls by name only
            calls = [(name, []) for name in templates.CALLED.findall(code)]
        found = [", ".join(f"{there} → {here}" for there, here in pairs if there and here and there != here)
                 or "its predicates under their own names" for name, pairs in calls if name == child.template_name]
        return which, found
    return "", []


class SubproblemsPanel(ModalScreen):
    """The subproblems: the root and the nodes under it, the ones a session works on marked; beside, the node under
    the cursor: its interface with what each predicate means (one its text leaves unsaid in red: its sessions guess
    its arguments, and two of them may guess differently), how its parent applies it, its own subproblems, the brief
    from its parent, its report and its text. esc, n, q or a click outside closes it."""

    BINDINGS = [Binding("escape", "app.pop_screen", "close"), Binding("n", "app.pop_screen", "close"),
                Binding("q", "app.pop_screen", "close"), Binding("r", "reload", "read the tree again")]
    DEFAULT_CSS = """
    SubproblemsPanel { align: center middle; }
    SubproblemsPanel > #frame { width: 95%; height: 92%; background: $panel; border: round $primary;
                                border-title-color: $text-muted; border-subtitle-color: $text-muted; }
    SubproblemsPanel #nodes { width: 40; min-width: 26; height: 1fr; background: $panel; }
    SubproblemsPanel #card { width: 1fr; height: 1fr; background: $surface; padding: 0 1; }
    """

    def __init__(self, root, working=lambda: [], seen: dict | None = None):
        super().__init__()
        self.root = root
        self.working = working  # the nodes whose sessions are open, the latest last
        self.seen = seen if seen is not None else {}  # node name -> example -> (outcome, when, call)
        self.shown = None
        self.body = None  # what the card shows

    def compose(self) -> ComposeResult:
        with Horizontal(id="frame") as frame:
            frame.border_title = "The subproblems: interfaces, meanings, applications"
            frame.border_subtitle = _keys("↑↓ a node", "r read again", "esc", "n", close=True)
            yield Tree("subproblems", id="nodes")
            with VerticalScroll(id="card"):
                yield Static(id="node")

    def on_mount(self) -> None:
        self.fill()
        self.query_one("#nodes", Tree).focus()

    def on_click(self, event) -> None:
        if event.widget is self:  # outside the frame
            self.app.pop_screen()

    def action_reload(self) -> None:
        self.shown = None
        self.fill()

    def fill(self) -> None:
        tree = self.query_one("#nodes", Tree)
        tree.clear()
        if self.root is None:
            tree.root.set_label(Text("no tree yet", style="dim"))
            return
        try:
            working = {n.path for n in self.working()}
            latest = self.working()[-1].path if working else self.root.path
        except Exception:  # noqa: BLE001 - the panel never stops the work
            working, latest = set(), self.root.path
        lines = {}

        def add(branch, node):
            solved = (node.path / "solution.lp").exists()
            label = Text.assemble(("✓ " if solved else "· ", "green" if solved else "dim"),
                                  (Rich.name(node).rsplit("/", 1)[-1], "bold"))
            if node.path in working:
                label.append("  ● a session", style="cyan")
            if any(not m for m in _meanings(node).values()):
                label.append("  ?", style="bold red")
            branch.set_label(label)
            branch.data = node
            lines[node.path] = branch
            for child in node.children:
                add(branch.add("", expand=True), child)
        try:
            add(tree.root, self.root)
        except Exception as e:  # noqa: BLE001 - the panel never stops the work
            tree.root.add_leaf(Text(f"cannot read: {e}", style="red"))
        tree.root.expand_all()
        if latest in lines:
            self.call_after_refresh(tree.move_cursor, lines[latest])
            self.show(lines[latest].data)

    def on_tree_node_highlighted(self, event: Tree.NodeHighlighted) -> None:
        self.show(event.node.data)

    def show(self, node) -> None:
        if node is None or node == self.shown:
            return
        self.shown = node
        try:
            self.body = self.card(node)
        except Exception as e:  # noqa: BLE001 - the panel never stops the work
            self.body = Text(f"cannot read {node.path}: {e}", style="red")
        self.query_one("#node", Static).update(self.body)
        self.query_one("#card", VerticalScroll).scroll_home(animate=False)

    def card(self, node) -> Group:
        from tiger import node as layout
        parts: list = []
        solved = node.solution is not None
        examples, holdout = len(node.examples), len(node.holdout)
        checked = self.seen.get(Rich.name(node), {})
        passing = sum(1 for o, _, _ in checked.values() if o.ok)
        parts.append(Text.assemble((node.title, "bold"), (f"  {Rich.name(node)}", "dim")))
        parts.append(Text.assemble(
            ("✓ a solution" if solved else "no solution yet", "green" if solved else "yellow"), " · ",
            _n(examples, "example"), (f" ({passing}/{len(checked)} pass, as last checked)" if checked else "", "dim"),
            *([" · ", _n(holdout, "hidden instance")] if holdout else [])))
        meanings = _meanings(node)
        for kind, signatures in (("Input", node.inputs), ("Output", node.outputs)):
            parts.append(Text(f"\n{kind}" if signatures else f"\n{kind}: none (a check)", style="bold"))
            for signature in signatures:
                meaning = meanings.get(signature, "")
                parts.append(Text.assemble(
                    (f"  {signature}  ", "cyan"),
                    (meaning, "") if meaning else (
                        "no meaning given: its sessions guess what each argument is", "bold red")))
        parent = node.parent
        if parent is not None:
            which, applied = _applications(parent, node)
            parts.append(Text(f"\nApplied by {Rich.name(parent)}", style="bold"))
            if not which:
                parts.append(Text("  its parent has no program yet", style="dim"))
            elif not applied:
                parts.append(Text(f"  not applied in its {which}", style="yellow"))
            for mapping in applied:
                parts.append(Text.assemble((f"  in its {which}: ", "dim"), mapping))
        children = node.children
        if children:
            parts.append(Text("\nIts subproblems", style="bold"))
            for child in children:
                done = child.solution is not None
                parts.append(Text.assemble(
                    ("  ✓ " if done else "  · ", "green" if done else "dim"), (child.path.name, "bold"),
                    (f"  {', '.join(child.inputs) or 'no input'} → {', '.join(child.outputs) or 'a check'}", "dim")))
        for title, where in (("The brief from its parent's session", layout.BRIEF),
                             ("Its report, to whoever applies it", layout.REPORT)):
            file = node.path / where
            if file.exists() and file.read_text().strip():
                parts += [Text(f"\n{title}", style="bold"), _md(file.read_text())]
        parts += [Text("\nIts text (problem.md)", style="bold"), _md(node.description)]
        return Group(*parts)


class TreePanel(ModalScreen):
    """The tree of the root: each node (the root, its subproblems and theirs) with its files (problem.md, the spec,
    the solution and the draft, the examples, the attempts, ...); the file under the cursor shown beside it, markdown
    rendered and programs numbered. r reads the tree again; esc, s, q or a click outside closes it."""

    BINDINGS = [Binding("escape", "app.pop_screen", "close"), Binding("s", "app.pop_screen", "close"),
                Binding("q", "app.pop_screen", "close"), Binding("r", "reload", "read the tree again")]
    DEFAULT_CSS = """
    TreePanel { align: center middle; }
    TreePanel > #frame { width: 95%; height: 92%; background: $panel; border: round $primary;
                         border-title-color: $text-muted; border-subtitle-color: $text-muted; }
    TreePanel #nodes { width: 45; min-width: 30; height: 1fr; background: $panel; }
    TreePanel #right { width: 1fr; height: 1fr; }
    TreePanel #where { height: 1; padding: 0 1; }
    TreePanel #view { height: 1fr; background: $surface; padding: 0 1; }
    """
    LARGEST = 200_000  # characters of a file shown: the start of a longer one

    def __init__(self, root):
        super().__init__()
        self.root = root
        self.shown: Path | None = None
        self.body = None  # what the file pane shows

    def compose(self) -> ComposeResult:
        with Horizontal(id="frame") as frame:
            frame.border_title = "The state: the nodes of the tree and their files"
            frame.border_subtitle = _keys("↑↓ a file", "enter open/fold", "r read again", "esc", "s", close=True)
            yield Tree("tree", id="nodes")
            with Vertical(id="right"):
                yield Static(id="where")
                with VerticalScroll(id="view"):
                    yield Static(id="file")

    def on_mount(self) -> None:
        self.fill()
        self.query_one("#nodes", Tree).focus()

    def on_click(self, event) -> None:
        if event.widget is self:  # outside the frame
            self.app.pop_screen()

    def action_reload(self) -> None:
        self.fill()

    def fill(self) -> None:
        tree = self.query_one("#nodes", Tree)
        tree.clear()
        if self.root is None:
            tree.root.set_label(Text("no tree yet", style="dim"))
            return
        tree.show_root = True
        self._node(tree.root, self.root)
        tree.root.expand()

    def _node(self, branch, node) -> None:
        """A node's line, its files under it, then its subproblems (expanded: a tree is small)."""
        try:
            solved = (node.path / "solution.lp").exists()
            name = node.template_name.rsplit("/", 1)[-1] if node.parent is not None else node.path.name
            branch.set_label(Text.assemble(("✓ " if solved else "· ", "green" if solved else "dim"), (name, "bold"),
                                           (f"  {_short(node.title, 50)}" if node.title not in ("", name) else "",
                                            "dim")))
            branch.data = node.path / "problem.md"
            for label, path in _artifacts(node):
                if path.is_dir():
                    folder = branch.add(Text(label + "/", style="cyan"), data=None)
                    self._folder(folder, path)
                else:
                    branch.add_leaf(label, data=path)
            for child in node.children:
                sub = branch.add("", data=None, expand=True)
                self._node(sub, child)
        except Exception as e:  # noqa: BLE001 - the panel never stops the work
            branch.add_leaf(Text(f"cannot read: {e}", style="red"))

    def _folder(self, branch, path: Path) -> None:
        natural = lambda p: [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", p.name)]  # c2 before c10
        for entry in sorted(path.iterdir(), key=natural):
            if entry.name.startswith(".") or entry.name == "__pycache__":
                continue
            if entry.is_dir():
                self._folder(branch.add(Text(entry.name + "/", style="cyan"), data=None), entry)
            else:
                branch.add_leaf(entry.name, data=entry)

    def on_tree_node_highlighted(self, event: Tree.NodeHighlighted) -> None:
        self.show(event.node.data)

    def on_tree_node_selected(self, event: Tree.NodeSelected) -> None:
        self.show(event.node.data)

    def show(self, path: Path | None) -> None:
        if not isinstance(path, Path) or not path.is_file() or path == self.shown:
            return
        self.shown = path
        try:
            text = path.read_text(errors="replace")
        except Exception as e:  # noqa: BLE001 - the panel never stops the work
            text = f"cannot read: {e}"
        cut = len(text) > self.LARGEST
        text = text[:self.LARGEST]
        where = path.relative_to(self.root.path.parent) if self.root is not None else path
        self.query_one("#where", Static).update(Text.assemble(
            (str(where), "bold"), (f" · {_n(text.count(chr(10)) + 1, 'line')}" + (" · its start" if cut else ""), "dim")))
        if path.suffix == ".md":
            body = _md(text)
        elif path.suffix == ".lp":
            body = _numbered(text)
        else:
            body = Text(text)
        self.body = body
        self.query_one("#file", Static).update(body)
        self.query_one("#view", VerticalScroll).scroll_home(animate=False)


class HelpPanel(ModalScreen):
    """The keys and clicks of the screen, one per line. esc, ?, q or a click closes it."""

    BINDINGS = [Binding("escape", "app.pop_screen", "close"), Binding("question_mark", "app.pop_screen", "close"),
                Binding("q", "app.pop_screen", "close")]
    DEFAULT_CSS = """
    HelpPanel { align: center middle; }
    HelpPanel > VerticalScroll { width: 100; max-width: 95%; height: auto; max-height: 90%; padding: 1 2;
                                 background: $panel; border: round $primary;
        border-title-color: $text-muted; border-subtitle-color: $text-muted; }
    """

    def compose(self) -> ComposeResult:
        with VerticalScroll() as frame:
            frame.border_title, frame.border_subtitle = "Keys and clicks", _keys("esc", "?", close=True)
            yield Static(self.render_panel(), id="panel")

    def on_click(self) -> None:
        self.app.pop_screen()

    @staticmethod
    def render_panel() -> Group:
        table = Table(box=None, padding=(0, 2), show_header=False)
        table.add_column(style="bold cyan", no_wrap=True)
        table.add_column()
        for row in HELP:
            if row is None:
                table.add_row("", "")
            else:
                table.add_row(row[0], row[1][:1].upper() + row[1][1:])
        return Group(table)


class CallsPanel(ModalScreen):
    """The tools called: how many times, how each came back, how long they ran, what their arguments cost; by
    session. esc, l or a click closes it."""

    BINDINGS = [Binding("escape", "app.pop_screen", "close"), Binding("l", "app.pop_screen", "close"),
                Binding("q", "app.pop_screen", "close")]
    DEFAULT_CSS = """
    CallsPanel { align: center middle; }
    CallsPanel > VerticalScroll { width: 100; max-width: 95%; height: auto; max-height: 90%; padding: 1 2;
                                  background: $panel; border: round $primary;
        border-title-color: $text-muted; border-subtitle-color: $text-muted; }
    """

    def __init__(self, turns: list[TurnTokens]):
        super().__init__()
        self.turns = turns

    def compose(self) -> ComposeResult:
        with VerticalScroll() as frame:
            frame.border_title, frame.border_subtitle = "The calls", _keys("esc", "l", close=True)
            yield Static(self.render_panel(), id="panel")

    def on_mount(self) -> None:
        self.set_interval(1.0, lambda: self.query_one("#panel", Static).update(self.render_panel()))

    def on_click(self) -> None:
        self.app.pop_screen()

    @staticmethod
    def table(turns: list[TurnTokens]) -> Table:
        tools: dict[str, dict] = {}
        for t in turns:
            shares = t.tools()
            counted: dict[str, int] = {}
            for name, _ in t.calls:
                counted[name] = counted.get(name, 0) + 1
            for name, seconds, klass in t.ran:
                row = tools.setdefault(name, {"n": 0, "good": 0, "bad": 0, "warned": 0, "seconds": [], "tokens": 0})
                row["n"] += 1
                row[klass] = row.get(klass, 0) + 1
                row["seconds"].append(seconds)
            for name, tokens in shares.items():
                tools.setdefault(name, {"n": 0, "good": 0, "bad": 0, "warned": 0, "seconds": [], "tokens": 0})
                tools[name]["tokens"] += tokens
        table = Table(box=None, padding=(0, 1), header_style="bold dim")
        for column, justify in (("tool", "left"), ("calls", "right"), ("how they came back", "left"),
                                ("time", "right"), ("each", "right"), ("longest", "right"), ("arguments", "right")):
            table.add_column(column, justify=justify, no_wrap=True)
        for name, row in sorted(tools.items(), key=lambda kv: (-kv[1]["n"], kv[0])):
            secs = row["seconds"]
            back = Text(" ").join(x for x in (
                Text(f"{row['good']} ✓", style="green") if row["good"] else None,
                Text(f"{row['bad']} ✗", style="red") if row["bad"] else None,
                Text(f"{row['warned']} ⚑", style="yellow") if row["warned"] else None,
                Text(f"{row['n'] - row['good'] - row['bad'] - row['warned']} ·", style="dim")
                if row["n"] - row["good"] - row["bad"] - row["warned"] else None) if x is not None)
            table.add_row(Text(name, style="bold"), str(row["n"]), back, _clock(sum(secs)) if secs else "-",
                          f"{sum(secs) / len(secs):.1f}s" if secs else "-", f"{max(secs):.1f}s" if secs else "-",
                          f"{row['tokens']:,} tokens")
        return table

    def render_panel(self):
        n = sum(len(t.ran) for t in self.turns)
        parts = [Text(f"Tool calls: {n}", style="bold"), Text(""), self.table([t for t in self.turns if t.level == 0])]
        subs: dict[str, list[TurnTokens]] = {}
        for t in self.turns:
            if t.level > 0:
                subs.setdefault(t.session or "?", []).append(t)
        for name, ts in subs.items():
            parts += [Text(""), Text(f"In the session on {name}", style="bold"), self.table(ts)]
        parts += [Text(""), Text("✓ A good result (it passes, it is written), ✗ a bad one (it fails, it is refused), ⚑ "
                                 "a warning or a reminder, · the rest; time: how long tiger ran it (decompose "
                                 "includes its subproblems' sessions); arguments: the tokens the model wrote for "
                                 "them", style="dim")]
        return Group(*parts)


class TimePanel(ModalScreen):
    """Where the time went: the model (reading its prompt, thinking, writing), each tool, the user's turns, tiger's
    own; the subproblems' sessions apart. esc, m or a click closes it."""

    BINDINGS = [Binding("escape", "app.pop_screen", "close"), Binding("m", "app.pop_screen", "close"),
                Binding("q", "app.pop_screen", "close")]
    DEFAULT_CSS = """
    TimePanel { align: center middle; }
    TimePanel > VerticalScroll { width: 96; max-width: 95%; height: auto; max-height: 90%; padding: 1 2;
                                 background: $panel; border: round $primary;
        border-title-color: $text-muted; border-subtitle-color: $text-muted; }
    """

    def __init__(self, app_: "TigerApp"):
        super().__init__()
        self.source = app_

    def compose(self) -> ComposeResult:
        with VerticalScroll() as frame:
            frame.border_title, frame.border_subtitle = "The time", _keys("esc", "m", close=True)
            yield Static(self.render_panel(), id="panel")

    def on_mount(self) -> None:
        self.set_interval(1.0, lambda: self.query_one("#panel", Static).update(self.render_panel()))

    def on_click(self) -> None:
        self.app.pop_screen()

    @staticmethod
    def split(turns: list[TurnTokens], now: float) -> dict[str, float]:
        """The model's time in these turns: reading the prompt (to the first token), then thinking, writing and
        the tool calls' arguments, shared by their tokens."""
        parts = {"reading the prompt": 0.0, "thinking": 0.0, "writing": 0.0, "tool calls' arguments": 0.0}
        for t in turns:
            spent = (t.answered or now) - t.started
            reading = min(t.first_token if t.first_token is not None else spent, spent)
            parts["reading the prompt"] += reading
            made = t.generated()
            rest = max(spent - reading, 0.0)
            if made:
                parts["thinking"] += rest * t.thinking / made
                parts["writing"] += rest * t.text / made
                parts["tool calls' arguments"] += rest * max(made - t.thinking - t.text, 0) / made
        return parts

    def render_panel(self):
        app_, now = self.source, time.monotonic()
        elapsed = (app_.ended_at or now) - app_.start
        turns = app_.token_turns
        root = [t for t in turns if t.level == 0]
        model = self.split(root, app_.ended_at or now)
        tools: dict[str, list[float]] = {}
        for t in root:
            for name, seconds, _ in t.ran:
                tools.setdefault(name, []).append(seconds)
        if (main := app_.displays[0] if app_.displays else None) is not None and main.running_call and getattr(
                main, "call_started", None):  # the call running now
            tools.setdefault(main.tool, []).append(now - main.call_started)
        user = app_.user_seconds + (now - app_.listening_since if app_.listening and app_.listening_since else 0)
        accounted = sum(model.values()) + sum(sum(v) for v in tools.values()) + user
        other = max(elapsed - accounted, 0.0)

        def bar(x: float, width: int = 24) -> Text:
            filled = round(width * x / elapsed) if elapsed else 0
            return Text("█" * min(filled, width), style="cyan") + Text("·" * max(width - filled, 0), style="dim")

        def row(table, name, seconds, note="", style="not bold"):
            table.add_row(Text(name, style=style), _clock(seconds),
                          f"{100 * seconds / elapsed:.0f}%" if elapsed else "", bar(seconds), Text(note, style="dim"))

        table = Table.grid(padding=(0, 2))
        for justify in ("left", "right", "right", "left", "left"):
            table.add_column(justify=justify)
        table.add_row(Text("The model", style="bold"), _clock(sum(model.values())), "", "", "")
        for name, seconds in model.items():
            row(table, "  " + name, seconds)
        table.add_row(Text("Tools", style="bold"), _clock(sum(sum(v) for v in tools.values())), "", "", "")
        for name, runs in sorted(tools.items(), key=lambda kv: -sum(kv[1])):
            note = f"{len(runs)}×, {sum(runs) / len(runs):.1f}s each" + (
                ": its subproblems' sessions included" if name in ("decompose", "delegate") else "")
            row(table, "  " + name, sum(runs), note)
        if user or app_.commands is not None:
            row(table, "Your turns", user, "the chat waiting for you", style="bold")
        row(table, "tiger", other, "starting, checks between turns, saving", style="bold")
        parts = [Text(f"Time: {_clock(elapsed)}" + ("" if app_.ended_at else " so far"), style="bold"), Text(""),
                 table]
        subs: dict[str, list[TurnTokens]] = {}
        for t in turns:
            if t.level > 0:
                subs.setdefault(t.session or "?", []).append(t)
        if subs:
            by = Table.grid(padding=(0, 2))
            for justify in ("left", "right", "left"):
                by.add_column(justify=justify)
            for name, ts in subs.items():
                spent = self.split(ts, app_.ended_at or now)
                ran = sum(sec for t in ts for _, sec, _ in t.ran)
                by.add_row(Text(name, style="bold"), _clock(sum(spent.values()) + ran),
                           Text(f"{_n(len(ts), 'turn')}: the model {_clock(sum(spent.values()))} "
                                f"(reading {_clock(spent['reading the prompt'])}, thinking {_clock(spent['thinking'])}), "
                                f"tools {_clock(ran)}", style="dim"))
            parts += [Text(""), Text("The subproblems' sessions (inside the call that ran them)", style="bold"), by]
        parts += [Text(""), Text("The model's time after the first token is shared by its tokens: thinking, text, "
                                 "the calls' arguments", style="dim")]
        return Group(*parts)


class TokensPanel(ModalScreen):
    """Where the tokens went: generated (thinking, text, each tool), by session, and read (the prompts); per turn.
    esc, t or a click closes it."""

    BINDINGS = [Binding("escape", "app.pop_screen", "close"), Binding("t", "app.pop_screen", "close"),
                Binding("q", "app.pop_screen", "close")]
    DEFAULT_CSS = """
    TokensPanel { align: center middle; }
    TokensPanel > VerticalScroll { width: 96; max-width: 95%; height: auto; max-height: 90%; padding: 1 2;
                                   background: $panel; border: round $primary;
        border-title-color: $text-muted; border-subtitle-color: $text-muted; }
    """

    def __init__(self, turns: list[TurnTokens]):
        super().__init__()
        self.turns = turns

    def compose(self) -> ComposeResult:
        with VerticalScroll() as frame:
            frame.border_title, frame.border_subtitle = "The tokens", _keys("esc", "t", close=True)
            yield Static(self.render_panel(), id="panel")

    def on_mount(self) -> None:
        self.set_interval(1.0, lambda: self.query_one("#panel", Static).update(self.render_panel()))

    def on_click(self) -> None:
        self.app.pop_screen()

    def render_panel(self):
        turns = [t for t in self.turns if t.generated()]
        total = sum(t.generated() for t in turns)
        thinking, text = sum(t.thinking for t in turns), sum(t.text for t in turns)
        tools: dict[str, int] = {}
        for t in turns:
            for name, n in t.tools().items():
                tools[name] = tools.get(name, 0) + n

        def bar(n: int, width: int = 24) -> Text:
            filled = round(width * n / total) if total else 0
            return Text("█" * filled, style="cyan") + Text("·" * (width - filled), style="dim")

        def pct(n: int) -> str:
            return f"{100 * n / total:.0f}%" if total else ""

        made = Table.grid(padding=(0, 2))
        made.add_column(style="bold")
        made.add_column(justify="right")
        made.add_column(justify="right", style="dim")
        made.add_column()
        made.add_row("thinking", f"{thinking:,}", pct(thinking), bar(thinking))
        made.add_row("text to you", f"{text:,}", pct(text), bar(text))
        for name, n in sorted(tools.items(), key=lambda kv: -kv[1]):
            made.add_row(Text(f"{name}", style="not bold"), f"{n:,}", pct(n), bar(n))
        sessions: dict[str, list[TurnTokens]] = {}
        for t in turns:
            sessions.setdefault(t.session or "?", []).append(t)
        by = Table.grid(padding=(0, 2))
        by.add_column(style="bold")
        by.add_column(justify="right")
        by.add_column(justify="right", style="dim")
        for name, ts in sessions.items():
            n = sum(t.generated() for t in ts)
            by.add_row(name, f"{n:,}", f"{_n(len(ts), 'turn')}, {pct(n)}")
        reads = [t.context for t in self.turns if t.context]
        firsts = [t.first_token for t in turns if t.first_token]
        read = Text(f"the last prompt {_tokens(reads[-1]) if reads else '?'} tokens; "
                    f"{_tokens(sum(reads))} read in all, most of them from the server's cache"
                    + (f"; first token after {sorted(firsts)[len(firsts) // 2]:.1f}s (median)" if firsts else ""))
        last = Table(box=None, padding=(0, 1), header_style="bold dim")
        for column, justify in (("turn", "right"), ("session", "left"), ("prompt", "right"), ("thinking", "right"),
                                ("text", "right"), ("tools", "left"), ("first", "right"), ("all", "right")):
            last.add_column(column, justify=justify, no_wrap=column != "tools")
        for t in turns[-12:]:
            calls = ", ".join(f"{k} {v}" for k, v in t.tools().items()) or "-"
            last.add_row(str(t.number), _short(t.session, 14), _tokens(t.context) if t.context else "-",
                         f"{t.thinking:,}", f"{t.text:,}", calls,
                         f"{t.first_token:.0f}s" if t.first_token else "-", f"{t.seconds:.0f}s")
        return Group(Text(f"Tokens generated: {total:,} in {_n(len(turns), 'turn')}", style="bold"), Text(""),
                     made, Text(""), Text("By session", style="bold"), by, Text(""),
                     Text("Read", style="bold"), read, Text(""),
                     Text("The last turns" if len(turns) > 12 else "The turns", style="bold"), last, Text(""),
                     Text("Thinking and text are counted as they stream; a tool's tokens are the rest of its turn's "
                          "answer, shared by the length of the calls' arguments", style="dim"))


class JumpLine(Static):
    """The line above the bar while the user reads above: a click jumps to the bottom."""

    def on_click(self) -> None:
        self.app.action_bottom()


class SessionTitle(Selectable):
    def unclick(self) -> None:
        self.parent.collapsed = not self.parent.collapsed

    def on_click(self, event) -> None:
        if event.chain > 1:  # a double or triple click selects
            return
        self.parent.collapsed = not self.parent.collapsed


class Session(Vertical):
    """A session: its title line, and its work indented under it."""

    def __init__(self, title: str, children=(), collapsed: bool = False):
        self.title_text, self.ended, self._collapsed = title, "", collapsed  # built in a thread: no update() here
        self.started = time.monotonic()
        self.heading = SessionTitle(self.heading_text(), classes="session-title")  # built in the session's thread
        self.body = Vertical(*children, classes="session-body")
        self.body.display = not collapsed
        super().__init__(self.heading, self.body, classes="session")

    def heading_text(self, spin: str = "") -> Text:
        """Its title; folded while it runs, a spinner for its mark and how long it has run."""
        if spin and self._collapsed and not self.ended:
            return Text.assemble((f"{spin} ", "bold cyan"), (self.title_text, "bold"),
                                 (f"  running, {_clock(time.monotonic() - self.started)}", "dim"))
        mark = "▸" if self._collapsed else "▾"
        return Text(f"{mark} {self.title_text}", style="bold") + Text(self.ended, style="dim")

    def show_title(self) -> None:
        self.heading.update(self.heading_text())

    @property
    def title(self) -> str:
        return self.title_text + self.ended

    @property
    def collapsed(self) -> bool:
        return self._collapsed

    @collapsed.setter
    def collapsed(self, value: bool) -> None:
        self._collapsed = value
        self.body.display = not value
        self.show_title()


TODO_MARKS = {"done": ("✓", "green"), "in_progress": ("▸", "bold cyan"), "pending": ("·", "dim")}


def checklist(items: list[dict]) -> Text:
    """A to-do list as Claude Code shows it: a mark per item, the done ones dim."""
    return Text("\n").join(Text.assemble((f"{TODO_MARKS.get(str(i.get('status')), TODO_MARKS['pending'])[0]} ",
                                           TODO_MARKS.get(str(i.get("status")), TODO_MARKS["pending"])[1]),
                                          (str(i.get("text", "")), "dim" if i.get("status") == "done" else
                                           "bold" if i.get("status") == "in_progress" else ""))
                            for i in items)


class TigerApp(App):
    """The screen: a dim line of stats, the work, a status line per session running."""

    TITLE = "tiger"

    CSS = """
    #bottom { dock: bottom; height: auto; }
    #sayrow { height: auto; background: $surface; border-top: wide $primary 70%; }
    #sayrow:focus-within { border-top: wide $primary; }
    #mark { width: 3; height: 1; padding: 0 0 0 1; color: $primary 70%; text-style: bold; }
    #sayrow:focus-within #mark { color: $primary; }
    #say { margin: 0; height: auto; max-height: 10; padding: 0 1 0 0; background: $surface; border: none; }
    #header { height: 1; background: $primary; color: $text; text-style: bold; padding: 0 1; }
    #header.ended { background: $success; }
    #header.failed { background: $error; }
    #header.stopping { background: $warning; color: $background; }
    #log { height: 1fr; padding: 0 1; }
    #summary { height: auto; border: round $success; padding: 0 1; margin: 1 0 0 0; }
    #summary.failed { border: round $error; }
    #jumprow { height: 1; width: 100%; align: center middle; display: none; }
    #jumprow.shown { display: block; }
    #jump { height: 1; width: auto; background: $warning; color: $background; text-style: bold; padding: 0 2; }
    .session { height: auto; }
    .session.nested { margin: 1 0 0 0; padding: 0 0 0 2; }
    .session-title { height: auto; background: #1f6feb 35%; padding: 0 1; }  /* the root: blue */
    .session-body { height: auto; padding: 0 0 0 1; margin: 0 0 0 1; border-left: solid #1f6feb 70%; }
    .nested > .session-title { background: #8957e5 40%; }  /* a subproblem: purple */
    .nested > .session-body { border-left: solid #8957e5 80%; }
    .nested .nested > .session-title { background: #1a9e8f 40%; }  /* deeper: teal */
    .nested .nested > .session-body { border-left: solid #1a9e8f 80%; }
    .history > .session-title { background: $surface; color: $text-muted; }  /* a resumed session's past */
    .history > .session-body { border-left: dashed #808080 60%; }
    .item { height: auto; margin: 1 0 0 0; }
    .line { height: auto; margin: 1 0 0 0; }
    """
    BINDINGS = [Binding("ctrl+c", "stop", "stop the session", priority=True),
                Binding("e", "expand", "open all"), Binding("c", "collapse", "fold all"),
                Binding("q", "leave", "leave (when it ended)"), Binding("question_mark", "help", "help"),
                Binding("ctrl+end", "bottom", "jump to the bottom"), Binding("end", "bottom", "jump to the bottom"),
                Binding("ctrl+d", "leave_chat", "leave the chat"), Binding("escape", "undo_stop", "go on"), Binding("t", "tokens", "the tokens"),
                Binding("x", "examples", "the examples"), Binding("m", "time", "the time"),
                Binding("l", "calls", "the calls"), Binding("p", "plan", "the plan"),
                Binding("s", "tree", "the state: the files"), Binding("n", "subproblems", "the subproblems"),
                Binding("enter", "write", "write to the model")]

    def __init__(self, work, verbose: bool = False, about: str = "", commands=None, messages: bool = False):
        super().__init__()
        self.commands = commands  # tiger chat: what a /command shows or sends (cli.chat_command); None: no chat
        self.messages = messages and commands is None  # tiger solve: the user may write to the model as it works
        self.heard: queue.Queue = queue.Queue()  # what they wrote, until the model's next turn takes it
        self.said: queue.Queue = queue.Queue()  # the user's messages, for listen (None: the user leaves)
        self.listening = False  # the session waits for the user's message
        self.leaving = False  # the user left (/exit, ctrl+d): the screen closes when the session ends
        self.token_turns: list[TurnTokens] = []  # every turn of every session: where its tokens went
        self.examples_seen: dict[str, dict] = {}  # node -> example -> (its outcome, when, the call that checked it)
        self.example_nodes: dict = {}  # node -> its Node: the examples panel shows its program
        self.user_seconds, self.listening_since = 0.0, None  # the chat waiting for the user
        self.ended_at: float | None = None  # when the work ended: the clock stops
        self.starting: Item | None = None  # the block shown until the first session
        self.turn_task = None  # (loop, task) of the root session's turn, set in its thread
        self.last_ctrl_c = 0.0  # when ctrl+c was pressed last: a second one soon after leaves
        self.work = work  # work(display): the session, run in a thread of its own
        self.verbose = verbose
        self.about = about  # the command and the model, for the header
        self.start = time.monotonic()
        self.tally = {"turns": 0, "tokens": 0, "calls": 0, "sessions": 0}
        self.passing = ""  # the latest "N of M examples pass" of the root's draft
        self.root = None  # the root session's node
        self.summary: Table | None = None
        self.ended_ok = True
        self.outcome = None
        self.error: BaseException | None = None
        self.thread: threading.Thread | None = None
        self.finished = False
        self.stopping = 0
        self.displays: list["TextualDisplay"] = []  # every display, the main one first: their status lines
        self.events: list[tuple[int, str, tuple]] = []  # (display, event, arguments), for the record at the end
        self.frame = 0
        self.following = True  # the log scrolls to each new block: until the user scrolls up
        self.unseen = 0  # the new blocks since the user scrolled up
        self.step = ""  # the step of the plan the root's session writes now
        self.plan_parts: list[dict] = []  # the root's plan (its parts, as plan was called with them): the plan panel
        self.step_brief = ""  # the last result that opened a step: its templates (the plan panel)
        self.step_view = ""  # the last result that showed what the open step derives
        self.copier = Clipboard()

    def compose(self) -> ComposeResult:
        with Vertical(id="bottom"):  # docked together: docked one by one, they would overlap
            with Horizontal(id="jumprow"):  # when the user scrolled up, centred: the new blocks below
                yield JumpLine(id="jump")
            placeholder = ("your message (enter; alt+enter: a new line) · /btw a note while it works · /help · /exit"
                           if self.commands is not None  # tiger chat: what the user writes
                           else "a note for the model (enter; alt+enter: a new line): it reads it at its next turn"
                           if self.messages else None)  # tiger solve: a message for the model while it works
            if placeholder is not None:  # a thin line above it (a row's lower eighth), a ❯ before it
                with Horizontal(id="sayrow"):
                    yield Static("❯", id="mark")
                    yield Prompt(id="say", placeholder=placeholder)
            yield Static(id="header")  # the bar: the stats; at its right, the step and what runs
        yield VerticalScroll(id="log")

    def on_mount(self) -> None:
        log = self.query_one("#log", VerticalScroll)
        main = TextualDisplay(self, log, self.verbose)
        self.watch(log, "scroll_y", self._scrolled, init=False)
        self.starting = Item(Text(f"{SPINNERS['waiting'][0]} starting", style="cyan"), opened=False,
                             classes="thought streaming")  # until the first session: the tree checked first
        log.mount(self.starting)
        self.thread = threading.Thread(target=self._run, args=(main,), daemon=True)
        self.thread.start()
        self.set_interval(0.2, self._tick)
        if self.messages:  # the box waits for a click: the keys (e, c, t, ...) stay the screen's
            self.call_after_refresh(self.set_focus, None)

    def _run(self, display: "TextualDisplay") -> None:
        try:
            self.outcome = self.work(display)
            self.summary = self._summary(self.outcome)  # here: the examples' status runs clingo
        except BaseException as e:  # KeyboardInterrupt (stop) included: the caller raises it again
            import asyncio
            if isinstance(e, asyncio.CancelledError) and self.stopping:  # the stop, as a cancelled task
                e = KeyboardInterrupt()
            self.error = e
        finally:
            try:
                self.call_from_thread(self._finished)
            except RuntimeError:  # the screen is gone already
                pass

    def _finished(self) -> None:
        self.finished = True
        self.ended_at = self.ended_at or time.monotonic()
        if self.leaving and self.error is None:  # /exit: the record is printed at once
            self.exit()
            return
        if isinstance(self.error, KeyboardInterrupt):
            self.exit()
            return
        log = self.query_one("#log", VerticalScroll)
        if self.summary is not None or self.error is not None:
            box = Static(self.summary if self.summary is not None
                         else Text(f"tiger stopped on an error: {self.error}", style="bold red"), id="summary")
            if self.error is not None or not self.ended_ok:
                box.add_class("failed")
            log.mount(box)
            self.follow(always=True)
        self._tick()

    def follow(self, always: bool = False, new: bool = False) -> None:
        """The log scrolled to its end once the new block (new) or the growing one is laid out, while the user
        follows it; scrolled up to read, it stays there, and the line above the bar counts the new blocks."""
        if always:
            self.following = True
        if not self.following:
            if new:
                self.unseen += 1
                self._jump_line()
            return
        log = self.query_one("#log", VerticalScroll)

        def scroll() -> None:
            if self.following:  # asked before the user scrolled up: not now
                log.scroll_end(animate=False)
        self.call_after_refresh(scroll)

    def _scrolled(self, y: float) -> None:
        """The log scrolled (by the user, or to its end by follow): at its end, it follows the new blocks again."""
        log = self.query_one("#log", VerticalScroll)
        at_end = y >= log.max_scroll_y - 1
        if at_end != self.following:
            self.following = at_end
            if at_end:
                self.unseen = 0
            self._jump_line()

    def _jump_line(self) -> None:
        jump = self.query_one("#jump", JumpLine)
        self.query_one("#jumprow").set_class(not self.following, "shown")
        what = (f"↓ {self.unseen} new below" if self.unseen else "↓ more below") + " · jump to the bottom (ctrl+end)"
        jump.update(Text(what))

    def action_bottom(self) -> None:
        self.unseen = 0
        self.follow(always=True)
        self._jump_line()

    def _summary(self, report) -> Table | None:
        """The stats of the work at its end: how it ended, the examples, time, turns, tokens, calls."""
        if not hasattr(report, "ended"):
            return None
        from tiger import checks
        self.ended_ok = report.ended in OUTCOME_COLOUR
        colour = OUTCOME_COLOUR.get(report.ended, "red")
        table = Table.grid(padding=(0, 2))
        table.add_column(style="bold")
        table.add_column()
        table.add_row(Text("Ended", style=f"bold {colour}"), Text(report.ended or "?", style=f"bold {colour}")
                      + (Text(f": {_short(report.reason, 200)}") if report.reason else Text("")))
        try:
            status = checks.status(report.node)
        except Exception:  # noqa: BLE001 - the stats never fail the work
            status = self.passing
        if status:
            table.add_row("Examples", Text(status, style=_style(status) or "bold"))
        children = _all_children(report)
        table.add_row("Time", f"{_clock(time.monotonic() - self.start)}"
                      + (f" ({report.seconds / 60:.1f} min in the session)" if report.seconds else ""))
        table.add_row("Turns", f"{self.tally['turns']}"
                      + (f" in {1 + len(children)} sessions" if children else ""))
        table.add_row("Tokens", f"{self.tally['tokens']:,} generated")
        tools = sorted(report.tools.items(), key=lambda kv: -kv[1]) if report.tools else []
        table.add_row("Tool calls", f"{self.tally['calls']}" + (": " + ", ".join(f"{k} {v}" for k, v in tools[:8])
                                                               + (", …" if len(tools) > 8 else "") if tools else ""))
        if report.tried:
            best = max(report.tried, key=lambda a: (a.passed, a.number))
            table.add_row("Attempts", f"{len(report.tried)} recorded; the best passed {best.passed}/{best.total}")
        for child in children:
            colour = OUTCOME_COLOUR.get(child.ended, "red")
            table.add_row("Subproblem", Text(f"{child.node.template_name} ") + Text(child.ended, style=colour)
                          + Text(f" after {child.turns} turns", style="dim"))
        if getattr(report, "examples", None):
            table.add_row("Examples written", ", ".join(report.examples))
        return table

    def _tick(self) -> None:
        try:
            self._tick_now()
        except NoMatches:  # the screen is closing: its widgets are gone
            pass

    def _tick_now(self) -> None:
        self.frame += 1
        if self.starting is not None:  # nothing shown yet: what tiger does before the first session
            if self.query(Session) or self.finished:
                self.starting.remove()
                self.starting = None
            else:
                self.starting.set(Text.assemble((f"{spinner('waiting', self.frame)} ", "cyan"), (
                    "starting: the tree checked (which nodes are solved), the model's server asked ", "bold"),
                    (f"({time.monotonic() - self.start:.0f}s)", "dim")))
        self.copier.serve()
        spin = spinner("session", self.frame)
        if not self.finished and self.stopping < 2:
            for display in self.displays:
                display.show_streaming(self.frame)
                display.show_running(spinner("call", self.frame))
            for session in self.query(Session):  # one folded while it runs: its line moves
                if session.collapsed and not session.ended:
                    session.heading.update(session.heading_text(spin))
        main = self.displays[0] if self.displays else None
        if self.finished:
            doing = "q leaves and prints the record"
        elif self.stopping == 1:
            doing = "⏹ stopping before the next turn · esc: go on · ctrl+c: stop now"
        elif self.stopping:
            doing = "⏹ stopping now: the work is saved · ctrl+c again leaves at once"
        else:
            doing = main.action() if main is not None and main.open else "starting"
            beside = sum(1 for d in self.displays[1:] if d.open)
            if beside:
                doing += f" · +{_n(beside, 'subproblem')}"
        self._header(doing)

    def _header(self, doing: str = "") -> None:
        """The bar at the bottom: the stats; at its right, the step of the plan and what the session does now
        (the log shows how)."""
        header = self.query_one("#header", Static)
        name = Rich.name(self.root) if self.root is not None else ""
        state = ("finished" if self.ended_ok and self.error is None else "ended") if self.finished else ""
        streaming = sum(d.tokens for d in self.displays if d.kind)
        clock = _clock((self.ended_at or time.monotonic()) - self.start)
        stats = [state, self.passing, clock,
                 _n(self.tally['tokens'] + streaming, "token"), _n(self.tally['calls'], "call"), name,
                 f"tiger {self.about}".strip()]  # the most telling first: the end is cut on a narrow screen
        right = Text(" · ").join(
            [Text(self.step, style=Style(underline=True, meta={"@click": "app.plan"}))] * bool(self.step)
            + [Text(doing)] * bool(doing))
        bar = Table.grid(expand=True, padding=(0, 0, 0, 3))
        bar.add_column(ratio=1, no_wrap=True, overflow="ellipsis")
        bar.add_column(justify="right", no_wrap=True)
        def stat(p: str) -> Text:  # the tokens and the examples open their panels
            action = ("app.tokens" if p.endswith(("token", "tokens")) else
                      "app.examples" if p == self.passing and p else
                      "app.time" if p == clock else
                      "app.calls" if p.endswith(("call", "calls")) else
                      "app.subproblems" if p == name and p else "")
            return Text(p, style=Style(underline=True, meta={"@click": action})) if action else Text(p)
        left = Text(" · ").join(stat(p) for p in stats if p)
        helped = Text("? help", style=Style(underline=True, meta={"@click": "app.help"}))  # opens the help panel
        right.stylize("not bold")
        bar.add_row(left, right + Text("   ") + helped)
        self.bar_text = " · ".join(p for p in stats if p) + "  " + right.plain + "   ? help"  # for tests, the record
        header.update(bar)
        header.set_class(self.finished and self.ended_ok and self.error is None, "ended")
        header.set_class(self.finished and not (self.ended_ok and self.error is None), "failed")
        header.set_class(bool(self.stopping) and not self.finished, "stopping")

    def action_stop(self) -> None:
        if selected := self.screen.get_selected_text():  # text selected with the mouse: ctrl+c copies it
            reached = self.copier.copy(self, selected)
            self.screen.clear_selection()
            lines = _n(len(selected.splitlines()) or 1, "line")
            self.notify(f"copied {lines} to {' and '.join(reached)}" if reached else
                        f"{lines} sent to the terminal's clipboard (if it stays empty: install xclip or wl-copy)",
                        timeout=3)
            return
        if self.finished or self.thread is None:
            self.exit()
            return
        if self.commands is not None:  # tiger chat, as Claude Code: ctrl+c stops the turn; twice in a row leaves
            now, again = time.monotonic(), time.monotonic() - self.last_ctrl_c < 2.0
            self.last_ctrl_c = now
            box = self.query_one("#say", Prompt)
            if self.listening and box.value and not again:
                box.value = ""  # first: what was being written
                return
            if again or self.listening:
                if again:
                    self.action_leave_chat()
                    self.set_timer(3.0, self._leave_now)  # a call that will not stop: the screen goes anyway
                else:
                    self.notify("ctrl+c again (or /exit, ctrl+d) leaves", timeout=2)
                return
            self._stop_turn()
            self.notify("the turn is stopped · ctrl+c again leaves", timeout=2)
            return
        self.stopping += 1  # first: before the next turn (esc undoes it); second: now; third: the screen goes
        if self.stopping > 2:
            self.error = self.error or KeyboardInterrupt()
            self.exit()
            return
        if self.stopping == 2:  # now: the turn's task cancelled (a wait on the server ends at once), else interrupted
            self._stop_turn()
            self.notify("stopping now: the work is saved · ctrl+c again closes the screen at once", timeout=4)
            self.set_timer(2.0, self._interrupt_if_running)  # a call running in the thread: the cancel waits for it
            self.set_timer(8.0, self._still_stopping)
        self._tick()

    def _interrupt_if_running(self) -> None:
        if not self.finished and self.thread is not None and self.thread.is_alive():
            ctypes.pythonapi.PyThreadState_SetAsyncExc(ctypes.c_ulong(self.thread.ident),
                                                       ctypes.py_object(KeyboardInterrupt))

    def _still_stopping(self) -> None:
        if not self.finished and self.stopping == 2:
            self.notify("still stopping (a call that does not end): ctrl+c closes the screen at once",
                        severity="warning", timeout=6)

    def action_write(self) -> None:
        """enter, out of the box: back into it."""
        if not isinstance(self.screen, ModalScreen):
            try:
                self.query_one("#say", Prompt).focus()
            except NoMatches:
                pass

    def action_undo_stop(self) -> None:
        if self.stopping == 1 and not self.finished:  # not yet stopped: the work goes on
            self.stopping = 0
            self.notify("not stopping: the work goes on", timeout=2)
            self._tick()
        elif isinstance(self.screen, TokensPanel):
            self.pop_screen()

    def action_leave(self) -> None:
        if self.finished:
            self.exit()

    # ------------------------------------------------------------ tiger chat
    def listen(self) -> str | None:
        """The user's next message (in the session's thread): what they wrote while the model worked, or the next
        they write; None when they leave."""
        self.listening, self.listening_since = True, time.monotonic()
        try:
            self.call_from_thread(self._prompt)
        except RuntimeError:
            return None
        try:
            return self.said.get()
        finally:
            self.listening = False
            self.user_seconds += time.monotonic() - (self.listening_since or time.monotonic())
            self.listening_since = None

    def _prompt(self) -> None:
        if self.commands is not None:
            self.query_one("#say", Prompt).focus()

    def _btw(self, text: str) -> None:
        """A note the model reads with its next turn, without stopping (/btw; any message of tiger solve)."""
        self._you(text, after="(the model reads it at its next turn)")
        self.heard.put(text)

    def on_prompt_submitted(self, event: Prompt.Submitted) -> None:
        said = event.value
        command = said.strip()
        note = command.removeprefix("/btw").strip() if command.split(maxsplit=1)[:1] == ["/btw"] else None
        if self.commands is None:  # tiger solve: a note the model reads at its next turn (/btw or not)
            if command.startswith("/") and note is None:
                self.notify("tiger solve takes notes for the model (/btw or plain text); the commands are the chat's",
                            timeout=3)
            elif note if note is not None else command:
                self._btw(note if note is not None else command)
            self.set_focus(None)  # the keys are the screen's again
            return
        if note is not None:  # the chat: /btw while the model works; while it waits, a message as any other
            if note and not self.listening:
                self._btw(note)
                return
            said = command = note
        if not command:
            if self.listening:  # an empty line: the model goes on
                self._you("(go on)", style="dim")
                self.said.put("")
            return
        if command in ("/exit", "/quit"):
            self.action_leave_chat()
        elif command.startswith("/") and command != "/compact":
            threading.Thread(target=self._command, args=(command,), daemon=True).start()  # /check runs clingo
        else:
            self._you(said.strip(), queued=not self.listening)
            self.said.put(said)

    def _command(self, command: str) -> None:
        kind, value = self.commands(command)
        if kind == "send":  # /decompose: a message to the model
            self.said.put(value)
            return
        shown = Text.from_ansi(value.rstrip()) if kind == "show" else Text(value, style="yellow")
        try:
            self.call_from_thread(self._mount_here, Item(Text("⌘ " + command, style="bold"), short=_after(shown),
                                                         opened=False, classes="said"))
        except RuntimeError:
            pass

    def _you(self, text: str, style: str = "", queued: bool = False, after: str = "") -> None:
        """What the user wrote, in the log (and in the record)."""
        mark = Text("> ", style="bold cyan")
        after = after or ("(sent when the model stops)" if queued else "")
        shown = Text(text, style=style) + (Text(f"  {after}", style="dim") if after else Text(""))
        self._mount_here(Para(mark, shown, classes="line said"))
        if self.displays:
            self.displays[0]._keep("note", f"you: {text}")

    def _mount_here(self, widget) -> None:
        where = self.displays[0].inside if self.displays else self.query_one("#log", VerticalScroll)
        where.mount(widget)
        self.follow(always=True)

    def _stop_turn(self) -> None:
        """The model's turn stopped now: its task cancelled in its loop (a wait on the server ends at once; the
        session catches it and listens), else an interrupt in its thread (one call running clingo)."""
        if self.turn_task is not None and self.turn_task[1] is not None:
            loop, task = self.turn_task
            try:
                loop.call_soon_threadsafe(task.cancel)
                return
            except RuntimeError:  # the loop is closed
                pass
        if self.thread is not None:
            ctypes.pythonapi.PyThreadState_SetAsyncExc(ctypes.c_ulong(self.thread.ident),
                                                       ctypes.py_object(KeyboardInterrupt))

    def _leave_now(self) -> None:
        if not self.finished:
            self.error = self.error or KeyboardInterrupt()
            self.exit()

    def action_leave_chat(self) -> None:
        if self.commands is None:
            return
        self.leaving = True
        self.said.put(None)
        if not self.listening and not self.finished:  # the model works: its turn stops, the session reads None
            self._stop_turn()

    def action_examples(self) -> None:
        if isinstance(self.screen, ModalScreen):
            return
        if self.root is not None and not self.examples_seen.get(Rich.name(self.root)):  # none checked in this run
            def look(root=self.root):
                from tiger import checks
                try:
                    outcomes = checks.check_all(root)  # the solution's: cached when nothing changed
                except Exception:  # noqa: BLE001 - the panel says none were checked
                    return
                seen = self.examples_seen.setdefault(Rich.name(root), {})
                self.example_nodes[Rich.name(root)] = root
                for o in outcomes:
                    seen.setdefault(o.example, (o, time.monotonic(), "the solution"))
            threading.Thread(target=look, daemon=True).start()
        self.push_screen(ExamplesPanel(self.examples_seen, self.example_nodes))

    def action_calls(self) -> None:
        if not isinstance(self.screen, ModalScreen):
            self.push_screen(CallsPanel(self.token_turns))

    def action_time(self) -> None:
        if not isinstance(self.screen, ModalScreen):
            self.push_screen(TimePanel(self))

    def action_tokens(self) -> None:
        if not isinstance(self.screen, ModalScreen):
            self.push_screen(TokensPanel(self.token_turns))

    def action_tree(self) -> None:
        if not isinstance(self.screen, ModalScreen):
            self.push_screen(TreePanel(self.root))

    def working(self) -> list:
        """The nodes whose sessions are open now, the one started last at the end."""
        found = [(since, node) for display in self.displays for _, _, node, since in display.stack]
        return [node for _, node in sorted(found, key=lambda f: f[0])]

    def action_subproblems(self) -> None:
        if not isinstance(self.screen, ModalScreen):
            self.push_screen(SubproblemsPanel(self.root, self.working, self.examples_seen))

    def action_help(self) -> None:
        if not isinstance(self.screen, ModalScreen):
            self.push_screen(HelpPanel())

    def plan(self) -> dict:
        """The root's plan as tiger keeps it (state.json): {} when none."""
        if self.root is None:
            return {}
        try:
            from tiger import state
            return state.load(self.root).plan or {}
        except Exception:  # noqa: BLE001 - the screen never stops the work
            return {}

    def plan_from_state(self) -> None:
        """The bar's step, from the plan tiger keeps (a session that goes on with an earlier one's plan)."""
        plan = self.plan()
        parts, step = plan.get("parts") or [], plan.get("step", -1)
        if plan.get("set_aside"):
            self.step = "plan set aside"
        elif plan.get("stepwise") and isinstance(step, int) and 0 <= step < len(parts):
            self.step = f"step {step + 1}/{len(parts)}: {_short(str(parts[step].get('name', '')), 40)}"
        elif plan.get("stepwise") and parts and step == len(parts):
            self.step = f"all {len(parts)} steps written"
        elif plan.get("split"):
            self.step = f"plan: a split in {len(parts)}"
        elif parts:
            self.step = f"plan: {_n(len(parts), 'part')}"

    def action_plan(self) -> None:
        if not isinstance(self.screen, ModalScreen):
            self.push_screen(PlanPanel(self))

    def action_expand(self) -> None:
        for item in self.query(Item):
            item.collapsed = False

    def action_collapse(self) -> None:
        for item in self.query(Item):
            item.collapsed = True

    # ------------------------------------------------------------ the record, at the end
    def record(self, console: Console) -> None:
        """The events again, on display.Rich: what tiger prints at the terminal without the screen."""
        rich = Rich(console, self.verbose)
        shown: dict[int, Display] = {}
        for number, event, arguments in self.events:
            display = shown.get(number)
            if display is None:
                parent = self.displays[number].parent
                display = rich if parent is None else rich_fork(shown.get(self.displays.index(parent), rich))
                shown[number] = display
            getattr(display, event)(*arguments)


class TextualDisplay(Display):
    """A session's events on the screen. A session beside others (fork) has a display of its own, whose work goes
    under the call of the parent's session that started it."""

    def __init__(self, app: TigerApp, where, verbose: bool, parent: "TextualDisplay | None" = None):
        self.app, self.verbose, self.parent = app, verbose, parent
        self.base = where  # the container its sessions go into
        self.stack: list[tuple[Vertical, Session, object, float]] = []  # (inside, block, node, start)
        self.last_call: Item | None = None
        self.call_line: Text | None = None
        self.call_short: list = []  # what goes under the call's line before its result: an edit's change, ...
        self.call_whole: list = []
        self.thinking: list[str] = []
        self.text: list[str] = []
        self.kind, self.tokens, self.seconds = "", 0, 0.0
        self.status, self.since = "starting", time.monotonic()
        self.waiting = False  # a turn asked, no token of its answer yet
        self.context = 0  # the tokens of the conversation the model reads this turn (as of the last answer)
        self.first_token: float | None = None  # how long the last turn waited for its first token
        self.after = ""  # what the model was sent last: the call and the first line of its result
        self.previous_context: int | None = None  # the context at the last turn's start (the server has it read)
        self.answer_tokens = 0  # the tokens of the last answer
        self.sent_chars = 0  # of the tool results since the last answer: what the model reads anew this turn
        self.new_tokens = 0  # the guess of them, at this turn's start
        self.speeds: list[float] = []  # new tokens read per second, in the latest turns
        self.streaming: Item | None = None  # the block of what the model thinks or writes now, open while it does
        self.running_call = False  # the last call has no result yet: its line is animated
        self.lock = threading.Lock()  # the checks report from threads of their own
        self.tool = ""  # the call running
        self.total = 0  # the examples of the node, when the call started
        self.running: dict[str, float] = {}  # example: when its check started
        self.checked: list = []  # the outcomes of the examples checked so far by the call
        self.profiling = ""
        app.displays.append(self)
        self.number = len(app.displays) - 1

    @property
    def open(self) -> bool:
        return bool(self.stack)

    # ------------------------------------------------------------ for the screen's timer (its own thread)
    def examples(self, node, outcomes):
        """The draft on the examples as the session opens (a resumed one too): the examples panel and, at the root,
        the bar's count, before any call checks them."""
        if not outcomes:
            return
        now = time.monotonic()
        with self.lock:
            seen = self.app.examples_seen.setdefault(Rich.name(node), {})
            self.app.example_nodes[Rich.name(node)] = node
            for o in outcomes:
                seen[o.example] = (o, now, "the draft as the session opened")
        if self.parent is None and len(self.stack) == 1:
            self.app.passing = f"{sum(o.ok for o in outcomes)}/{len(outcomes)} examples pass"
            self.app.plan_from_state()  # the opening may have gone on with a plan, or set one aside

    def progress(self, event, name, outcome=None):
        """An example checked by the call running (checks.check_all, from its threads)."""
        with self.lock:
            if event == "start":
                self.running[name] = time.monotonic()
            elif event == "done":
                self.running.pop(name, None)
                self.checked.append(outcome)
                node = self.stack[-1][2] if self.stack else None
                if outcome is not None and node is not None:  # the examples panel: the latest of each
                    try:
                        seen = self.app.examples_seen.setdefault(Rich.name(node), {})
                        self.app.example_nodes[Rich.name(node)] = node
                        seen[outcome.example] = (outcome, time.monotonic(), getattr(self, "tool", ""))
                    except Exception:  # noqa: BLE001 - the panel never stops the work
                        pass
            elif event == "profile":
                self.profiling = name

    def checking(self) -> Text | None:
        """The examples the call running has checked, and those still running with their time."""
        with self.lock:
            if not self.running and not self.checked:
                return None
            now = time.monotonic()
            done, total = len(self.checked), self.total
            ok = sum(1 for o in self.checked if getattr(o, "ok", False))
            shown = Text(f"{done}" + (f" of {total}" if total >= done + len(self.running) else "") + " checked")
            if done:
                shown += Text(" · ") + Text(f"{ok} pass", style="green")
                if done > ok:
                    shown += Text(" · ") + Text(f"{done - ok} not", style="red")
            if self.running:
                slow = sorted(self.running.items(), key=lambda kv: kv[1])[:4]
                shown += Text(" · running ") + Text(", ".join(f"{n} {now - t:.0f}s" for n, t in slow),
                                                    style="yellow")
                if len(self.running) > len(slow):
                    shown += Text(f" and {len(self.running) - len(slow)} more")
            if self.profiling:
                shown += Text(f" · {self.profiling} timed out: profiling its grounding", style="yellow")
            return shown

    def expected_wait(self) -> float | None:
        """The seconds the server should take before the first token: the new tokens it reads (the tool results
        since the last answer: the rest it has read already) at the speed of the latest turns; None before any."""
        if not self.speeds or not self.new_tokens:
            return None
        speed = sorted(self.speeds)[len(self.speeds) // 2]
        return max(1.0, self.new_tokens / speed)

    def wait_line(self) -> Text:
        """A turn asked and no token yet: the server reads the conversation (the longer it is, the longer before
        the first token), or it is slow; with how long the last turn waited, to tell which."""
        waited = time.monotonic() - self.since
        shown = Text(f"{self.status}: ", style="bold")
        reading = f"reading ~{_tokens(self.context)} tokens" if self.context else "reading the prompt"
        shown += Text(reading + " ", style="bold")
        expected = self.expected_wait()
        if expected is not None:
            shown += Text(f"({waited:.0f}s of ~{expected:.0f}s: ~{_tokens(self.new_tokens)} new tokens)", style="dim")
        else:
            shown += Text(f"({waited:.0f}s", style="dim")
            if self.first_token is not None:
                shown += Text(f"; last turn: first token after {self.first_token:.0f}s", style="dim")
            shown += Text(")", style="dim")
        expected = self.expected_wait()
        if expected is not None and waited > max(20.0, 3 * expected):
            shown += Text(" · slower than expected: a busy server, or the conversation read again?", style="yellow")
        elif expected is None and self.first_token is not None and waited > max(30.0, 3 * self.first_token):
            shown += Text(" · slower than before: a busy server?", style="yellow")
        if self.after:
            shown += Text(f" · after {_short(self.after, 50)}", style="dim")
        return shown

    # ------------------------------------------------------------ on the screen's thread
    def _ui(self, function, *arguments) -> None:
        try:
            self.app.call_from_thread(function, *arguments)
        except RuntimeError:  # the screen is gone (left, or not running)
            pass

    def _keep(self, event: str, *arguments) -> None:
        self.app.events.append((self.number, event, arguments))

    @property
    def inside(self):
        return self.stack[-1][0] if self.stack else self.base

    def _mount(self, widget, where=None) -> None:
        (where or self.inside).mount(widget)
        self.app.follow(new=True)

    # ------------------------------------------------------------ the events
    def session(self, node, level, conversation, went_on=""):
        self._keep("session", node, level, conversation, went_on)
        how = resumed_title(went_on)
        self.went_on = went_on.removeprefix("chat ").strip()
        title = f"{how[:1].upper()}{how[1:]} on {Rich.name(node)}" + (" (the root)" if node.parent is None else "") + f"  {conversation}"
        block = Session(title)
        if self.parent is not None or self.stack:  # a subproblem's: under the call that started it
            block.add_class("nested")
        self.app.tally["sessions"] += 1
        if self.app.root is None:
            self.app.root = node
        where = self.inside
        self._ui(self._mount, block, where)
        self.stack.append((block.body, block, node, time.monotonic()))
        self.status, self.since = "the first turn", time.monotonic()
        if self.parent is None and len(self.stack) == 1:
            self.app.plan_from_state()

    def preparing(self, text):
        """Before the first turn (an opening that checks the draft can take a while): a block that moves."""
        self._keep("preparing", text)
        self.status, self.since, self.waiting = text, time.monotonic(), False
        if self.streaming is None:
            self.streaming = Item(Text(f"{SPINNERS['waiting'][0]} {text}", style="cyan"), opened=False,
                                  classes="thought streaming")
            self._ui(self._mount, self.streaming)

    def history(self, messages):
        """A resumed session's conversation so far, open (each call on its line, as it was shown): what the model
        thought and said, its calls and their results (its opening and tiger's reminders left out)."""
        items, calls, turns = [], {}, 0
        for message in messages or []:
            for part in getattr(message, "parts", []):
                kind = getattr(part, "part_kind", "")
                if kind == "thinking" and part.content.strip():
                    thought = part.content.strip()
                    items.append(Item(Text.assemble(("✻ ", "dim"), (f"thought · {_n(len(thought.splitlines()), 'line')}",
                                                                  "italic dim")),
                                      whole=_after(_md(thought, "italic dim")), classes="thought"))
                elif kind == "text" and part.content.strip():
                    items.append(Para(Text("● ", style="white"), _md(part.content.strip())))
                elif kind == "tool-call":
                    try:
                        arguments = part.args_as_dict()
                    except Exception:  # noqa: BLE001 - arguments that do not parse: shown as they are
                        arguments = {}
                    calls[part.tool_call_id] = (part.tool_name, arguments)
                elif kind == "tool-return":
                    name, arguments = calls.pop(part.tool_call_id, (part.tool_name, {}))
                    content, reminders = _split_reminders(str(part.content))
                    if self.parent is None and len(self.stack) == 1:  # the plan panel and the bar's step, as they were
                        self._planned(name, arguments, content)
                    lines = [line for line in content.strip().splitlines() if line.strip()]
                    first = lines[0] if lines else "(nothing)"
                    line = call_line(name, arguments)
                    rest = line[len(name):].strip()
                    title = Text.assemble(("● ", f"bold {STATE_COLOUR[_klass(first)]}"), (name, "bold"),
                                          f"({_short(rest, TITLE_CHARS - len(name))})" if rest else "")
                    said = Text(_short(first, 140), style=_style(first))
                    if len(lines) > 1:
                        said.append(f"  (+{len(lines) - 1} lines)", style="dim")
                    shown = _lines(content, skill=name == "skill") or [Text("")]
                    items.append(Item(title, short=_under(_hang(said)),
                                      whole=_under(_hang(shown[0]), *[_after(x) for x in shown[1:]]),
                                      classes="call"))
            if getattr(message, "kind", "") == "response":
                turns += 1
        if not items:
            return
        block = Session(f"Earlier in this session: {_n(turns, 'turn')}", items, collapsed=False)  # seen: a click folds it
        block.ended = " · what the model did before it " + {"done": "called done", "ask": "asked the human"}.get(
            getattr(self, "went_on", ""), "was stopped")
        block.add_class("history")
        self._ui(self._mount, block, self.inside)

    def turn(self, number, turns, context=0):
        self._keep("turn", number, turns, context)
        if self.parent is None:  # the root's task: what ctrl+c cancels in a chat (at once, even while it waits)
            try:
                import asyncio
                self.app.turn_task = (asyncio.get_running_loop(), asyncio.current_task())
            except RuntimeError:
                pass
        self.app.tally["turns"] += 1
        with self.lock:
            self.running, self.checked, self.profiling = {}, [], ""
        self.thinking, self.text, self.tokens, self.kind = [], [], 0, ""
        self.status, self.since = f"turn {number} of {turns}", time.monotonic()
        node = self.stack[-1][2] if self.stack else None
        self.record = TurnTokens(getattr(node, "template_name", "") or "", number, context)
        depth, above = 0, self.parent
        while above is not None:  # a subproblem's session: its display forked from its parent's
            depth, above = depth + 1, above.parent
        self.record.level = depth + max(len(self.stack) - 1, 0)
        self.app.token_turns.append(self.record)
        if self.previous_context is not None and self.first_token and context:  # the last turn: how fast it read
            read = context - self.answer_tokens - self.previous_context  # its prompt, less what the server had
            if read > 50 and self.first_token > 0.2:
                self.speeds = (self.speeds + [read / self.first_token])[-READ_SPEEDS:]
        self.previous_context = context or None
        self.new_tokens, self.sent_chars = int(self.sent_chars / CHARS_PER_TOKEN), 0
        self.waiting, self.context, self.turn_line = True, context, f"turn {number}/{turns}"
        if self.streaming is None:  # the block of the answer: the wait first, then what the model thinks
            self.streaming = Item(Text(f"{SPINNERS['waiting'][0]} {self.status}", style="cyan"), opened=False,
                                  classes="thought streaming")
            self._ui(self._mount, self.streaming)

    def stream(self, kind, delta, tokens, seconds):
        self._keep("stream", kind, delta, tokens, seconds)
        if kind == "waiting":  # llm.WAITING: the server failed, the turn is asked again after a while
            self.status, self.since, self.waiting = delta, time.monotonic(), False
            return
        if self.waiting:
            self.waiting, self.first_token = False, time.monotonic() - self.since
        (self.thinking if kind == "thinking" else self.text).append(delta)
        self.tokens, self.seconds, self.kind = tokens, seconds, kind
        if (record := getattr(self, "record", None)) is not None:  # each piece streamed: about one token
            if kind == "thinking":
                record.thinking += 1
            else:
                record.text += 1
        if self.streaming is None:
            self.streaming = Item(self.streaming_title(), whole=None, opened=False, classes="thought streaming")
            self._ui(self._mount, self.streaming)

    def stop_wanted(self) -> bool:
        return self.app.stopping >= 1 and self.app.commands is None

    def heard(self) -> list[str]:
        """What the user wrote since the last turn (tiger solve's box): the root session's, taken once."""
        found = []
        while self.parent is None and not self.app.heard.empty():
            found.append(self.app.heard.get_nowait())
        return found

    def action(self) -> str:
        """What the session does now, in a few words, for the bar."""
        turn = getattr(self, "turn_line", "")
        if self.app.listening and self.parent is None:
            doing = "your turn: write below"
        elif self.running_call:
            doing = self.tool
        elif self.kind:
            doing = "thinking" if self.kind == "thinking" else "writing"
        elif self.waiting:
            doing = "waiting"
        else:
            doing = self.status
        return " · ".join(x for x in (turn, doing) if x)

    def streaming_title(self) -> Text:
        doing = self.reasoning_verb() if self.kind == "thinking" else "writing"
        return Text.assemble(("✻ ", "cyan"), (f"{doing}… ", "italic"),
                             (f"({self.seconds:.0f}s · ↓ {_tokens(self.tokens)} tokens)", "dim"))

    def reasoning_verb(self) -> str:
        """The line of the reasoning only: a verb picked once per turn (the bar, the panels and the thought once done
        say thinking), and still ... past a minute."""
        if not getattr(self, "verb", None):
            self.verb = random.choice(REASONING_VERBS)
        return ("still " if self.seconds >= STILL_AFTER else "") + self.verb

    def show_running(self, spin: str) -> None:
        """The line of the call running, animated (on the screen's timer): a spinner for its bullet, its time, and
        under it what it does now (the examples it checks)."""
        block = self.last_call
        if not self.running_call or block is None or self.call_line is None:
            return
        title = Text.assemble((f"{spin} ", "bold cyan"), self.call_line,
                              (f"  {time.monotonic() - self.since:.0f}s", "dim"))
        under = []
        if (checking := self.checking()) is not None:
            under.append(Text.assemble(("⎿ ", "dim"), checking))
        short = under + ([_after(*self.call_short)] if self.call_short else [])
        whole = under + ([_after(*self.call_whole)] if self.call_whole else [])  # opened: the whole edit or program
        block.set(title, short=_under(*short) if short else None, whole=_under(*whole) if whole else None)

    def show_streaming(self, frame: int = 0) -> None:
        """The block of the answer coming (on the screen's timer): what the turn waits for, then the last lines of
        what the model thinks or writes (opened: all of it so far)."""
        block = self.streaming
        if block is None:
            return
        if not self.kind and self.parent is None and self.app.listening:  # a chat, prepared: it waits for the user
            block.short = None  # the examples checked: no line under it
            block.set(Text.assemble(("✓ ", "green"), ("ready", "bold"),
                                    (" · the draft is checked; the model waits for your message below", "dim")))
            return
        if not self.kind:
            what = self.wait_line() if self.waiting else Text.assemble(
                (f"{self.status} ", "bold"), (f"({time.monotonic() - self.since:.0f}s)", "dim"))
            checking = None if self.waiting else self.checking()  # the opening checks the draft: its examples
            block.set(Text.assemble((f"{spinner('waiting', frame)} ", "cyan"), what),
                      short=_after(Text.assemble(("⎿ ", "dim"), checking)) if checking is not None else None)
            return
        thinking = self.kind == "thinking"
        spin = spinner("thinking" if thinking else "writing", frame)
        text, thought = "".join(self.text).strip(), "".join(self.thinking).strip()
        lines = LIVE_LINES * (3 if self.verbose else 1)
        every = [_md(thought, "italic dim")] if thought else []  # as markdown while it streams too
        every += [_md(text)] if text else []
        parts = []
        if thought:
            kept = thought.splitlines()
            if len(kept) > lines and not text:
                parts.append(Text("…", style="italic dim"))
            parts.append(_md("\n".join(kept[-(lines if not text else 3):]), "italic dim"))
        if text:
            parts.append(_md("\n".join(text.splitlines()[-lines:])))
        total = len(thought.splitlines()) + len(text.splitlines())
        shown = min(total, lines if not (thought and text) else 3 + lines)
        scope = (f" · all {_n(total, 'line')}" if block.opened or shown >= total else
                 f" · its last {shown} of {total} lines")
        block.set(Text.assemble((f"{spin} ", "cyan" if thinking else "white"), self.streaming_title()[2:],
                                (scope, "dim")),
                  short=_after(*parts) if parts else None, whole=_after(*every) if every else None)
        self.app.follow()

    def answer(self, message):
        self._keep("answer", message)
        self.tokens = max(self.tokens, int(message.get("tokens") or 0))  # the server's count: the tool calls too
        self.answer_tokens, self.sent_chars = self.tokens, 0
        self.waiting = False  # an answer that did not stream (or no token of it did) ends the wait too
        self.app.tally["tokens"] += self.tokens
        thought = (message.get("thinking") or "".join(self.thinking)).strip()
        if (record := getattr(self, "record", None)) is not None:
            if not record.thinking and not record.text and thought:  # not streamed: from its length
                record.thinking = int(len(thought) / CHARS_PER_TOKEN)
            if not record.text and not self.text and (said := (message.get("content") or "").strip()):
                record.text = int(len(said) / CHARS_PER_TOKEN)
            record.total = max(self.tokens, record.thinking + record.text)
            record.first_token = self.first_token if self.first_token is not None else None
            record.seconds = self.seconds
            record.answered = time.monotonic()
        block, self.streaming, self.verb = self.streaming, None, None
        if thought:
            title = Text("✻ ", style="dim") + Text(f"thought for {self.seconds:.0f}s, {self.tokens} tokens",
                                                     style="italic dim") + Text(
                f" · {_n(len(thought.splitlines()), 'line')}", style="dim")
            whole = _after(_md(thought, "italic dim"))
            if block is not None:  # the block it streamed in: folded, the whole thought when opened
                def fold():
                    block.short, block.whole = None, whole
                    block.title = title
                    block.collapsed = True
                    block.remove_class("streaming")
                self._ui(fold)
            else:
                self._ui(self._mount, Item(title, whole=whole, classes="thought"))
        elif block is not None:  # only the text streamed: it is the line below
            self._ui(block.remove)
        text = (message.get("content") or "").strip()
        if text:
            self._ui(self._mount, Para(Text("● ", style="white"), _md(text)))
        self.thinking, self.text, self.kind = [], [], ""

    def _call_title(self, state: str) -> Text:
        return Text.assemble(("● ", f"bold {STATE_COLOUR[state]}"), self.call_line)

    def _planned(self, name: str, arguments: dict, content: str) -> None:
        """The root's plan, from a call and its result: its parts (a plan accepted) and the step written now."""
        if name == "plan" and content.startswith("Planned") and isinstance(arguments.get("parts"), list):
            self.app.plan_parts = [p for p in arguments["parts"] if isinstance(p, dict)]
            self.app.plan_from_state()  # a plan written whole has no step: the bar says the plan
        if m := STEP.search(content):
            self.app.step = f"step {m[1]}/{m[2]}: {_short(m[3], 40)}"
            self.app.step_brief = content
        elif m := ALL_STEPS.search(content):
            self.app.step = f"all {m[1]} steps written"
        if STEP_VIEW.search(content):
            self.app.step_view = content

    def call(self, name, arguments):
        self._keep("call", name, arguments)
        self.arguments = arguments if isinstance(arguments, dict) else {}
        self.app.tally["calls"] += 1
        self.call_started = time.monotonic()
        if (record := getattr(self, "record", None)) is not None:
            import json
            record.calls.append((name, len(json.dumps(arguments or {}, ensure_ascii=False))))
        node = self.stack[-1][2] if self.stack else None
        with self.lock:
            self.tool, self.running, self.checked, self.profiling = name, {}, [], ""
            try:
                self.total = len(node.examples) if node is not None else 0
            except Exception:  # noqa: BLE001 - only for the count shown
                self.total = 0
        a = arguments or {}
        line = call_line(name, arguments)
        rest = line[len(name):].strip()
        self.call_line = Text.assemble((name, "bold"), f"({_short(rest, TITLE_CHARS - len(name))})" if rest else "")
        self.call_short, self.call_whole = [], []
        if name == "edit" and ("old_text" in a or "new_text" in a):
            change = diff_lines(str(a.get("old_text", "")), str(a.get("new_text", "")))
            self.call_short = change[:DIFF_LINES] + ([_more(len(change) - DIFF_LINES)] if len(change) > DIFF_LINES
                                                     else [])
            self.call_whole = change
        elif name in WRITTEN and (said := "\n\n".join(str(a.get(k) or "").strip() for k in WRITTEN[name]
                                                         if str(a.get(k) or "").strip())):
            self.call_whole = [_md(said)]
        elif name == "write" and a.get("program"):
            code = str(a["program"]).rstrip()
            lines = code.splitlines()
            self.call_short = [highlight.syntax("\n".join(lines[:PREVIEW]), theme="ansi_dark")] + (
                [_more(len(lines) - PREVIEW)] if len(lines) > PREVIEW else [])
            self.call_whole = [highlight.syntax(code, theme="ansi_dark")]
        block = Item(self._call_title("working"), short=_after(*self.call_short) if self.call_short else None,
                     whole=_after(*self.call_whole) if self.call_whole else None,  # opens while it runs too
                     opened=False, classes="call")
        self._ui(self._mount, block)
        self.last_call = block
        self.status, self.since = f"{name}…", time.monotonic()
        self.running_call, self.waiting = True, False

    def result(self, name, text):
        self._keep("result", name, text)
        if (record := getattr(self, "record", None)) is not None and getattr(self, "call_started", None):
            record.ran.append((name, time.monotonic() - self.call_started, "plain"))
            self.call_started = None
        self.running_call = False  # before its line is set: the timer no longer animates it
        self.sent_chars += len(text)
        block = self.last_call
        if block is None:
            return
        content, reminders = _split_reminders(text)
        lines = [line for line in content.strip().splitlines() if line.strip()]
        first = lines[0] if lines else "(nothing)"
        said = Text(_short(first, 140), style=_style(first))
        if len(lines) > 1:
            said.append(f"  (+{len(lines) - 1} line{'s' if len(lines) != 2 else ''})", style="dim")
        if reminders:
            said.append(f"  ⚑ {len(reminders)} reminder{'s' if len(reminders) != 1 else ''}", style="yellow")
        short = [_hang(said)] + ([_after(*self.call_short)] if self.call_short else [])
        shown = _lines(content, skill=name == "skill")
        whole = [_hang(shown[0] if shown else Text(""))] + [_after(x) for x in shown[1:]] + [
            _after(*_lines("⚑ " + r.strip(), "yellow"))
                                                        for r in reminders] + (
            [_after(*self.call_whole)] if self.call_whole else [])
        self.after = f"{name}: {_short(first, 60)}"
        klass = _klass(first)
        if reminders and klass == "plain":
            klass = "warned"
        if self.parent is None and len(self.stack) == 1:  # the root's plan: the step it writes now
            self._planned(name, getattr(self, "arguments", {}), content)
        if self.parent is None and len(self.stack) == 1 and (m := PASSING.search(content)):
            self.app.passing = (f"{m[1]}/{m[2]} examples pass" if m[1] else f"{m[3]}/{m[3]} examples pass")
        title = self._call_title(klass)
        if (record := getattr(self, "record", None)) is not None and record.ran and record.ran[-1][0] == name:
            record.ran[-1] = (name, record.ran[-1][1], klass)  # for the calls panel: how it came back

        def show():
            block.set(title, _under(*short), _under(*whole))
            if name in AGENT_TOOLS:  # a decision of the model's (decompose, ask, done): seen whole
                block.collapsed = False
        self._ui(show)

    def note(self, text):
        self._keep("note", text)
        self._ui(self._mount, Para(Text("◦ ", style="dim"), Text(text, style="dim")))
        self.status, self.since = text, time.monotonic()

    def end(self, report):
        self._keep("end", report)
        if not self.stack:
            return
        _, block, node, start = self.stack.pop()
        ended = report.ended or "ended"
        said = (f" · {ended} after {report.turns} turns, {(time.monotonic() - start) / 60:.1f} min"
                + (f": {_short(report.reason, 80)}" if report.reason else ""))

        def close():
            block.ended = said
            block.collapsed = bool(self.stack or self.parent is not None)  # a session inside another: folded
            block.show_title()
        self._ui(close)
        self.last_call = None

    def forked(self) -> "TextualDisplay":
        """The display of a session beside others (display.fork): its work goes under this session's work."""
        return TextualDisplay(self.app, self.inside, self.verbose, parent=self)

    # ------------------------------------------------------------ the human, at the terminal
    def pause(self) -> None:
        """The screen gives the terminal back (a question to the human): it waits until resume."""
        self._suspended = self.app.suspend()
        self._ui(self._suspended.__enter__)

    def resume(self) -> None:
        if getattr(self, "_suspended", None) is not None:
            self._ui(self._suspended.__exit__, None, None, None)
            self._suspended = None


def _all_children(report) -> list:
    return [c for child in getattr(report, "children", []) for c in (child, *_all_children(child))]


def run(work, console: Console, verbose: bool = False, about: str = "", commands=None, messages: bool = False):
    """work(display) on the screen; then the record printed on console. Its result, or its exception again. With
    commands (tiger chat), the user writes in a box at the bottom: work gets their messages from display.app.listen;
    commands(text) says what a /command shows ("show", text), sends to the model ("send", text) or why not. With
    messages (tiger solve), a box too: what the user writes there reaches the model at its next turn
    (display.heard)."""
    from tiger import asp
    asp.solve("a.", 1, 30)  # clingo's process server starts now, with the real stderr (the screen replaces it)
    app = TigerApp(work, verbose, about, commands, messages)
    app.run()
    app.record(console)
    if app.error is not None:
        raise app.error
    return app.outcome
