"""tiger's work in a Textual screen (tiger solve, tiger examples, at a terminal): the display of display.Rich, with
every block collapsible, as Claude Code shows its own work.

Each session is a block that holds its turns; a session inside it (a subproblem) is a block inside. Each tool call
is a block: its line (the tool, what it was given, the first line of what came back), and inside the arguments
(the program, for write and edit) and the whole result with tiger's reminders. The latest call stays open, the
earlier ones fold; the model's reasoning is a folded block. Under the blocks, what the model thinks or writes now
and a status line for each session running.

The session runs in a thread of its own and reports to the screen through call_from_thread. When it ends, the
screen stays for browsing until q; then the same lines display.Rich prints are printed to the terminal, so that
its scrollback keeps the record. Ctrl-C stops the session (KeyboardInterrupt in its thread, as at the terminal).
"""

import ctypes
import threading
import time

from rich.console import Console, Group
from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Vertical, VerticalScroll
from textual.widgets import Collapsible, Footer, Static

from tiger import highlight
from tiger.display import (AGENT_TOOLS, PREVIEW_LINES, Display, Rich, _split_reminders, call_line,
                           fork as rich_fork)

SPINNER = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
TITLE_CHARS = 110  # of a block's title line


def _style(line: str) -> str:
    """As display.Rich colours a line of a result."""
    if " fail" in line or "does not run" in line or line.startswith("Not "):
        return "red"
    if ("pass" in line and "fail" not in line) or line.startswith(("Recorded", "Done", "All")):
        return "green"
    return ""


def _short(text: str, room: int = TITLE_CHARS) -> str:
    text = " ".join(text.split())
    return text if len(text) <= room else text[:room - 1] + "…"


class TigerApp(App):
    """The screen: the blocks, what the model does now, the sessions' status lines."""

    CSS = """
    #log { height: 1fr; }
    #live { height: auto; max-height: 10; border: round $panel; padding: 0 1; color: $text-muted; display: none; }
    #status { height: auto; color: $accent; }
    Collapsible { border: none; padding: 0; margin: 0; background: transparent; }
    Collapsible > Contents { padding: 0 0 0 2; height: auto; }
    CollapsibleTitle { padding: 0; }
    .line { height: auto; }
    """
    BINDINGS = [Binding("ctrl+c", "stop", "stop the session", priority=True),
                Binding("e", "expand", "open all"), Binding("c", "collapse", "fold all"),
                Binding("q", "leave", "leave (when it ended)")]

    def __init__(self, work, verbose: bool = False):
        super().__init__()
        self.work = work  # work(display): the session, run in a thread of its own
        self.verbose = verbose
        self.outcome = None
        self.error: BaseException | None = None
        self.thread: threading.Thread | None = None
        self.finished = False
        self.stopping = 0
        self.displays: list["TextualDisplay"] = []  # every display, the main one first: their status lines
        self.events: list[tuple[int, str, tuple]] = []  # (display, event, arguments), for the record at the end
        self.frame = 0

    def compose(self) -> ComposeResult:
        yield VerticalScroll(id="log")
        yield Static(id="live")
        yield Static(id="status")
        yield Footer()

    def on_mount(self) -> None:
        log = self.query_one("#log", VerticalScroll)
        if hasattr(log, "anchor"):
            log.anchor()  # follows the bottom while the user has not scrolled up
        main = TextualDisplay(self, log, self.verbose)
        self.thread = threading.Thread(target=self._run, args=(main,), daemon=True)
        self.thread.start()
        self.set_interval(0.2, self._tick)

    def _run(self, display: "TextualDisplay") -> None:
        try:
            self.outcome = self.work(display)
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
        self.query_one("#live", Static).display = False
        self._tick()

    def _tick(self) -> None:
        self.frame += 1
        status = self.query_one("#status", Static)
        if self.finished:
            status.update(Text("finished: q to leave (the record is printed in the terminal); e opens every "
                               "block, c folds them", style="bold"))
            return
        lines = [d.status_line(SPINNER[self.frame % len(SPINNER)]) for d in self.displays if d.open]
        status.update(Text("\n").join(lines) if lines else Text("starting", style="dim"))
        live = self.query_one("#live", Static)
        preview = self.displays[0].preview() if self.displays else None
        live.display = preview is not None
        if preview is not None:
            live.update(preview)

    def action_stop(self) -> None:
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

    def action_expand(self) -> None:
        for block in self.query(Collapsible):
            block.collapsed = False

    def action_collapse(self) -> None:
        for block in self.query(Collapsible):
            block.collapsed = True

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
    """A session's events on the screen. A session beside others (fork) has a display of its own, whose blocks go
    into the parent's session block."""

    def __init__(self, app: TigerApp, where, verbose: bool, parent: "TextualDisplay | None" = None):
        self.app, self.verbose, self.parent = app, verbose, parent
        self.base = where  # the container its sessions go into
        self.stack: list[tuple[Vertical, Collapsible, object, float]] = []  # (inside, block, node, start)
        self.last_call: Collapsible | None = None
        self.last_body: Static | None = None
        self.thinking: list[str] = []
        self.text: list[str] = []
        self.kind, self.tokens, self.seconds = "", 0, 0.0
        self.status, self.since = "starting", time.monotonic()
        self.code = ""  # the program a write or edit sent, shown in its block
        app.displays.append(self)
        self.number = len(app.displays) - 1

    @property
    def open(self) -> bool:
        return bool(self.stack)

    # ------------------------------------------------------------ for the screen's timer (its own thread)
    def status_line(self, spin: str) -> Text:
        node = self.stack[-1][2] if self.stack else None
        where = Rich.name(node) if node is not None else ""
        what = (f"{'thinking' if self.kind == 'thinking' else 'writing'} · {self.tokens} tokens · "
                f"{self.seconds:.0f}s" if self.kind else f"{self.status} · {time.monotonic() - self.since:.0f}s")
        return Text(f"{spin} {where}: {what}")

    def preview(self) -> Text | None:
        shown = 3 * PREVIEW_LINES if self.verbose else PREVIEW_LINES
        text, thought = "".join(self.text).strip(), "".join(self.thinking).strip()
        if text:
            return Text("\n".join(text.splitlines()[-shown:]))
        if thought:
            return Text("\n".join(thought.splitlines()[-shown:]), style="italic")
        return None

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

    def _mount(self, widget) -> None:
        self.inside.mount(widget)

    # ------------------------------------------------------------ the events
    def session(self, node, level, conversation, went_on=""):
        self._keep("session", node, level, conversation, went_on)
        how = {"": "session", "stopped": "session resumed", "chat ": "chat", "chat stopped": "chat resumed"}.get(
            went_on, "session")
        title = f"{how} on {Rich.name(node)}" + (" (the root)" if node.parent is None else "") + f"  {conversation}"
        inside = Vertical(classes="line")
        block = Collapsible(inside, title=title, collapsed=False)
        self._ui(self._mount, block)
        self.stack.append((inside, block, node, time.monotonic()))
        self.status, self.since = "the first turn", time.monotonic()

    def turn(self, number, turns, context=0):
        self._keep("turn", number, turns, context)
        self.thinking, self.text, self.tokens, self.kind = [], [], 0, ""
        self.status, self.since = f"turn {number} of {turns}, waiting for the model", time.monotonic()

    def stream(self, kind, delta, tokens, seconds):
        self._keep("stream", kind, delta, tokens, seconds)
        (self.thinking if kind == "thinking" else self.text).append(delta)
        self.tokens, self.seconds, self.kind = tokens, seconds, kind

    def answer(self, message):
        self._keep("answer", message)
        thought = (message.get("thinking") or "".join(self.thinking)).strip()
        if thought:
            self._ui(self._mount, Collapsible(Static(Text(thought, style="italic dim"), classes="line"),
                                              title=f"✻ thought for {self.seconds:.0f}s, {self.tokens} tokens"))
        text = (message.get("content") or "").strip()
        if text:
            self._ui(self._mount, Static(Text("● ", style="white") + Text(text), classes="line"))
        self.thinking, self.text, self.kind = [], [], ""

    def call(self, name, arguments):
        self._keep("call", name, arguments)
        line = call_line(name, arguments)
        self.code = ""
        if name in ("write", "edit") and arguments:
            self.code = str(arguments.get("program") or arguments.get("new_text") or "").rstrip()
        body = Static(highlight.syntax(self.code, theme="ansi_dark") if self.code else Text("…", style="dim"),
                      classes="line")
        block = Collapsible(body, title=f"● {_short(line)}", collapsed=False)
        previous = self.last_call

        def add():
            if previous is not None:
                previous.collapsed = True  # the latest stays open
            self._mount(block)
        self._ui(add)
        self.last_call, self.last_body = block, body
        self.status, self.since = f"{name}…", time.monotonic()

    def result(self, name, text):
        self._keep("result", name, text)
        block, body = self.last_call, self.last_body
        if block is None or body is None:
            return
        content, reminders = _split_reminders(text)
        lines = [line for line in content.strip().splitlines() if line.strip()]
        first = lines[0] if lines else "(nothing)"
        shown = Text("\n").join(Text(line, style=_style(line)) for line in lines)
        for r in reminders:
            shown += Text("\n⚑ " + r.strip(), style="yellow")
        parts = ([highlight.syntax(self.code, theme="ansi_dark"), Text("")] if self.code else []) + [shown]
        title = f"{block.title} · {_short(first, 70)}" + (" ⚑" if reminders else "")

        def show():
            body.update(Group(*parts))
            block.title = title
            if name in AGENT_TOOLS:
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
            block.title = block.title + said
            if self.stack or self.parent is not None:  # a session inside another: folded once it ended
                block.collapsed = True
        self._ui(close)
        self.last_call = self.last_body = None

    def forked(self) -> "TextualDisplay":
        """The display of a session beside others (display.fork): its blocks go into this session's block."""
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


def run(work, console: Console, verbose: bool = False):
    """work(display) on the screen; then the record printed on console. Its result, or its exception again."""
    from tiger import asp
    asp.solve("a.", 1, 30)  # clingo's process server starts now, with the real stderr (the screen replaces it)
    app = TigerApp(work, verbose)
    app.run()
    app.record(console)
    if app.error is not None:
        raise app.error
    return app.outcome
