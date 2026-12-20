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
import re
import threading
import time

from rich.console import Console, Group
from rich.table import Table
from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Vertical, VerticalScroll
from textual.widgets import Collapsible, Footer, Static

from tiger import highlight
from tiger.display import (AGENT_TOOLS, Display, Rich, _split_reminders, call_line,
                           fork as rich_fork)

SPINNER = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
LIVE_LINES = 12  # of what the model thinks or writes now, under its session (3 times as many with --verbose)
PASSING = re.compile(r"\b(?:(\d+) of (\d+)|All (\d+)) examples pass")  # in a result: how the draft does
OUTCOME_COLOUR = {"done": "green", "ask": "yellow", "waiting": "yellow"}  # any other end: red
TITLE_CHARS = 110  # of a block's title line


def _style(line: str) -> str:
    """As display.Rich colours a line of a result."""
    if " fail" in line or "does not run" in line or line.startswith("Not "):
        return "red"
    if ("pass" in line and "fail" not in line) or line.startswith(("Recorded", "Done", "All")):
        return "green"
    return ""


def _klass(line: str) -> str:
    """The CSS class of a call's block, by the first line of its result: some examples passing is a warning."""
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


class TigerApp(App):
    """The screen: the blocks, what the model does now, the sessions' status lines."""

    TITLE = "tiger"

    CSS = """
    #header { dock: top; height: 1; background: $primary; color: $text; text-style: bold; padding: 0 1; }
    #header.ended { background: $success; }
    #header.failed { background: $error; }
    #log { height: 1fr; }
    #summary { height: auto; border: round $success; padding: 0 1; margin: 1 0 0 0; }
    #summary.failed { border: round $error; }
    .session > CollapsibleTitle { color: $text; background: $boost; text-style: bold; }
    .thought > CollapsibleTitle { color: $text-muted; text-style: italic; }
    .good > CollapsibleTitle { color: $success; }
    .bad > CollapsibleTitle { color: $error; }
    .warned > CollapsibleTitle { color: $warning; }
    .working > CollapsibleTitle { color: $secondary; }
    #status { height: auto; display: none; }
    .live { height: auto; border-left: solid $accent 60%; padding: 0 0 0 1; margin: 0 0 0 1; }
    Collapsible { border: none; padding: 0; margin: 0; background: transparent; }
    Collapsible > Contents { padding: 0 0 0 2; height: auto; }
    CollapsibleTitle { padding: 0; }
    .line { height: auto; }
    """
    BINDINGS = [Binding("ctrl+c", "stop", "stop the session", priority=True),
                Binding("e", "expand", "open all"), Binding("c", "collapse", "fold all"),
                Binding("q", "leave", "leave (when it ended)")]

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
        yield Footer()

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
        if self.finished:
            status.update(Text("ended: browse the blocks; on leaving (q) the record is printed in the terminal",
                               style="dim"))
            status.display = True
            return
        spin = SPINNER[self.frame % len(SPINNER)]
        for display in self.displays:
            if display.open:
                display.stack[-1][4].update(display.live(spin))

    def _header(self) -> None:
        header = self.query_one("#header", Static)
        name = Rich.name(self.root) if self.root is not None else ""
        state = ("finished" if self.ended_ok and self.error is None else "ended") if self.finished else "working"
        parts = [f"tiger {self.about}".strip(), name, state, _clock(time.monotonic() - self.start),
                 _n(self.tally['turns'], "turn"), _n(self.tally['tokens'] + sum(d.tokens for d in self.displays if d.kind), "token"), _n(self.tally['calls'], "call")]
        if self.passing:
            parts.append(self.passing)
        header.update(Text(" · ".join(p for p in parts if p)))
        header.set_class(self.finished and self.ended_ok and self.error is None, "ended")
        header.set_class(self.finished and not (self.ended_ok and self.error is None), "failed")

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
        status = self.query_one("#status", Static)
        status.update(Text("stopping (Ctrl-C again to leave at once)", style="yellow"))
        status.display = True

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
        self.stack: list[tuple[Vertical, Collapsible, object, float, Static]] = []  # (inside, block, node, start,
        # live: at the end of the session's block, what it does now)
        self.last_call: Collapsible | None = None
        self.last_body: Static | None = None
        self.thinking: list[str] = []
        self.text: list[str] = []
        self.kind, self.tokens, self.seconds = "", 0, 0.0
        self.status, self.since = "starting", time.monotonic()
        self.code = ""  # the program a write or edit sent, shown in its block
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
            shown = Text(f"  examples: {done}" + (f" of {total}" if total >= done + len(self.running) else "")
                         + " checked")
            if done:
                shown += Text(" · ") + Text(f"{ok} pass", style="green")
                if done > ok:
                    shown += Text(" · ") + Text(f"{done - ok} not", style="red")
            if self.running:
                slow = sorted(self.running.items(), key=lambda kv: kv[1])[:6]
                shown += Text(" · running ") + Text(", ".join(f"{n} {now - t:.0f}s" for n, t in slow),
                                                    style="yellow")
                if len(self.running) > len(slow):
                    shown += Text(f" and {len(self.running) - len(slow)} more")
            if self.profiling:
                shown += Text(f"\n  {self.profiling}: timed out, its grounding is being profiled", style="yellow")
            return shown

    def live(self, spin: str) -> Text:
        """What the session does now: a status line, and the last lines the model thinks or writes."""
        what = (f"{'thinking' if self.kind == 'thinking' else 'writing'} · {self.tokens:,} tokens · "
                f"{self.seconds:.0f}s" if self.kind else f"{self.status} · {time.monotonic() - self.since:.0f}s")
        shown = Text(f"{spin} {what}", style="bold")
        if not self.kind and (checking := self.checking()) is not None:
            shown += Text("\n") + checking
        text, thought = "".join(self.text).strip(), "".join(self.thinking).strip()
        lines = LIVE_LINES * (3 if self.verbose else 1)
        if text:
            shown += Text("\n" + "\n".join(text.splitlines()[-lines:]))
        elif thought:
            shown += Text("\n" + "\n".join(thought.splitlines()[-lines:]), style="italic dim")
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

    def _mount(self, widget) -> None:
        _put(self.inside, widget)
        self.app.follow()

    # ------------------------------------------------------------ the events
    def session(self, node, level, conversation, went_on=""):
        self._keep("session", node, level, conversation, went_on)
        how = {"": "session", "stopped": "session resumed", "chat ": "chat", "chat stopped": "chat resumed"}.get(
            went_on, "session")
        title = f"{how} on {Rich.name(node)}" + (" (the root)" if node.parent is None else "") + f"  {conversation}"
        live = Static(classes="live")
        inside = Vertical(live, classes="line")
        block = Collapsible(inside, title=title, collapsed=False, classes="session")
        self.app.tally["sessions"] += 1
        if self.app.root is None:
            self.app.root = node
        self._ui(self._mount, block)
        self.stack.append((inside, block, node, time.monotonic(), live))
        self.status, self.since = "the first turn", time.monotonic()

    def turn(self, number, turns, context=0):
        self._keep("turn", number, turns, context)
        self.app.tally["turns"] += 1
        with self.lock:
            self.running, self.checked, self.profiling = {}, [], ""
        self.thinking, self.text, self.tokens, self.kind = [], [], 0, ""
        self.status, self.since = f"turn {number} of {turns}, waiting for the model", time.monotonic()

    def stream(self, kind, delta, tokens, seconds):
        self._keep("stream", kind, delta, tokens, seconds)
        (self.thinking if kind == "thinking" else self.text).append(delta)
        self.tokens, self.seconds, self.kind = tokens, seconds, kind

    def answer(self, message):
        self._keep("answer", message)
        self.app.tally["tokens"] += self.tokens
        thought = (message.get("thinking") or "".join(self.thinking)).strip()
        if thought:
            self._ui(self._mount, Collapsible(Static(Text(thought, style="italic dim"), classes="line"),
                                              title=f"✻ thought for {self.seconds:.0f}s, {self.tokens} tokens",
                                              classes="thought"))
        text = (message.get("content") or "").strip()
        if text:
            self._ui(self._mount, Static(Text("● ", style="white") + Text(text), classes="line"))
        self.thinking, self.text, self.kind = [], [], ""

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
        line = call_line(name, arguments)
        self.code = ""
        if name in ("write", "edit") and arguments:
            self.code = str(arguments.get("program") or arguments.get("new_text") or "").rstrip()
        body = Static(highlight.syntax(self.code, theme="ansi_dark") if self.code else Text("…", style="dim"),
                      classes="line")
        block = Collapsible(body, title=f"● {_short(line)}", collapsed=False, classes="working")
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
        klass = _klass(first)
        if self.parent is None and len(self.stack) == 1 and (m := PASSING.search(content)):
            self.app.passing = (f"{m[1]}/{m[2]} examples pass" if m[1] else f"{m[3]}/{m[3]} examples pass")

        def show():
            body.update(Group(*parts))
            block.title = title
            block.remove_class("working")
            block.add_class(klass)
            if reminders and klass == "plain":
                block.add_class("warned")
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
        _, block, node, start, live = self.stack.pop()
        ended = report.ended or "ended"
        said = (f" · {ended} after {report.turns} turns, {(time.monotonic() - start) / 60:.1f} min"
                + (f": {_short(report.reason, 80)}" if report.reason else ""))

        def close():
            live.remove()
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


def _put(container, widget) -> None:
    """A block into a session's container: before its live area, which stays last."""
    live = next((child for child in container.children if child.has_class("live")), None)
    if live is not None:
        container.mount(widget, before=live)
    else:
        container.mount(widget)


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
