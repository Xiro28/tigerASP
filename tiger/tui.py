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
import difflib
import re
import threading
import time

from rich.console import Console, Group
from rich.padding import Padding
from rich.table import Table
from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Vertical, VerticalScroll
from textual.widgets import Static

from tiger import highlight
from tiger.display import (AGENT_TOOLS, Display, Rich, _split_reminders, call_line,
                           fork as rich_fork)

SPINNER = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
LIVE_LINES = 12  # the last lines the model thinks or writes, in its block while it does (3 times as many with
# --verbose)
PREVIEW = 4  # lines of a program written, shown under its call before it is opened
DIFF_LINES = 10  # lines of an edit's change, shown under its call before it is opened
PASSING = re.compile(r"\b(?:(\d+) of (\d+)|All (\d+)) examples pass")  # in a result: how the draft does
OUTCOME_COLOUR = {"done": "green", "ask": "yellow", "waiting": "yellow"}  # any other end: red
TITLE_CHARS = 110  # of a call's line
STATE_COLOUR = {"working": "cyan", "good": "green", "bad": "red", "warned": "yellow", "plain": "white"}
HELP = ("click a call, a thought or a session to open or fold it · drag to select, ctrl+c to copy · e open all · "
        "c fold all · ctrl+c stop (nothing selected) · q leave (when it ended) · ? this help")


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


def _under(*parts) -> Padding:
    """What goes under a call's line, indented."""
    return Padding(Group(*parts), (0, 0, 0, 2))


def _after(*parts) -> Padding:
    """What goes under the ⎿ line, as far in as its text."""
    return Padding(Group(*parts), (0, 0, 0, 2))


RENDER_WIDTH = 240  # the width a block's content is laid out at, as text: lines longer than the screen wrap


def as_text(renderable) -> Text:
    """A renderable (code, a diff, padding) as one Text with its colours: Textual selects text only (a drag of the
    mouse, then ctrl+c to copy)."""
    console = Console(width=RENDER_WIDTH, color_system="truecolor", file=io.StringIO(), legacy_windows=False)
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


class Item(Static):
    """A line that opens on a click: a call (its short form shown under it, the whole when open) or a thought (only
    its line, the reasoning when open)."""

    def __init__(self, title: Text, short=None, whole=None, opened: bool = False, classes: str = ""):
        self.title, self.short, self.whole, self.opened = title, short, whole, opened
        super().__init__(self.content(), classes=("item " + classes).strip())  # built in the session's thread

    def content(self) -> Text:
        shown = self.whole if self.opened and self.whole is not None else self.short
        return as_text(Group(self.title, shown)) if shown is not None else self.title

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

    def on_click(self) -> None:
        if self.screen.selections:  # the end of a drag that selected text: not a click to open
            return
        self.collapsed = not self.collapsed


class SessionTitle(Static):
    def on_click(self) -> None:
        self.parent.collapsed = not self.parent.collapsed


class Session(Vertical):
    """A session: its title line, and its work indented under it."""

    def __init__(self, title: str):
        self.title_text, self.ended, self._collapsed = title, "", False
        self.heading = SessionTitle(self.heading_text(), classes="session-title")  # built in the session's thread
        self.body = Vertical(classes="session-body")
        super().__init__(self.heading, self.body, classes="session")

    def heading_text(self) -> Text:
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


class TigerApp(App):
    """The screen: a dim line of stats, the work, a status line per session running."""

    TITLE = "tiger"

    CSS = """
    #header { dock: top; height: 1; background: $primary; color: $text; text-style: bold; padding: 0 1; }
    #header.ended { background: $success; }
    #header.failed { background: $error; }
    #log { height: 1fr; padding: 0 1; }
    #summary { height: auto; border: round $success; padding: 0 1; margin: 1 0 0 0; }
    #summary.failed { border: round $error; }
    #status { dock: bottom; height: auto; max-height: 50%; padding: 0 1; border-top: solid $panel-lighten-2; }
    .session { height: auto; }
    .session-title { height: auto; }
    .session-body { height: auto; padding: 0 0 0 2; }
    .nested { padding: 0 0 0 2; }
    .item { height: auto; margin: 1 0 0 0; }
    .line { height: auto; margin: 1 0 0 0; }
    """
    BINDINGS = [Binding("ctrl+c", "stop", "stop the session", priority=True),
                Binding("e", "expand", "open all"), Binding("c", "collapse", "fold all"),
                Binding("q", "leave", "leave (when it ended)"), Binding("question_mark", "help", "help")]

    def __init__(self, work, verbose: bool = False, about: str = ""):
        super().__init__()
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

    def compose(self) -> ComposeResult:
        yield Static(id="header")
        yield VerticalScroll(id="log")
        yield Static(id="status")

    def on_mount(self) -> None:
        log = self.query_one("#log", VerticalScroll)
        main = TextualDisplay(self, log, self.verbose)
        self.thread = threading.Thread(target=self._run, args=(main,), daemon=True)
        self.thread.start()
        self.set_interval(0.2, self._tick)

    def _run(self, display: "TextualDisplay") -> None:
        try:
            self.outcome = self.work(display)
            self.summary = self._summary(self.outcome)  # here: the examples' status runs clingo
        except BaseException as e:  # KeyboardInterrupt (stop) included: the caller raises it again
            self.error = e
        finally:
            try:
                self.call_from_thread(self._finished)
            except RuntimeError:  # the screen is gone already
                pass

    def _finished(self) -> None:
        self.finished = True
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

    def follow(self, always: bool = False) -> None:
        """The log scrolled to its end once the new block is laid out, unless the user scrolled up to read."""
        log = self.query_one("#log", VerticalScroll)
        if always or log.scroll_y >= log.max_scroll_y - 2:
            self.call_after_refresh(log.scroll_end, animate=False)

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
        table.add_row(Text("ended", style=f"bold {colour}"), Text(report.ended or "?", style=f"bold {colour}")
                      + (Text(f": {_short(report.reason, 200)}") if report.reason else Text("")))
        try:
            status = checks.status(report.node)
        except Exception:  # noqa: BLE001 - the stats never fail the work
            status = self.passing
        if status:
            table.add_row("examples", Text(status, style=_style(status) or "bold"))
        children = _all_children(report)
        table.add_row("time", f"{_clock(time.monotonic() - self.start)}"
                      + (f" ({report.seconds / 60:.1f} min in the session)" if report.seconds else ""))
        table.add_row("turns", f"{self.tally['turns']}"
                      + (f" in {1 + len(children)} sessions" if children else ""))
        table.add_row("tokens", f"{self.tally['tokens']:,} generated")
        tools = sorted(report.tools.items(), key=lambda kv: -kv[1]) if report.tools else []
        table.add_row("tool calls", f"{self.tally['calls']}" + (": " + ", ".join(f"{k} {v}" for k, v in tools[:8])
                                                               + (", …" if len(tools) > 8 else "") if tools else ""))
        if report.tried:
            best = max(report.tried, key=lambda a: (a.passed, a.number))
            table.add_row("attempts", f"{len(report.tried)} recorded; the best passed {best.passed}/{best.total}")
        for child in children:
            colour = OUTCOME_COLOUR.get(child.ended, "red")
            table.add_row("subproblem", Text(f"{child.node.template_name} ") + Text(child.ended, style=colour)
                          + Text(f" after {child.turns} turns", style="dim"))
        if getattr(report, "examples", None):
            table.add_row("examples written", ", ".join(report.examples))
        return table

    def _tick(self) -> None:
        self.frame += 1
        status = self.query_one("#status", Static)
        self._header()
        if self.stopping and not self.finished:
            return
        if self.finished:
            status.update(Text("ended: browse the work (click a line to open it); on leaving (q) the record is "
                               "printed in the terminal", style="dim"))
            return
        spin = SPINNER[self.frame % len(SPINNER)]
        for display in self.displays:
            display.show_streaming()
        lines = [display.live(spin) for display in self.displays if display.open]
        status.update(Text("\n").join(lines) if lines else Text(f"{spin} starting", style="dim"))

    def _header(self) -> None:
        header = self.query_one("#header", Static)
        name = Rich.name(self.root) if self.root is not None else ""
        state = ("finished" if self.ended_ok and self.error is None else "ended") if self.finished else "working"
        streaming = sum(d.tokens for d in self.displays if d.kind)
        parts = [f"tiger {self.about}".strip(), name, state, _clock(time.monotonic() - self.start),
                 _n(self.tally['turns'], "turn"), _n(self.tally['tokens'] + streaming, "token"),
                 _n(self.tally['calls'], "call")]
        if self.passing:
            parts.append(self.passing)
        header.update(Text(" · ".join(p for p in parts if p)) + Text("   ? help", style="not bold"))
        header.set_class(self.finished and self.ended_ok and self.error is None, "ended")
        header.set_class(self.finished and not (self.ended_ok and self.error is None), "failed")

    def action_stop(self) -> None:
        if selected := self.screen.get_selected_text():  # text selected with the mouse: ctrl+c copies it
            self.copy_to_clipboard(selected)
            self.screen.clear_selection()
            self.notify(f"copied {_n(len(selected.splitlines()) or 1, 'line')}", timeout=2)
            return
        if self.finished or self.thread is None:
            self.exit()
            return
        self.stopping += 1
        if self.stopping > 1:  # a second Ctrl-C: leave at once
            self.error = self.error or KeyboardInterrupt()
            self.exit()
            return
        ctypes.pythonapi.PyThreadState_SetAsyncExc(ctypes.c_ulong(self.thread.ident),
                                                   ctypes.py_object(KeyboardInterrupt))
        self.query_one("#status", Static).update(Text("stopping (Ctrl-C again to leave at once)", style="yellow"))

    def action_leave(self) -> None:
        if self.finished:
            self.exit()

    def action_help(self) -> None:
        self.notify(HELP, title="tiger", timeout=8)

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
        self.streaming: Item | None = None  # the block of what the model thinks or writes now, open while it does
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
    def progress(self, event, name, outcome=None):
        """An example checked by the call running (checks.check_all, from its threads)."""
        with self.lock:
            if event == "start":
                self.running[name] = time.monotonic()
            elif event == "done":
                self.running.pop(name, None)
                self.checked.append(outcome)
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

    def live(self, spin: str) -> Text:
        """What the session does now, in a line (with --verbose, the last lines the model thinks or writes too)."""
        who = Rich.name(self.stack[-1][2]) if self.stack and (self.parent is not None or len(self.stack) > 1) else ""
        head = Text(f"{spin} ", style="bold cyan") + (Text(f"{who}: ", style="bold") if who else Text(""))
        if self.kind:
            head += Text(f"{'thinking' if self.kind == 'thinking' else 'writing'}… ", style="bold") + Text(
                f"({self.seconds:.0f}s · ↓ {_tokens(self.tokens)} tokens)", style="dim")
        elif self.waiting:
            head += self.wait_line()
        else:
            head += Text(f"{self.status} ", style="bold") + Text(f"({time.monotonic() - self.since:.0f}s)",
                                                                  style="dim")
            if (checking := self.checking()) is not None:
                head += Text(" · ") + checking
        return head  # what it thinks or writes: in its block, above

    def wait_line(self) -> Text:
        """A turn asked and no token yet: the server reads the conversation (the longer it is, the longer before
        the first token), or it is slow; with how long the last turn waited, to tell which."""
        waited = time.monotonic() - self.since
        shown = Text(f"{self.status}: ", style="bold")
        reading = f"reading ~{_tokens(self.context)} tokens" if self.context else "reading the prompt"
        shown += Text(reading + " ", style="bold") + Text(f"({waited:.0f}s", style="dim")
        if self.first_token is not None:
            shown += Text(f"; last turn: first token after {self.first_token:.0f}s", style="dim")
        shown += Text(")", style="dim")
        if self.first_token is not None and waited > max(30.0, 3 * self.first_token):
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
        self.app.follow()

    # ------------------------------------------------------------ the events
    def session(self, node, level, conversation, went_on=""):
        self._keep("session", node, level, conversation, went_on)
        how = {"": "session", "stopped": "session resumed", "chat ": "chat", "chat stopped": "chat resumed"}.get(
            went_on, "session")
        title = f"{how} on {Rich.name(node)}" + (" (the root)" if node.parent is None else "") + f"  {conversation}"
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

    def turn(self, number, turns, context=0):
        self._keep("turn", number, turns, context)
        self.app.tally["turns"] += 1
        with self.lock:
            self.running, self.checked, self.profiling = {}, [], ""
        self.thinking, self.text, self.tokens, self.kind = [], [], 0, ""
        self.status, self.since = f"turn {number} of {turns}", time.monotonic()
        self.waiting, self.context = True, context

    def stream(self, kind, delta, tokens, seconds):
        self._keep("stream", kind, delta, tokens, seconds)
        if kind == "waiting":  # llm.WAITING: the server failed, the turn is asked again after a while
            self.status, self.since, self.waiting = delta, time.monotonic(), False
            return
        if self.waiting:
            self.waiting, self.first_token = False, time.monotonic() - self.since
        (self.thinking if kind == "thinking" else self.text).append(delta)
        self.tokens, self.seconds, self.kind = tokens, seconds, kind
        if self.streaming is None:
            self.streaming = Item(self.streaming_title(), whole=None, opened=True, classes="thought streaming")
            self._ui(self._mount, self.streaming)

    def streaming_title(self) -> Text:
        doing = "thinking" if self.kind == "thinking" else "writing"
        return Text.assemble(("✻ ", "cyan"), (f"{doing}… ", "italic"),
                             (f"({self.seconds:.0f}s · ↓ {_tokens(self.tokens)} tokens)", "dim"))

    def show_streaming(self) -> None:
        """The block of what the model thinks or writes now: its last lines (on the screen's timer)."""
        block = self.streaming
        if block is None or not self.kind:
            return
        text, thought = "".join(self.text).strip(), "".join(self.thinking).strip()
        lines = LIVE_LINES * (3 if self.verbose else 1)
        parts = []
        if thought:
            kept = thought.splitlines()
            parts.append(Text(("…\n" if len(kept) > lines and not text else "")
                              + "\n".join(kept[-(lines if not text else 3):]), style="italic dim"))
        if text:
            parts.append(Text("\n".join(text.splitlines()[-lines:])))
        block.set(self.streaming_title(), short=_under(*parts) if parts else None)
        self.app.follow()

    def answer(self, message):
        self._keep("answer", message)
        self.app.tally["tokens"] += self.tokens
        thought = (message.get("thinking") or "".join(self.thinking)).strip()
        block, self.streaming = self.streaming, None
        if thought:
            title = Text("✻ ", style="dim") + Text(f"thought for {self.seconds:.0f}s, {self.tokens} tokens",
                                                     style="italic dim")
            whole = _under(Text(thought, style="italic dim"))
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
            self._ui(self._mount, Static(Text("● ", style="white") + Text(text), classes="line"))
        self.thinking, self.text, self.kind = [], [], ""

    def _call_title(self, state: str) -> Text:
        return Text.assemble(("● ", f"bold {STATE_COLOUR[state]}"), self.call_line)

    def call(self, name, arguments):
        self._keep("call", name, arguments)
        self.app.tally["calls"] += 1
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
        elif name == "write" and a.get("program"):
            code = str(a["program"]).rstrip()
            lines = code.splitlines()
            self.call_short = [highlight.syntax("\n".join(lines[:PREVIEW]), theme="ansi_dark")] + (
                [_more(len(lines) - PREVIEW)] if len(lines) > PREVIEW else [])
            self.call_whole = [highlight.syntax(code, theme="ansi_dark")]
        block = Item(self._call_title("working"), short=_under(*self.call_short) if self.call_short else None,
                     opened=False, classes="call")
        self._ui(self._mount, block)
        self.last_call = block
        self.status, self.since = f"{name}…", time.monotonic()

    def result(self, name, text):
        self._keep("result", name, text)
        block = self.last_call
        if block is None:
            return
        content, reminders = _split_reminders(text)
        lines = [line for line in content.strip().splitlines() if line.strip()]
        first = lines[0] if lines else "(nothing)"
        said = Text.assemble(("⎿ ", "dim"), (_short(first, 140), _style(first)))
        if len(lines) > 1:
            said.append(f"  (+{len(lines) - 1} line{'s' if len(lines) != 2 else ''})", style="dim")
        if reminders:
            said.append(f"  ⚑ {len(reminders)} reminder{'s' if len(reminders) != 1 else ''}", style="yellow")
        short = [said] + ([_after(*self.call_short)] if self.call_short else [])
        every = Text("\n").join(Text(line, style=_style(line)) for line in lines)
        whole = [Text.assemble(("⎿ ", "dim"), every)] + [_after(Text("⚑ " + r.strip(), style="yellow"))
                                                        for r in reminders] + (
            [_after(*self.call_whole)] if self.call_whole else [])
        self.after = f"{name}: {_short(first, 60)}"
        klass = _klass(first)
        if reminders and klass == "plain":
            klass = "warned"
        if self.parent is None and len(self.stack) == 1 and (m := PASSING.search(content)):
            self.app.passing = (f"{m[1]}/{m[2]} examples pass" if m[1] else f"{m[3]}/{m[3]} examples pass")
        title = self._call_title(klass)

        def show():
            block.set(title, _under(*short), _under(*whole))
            if name in AGENT_TOOLS:  # a decision of the model's (decompose, ask, done): seen whole
                block.collapsed = False
        self._ui(show)

    def note(self, text):
        self._keep("note", text)
        self._ui(self._mount, Static(Text(f"◦ {text}", style="dim"), classes="line"))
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


def run(work, console: Console, verbose: bool = False, about: str = ""):
    """work(display) on the screen; then the record printed on console. Its result, or its exception again."""
    from tiger import asp
    asp.solve("a.", 1, 30)  # clingo's process server starts now, with the real stderr (the screen replaces it)
    app = TigerApp(work, verbose, about)
    app.run()
    app.record(console)
    if app.error is not None:
        raise app.error
    return app.outcome
