"""What tiger shows while it works, as Claude Code does in its terminal: each session, the model's reasoning as it
comes (a live preview, then one line), its text, every tool call and what came back, the reminders.

The session reports events to a Display (session, turn, stream, answer, call, result, note, end); the base class
shows nothing. Status shows one line (tiger bench); Rich shows the work (tiger solve, tiger examples), and with
verbose the reasoning and the programs in full.
"""

import io
import time

from rich.console import Console, Group
from rich.live import Live
from rich.markup import escape
from rich.panel import Panel
from rich.spinner import Spinner
from rich.text import Text

from tiger import highlight

PREVIEW_LINES = 6  # lines of the reasoning shown live while the model thinks
SIDE_LINES = 8  # lines of the panel of a session running beside others (its last lines, then its stream)
RESULT_LINES = 4  # lines of a tool's result shown (all with verbose)
AGENT_LINES = 40  # of a tool that ran sessions on subproblems (decompose, subproblem): their outcomes and
# reports are what the parent learns, so they are shown
AGENT_TOOLS = ("decompose", "subproblem")


def resumed_title(went_on: str) -> str:
    """What a session block is called: went_on is "chat " for a chat, then how the conversation gone on with had
    ended ("stopped", "done", "ask"; "" for a new one)."""
    return ("chat" if went_on.startswith("chat") else "session") + (
        " resumed" if went_on.removeprefix("chat ").strip() else "")


class Display:
    """Shows nothing: a session with no display (tests, a library use of tiger)."""

    def session(self, node, level: int, conversation: str, went_on: str = "") -> None: ...
    def turn(self, number: int, turns: int, context: int = 0) -> None: ...  # turns: the limit, 0 for none
    def stream(self, kind: str, delta: str, tokens: int, seconds: float) -> None: ...
    def answer(self, message: dict) -> None: ...
    def call(self, name: str, arguments: dict) -> None: ...
    def result(self, name: str, text: str) -> None: ...
    def pause(self) -> None: ...
    def resume(self) -> None: ...
    def preparing(self, text: str) -> None:  # what the session does before its first turn (it may take a while)
        ...

    def history(self, messages: list) -> None:  # a resumed session: its conversation so far
        ...

    def stop_wanted(self) -> bool:  # the user asked to stop at the next turn (the screen's first ctrl+c)
        return False

    def heard(self) -> list[str]:  # what the user wrote to the model while it worked (tiger solve's box)
        return []
    def note(self, text: str) -> None: ...
    def end(self, report) -> None: ...
    def progress(self, event: str, name: str, outcome=None) -> None: ...  # of the examples a tool checks

    def examples(self, node, outcomes: list) -> None:  # the draft on the examples as a session opens (resumed too)
        ...


class Status(Display):
    """One line, updated: where the work is (tiger bench, and every command with a spinner). Sessions inside
    sessions are a stack: when one ends, the line is its parent's again. Sessions beside each other (fork) share
    the line, one part each."""

    def __init__(self, update, board: dict | None = None):
        self.update = update
        self.board = board if board is not None else {}  # each Status of the line (id): what it shows
        self.stack: list[str] = []  # the sessions open in this Status, the innermost last

    @property
    def where(self) -> str:
        return self.stack[-1] if self.stack else ""

    def _show(self, text: str | None) -> None:
        if text is None:
            self.board.pop(id(self), None)
        else:
            self.board[id(self)] = f"{self.where}: {text}"
        if self.board:
            self.update(" · ".join(self.board.values()))

    def session(self, node, level, conversation, went_on=""):
        self.stack.append(Rich.name(node))
        self._show("session")

    def turn(self, number, turns, context=0):
        self._show(f"turn {number}")

    def stream(self, kind, delta, tokens, seconds):
        if kind == "waiting":  # llm.WAITING: why the turn waits
            self._show(delta)
            return
        self._show(f"{'thinking' if kind == 'thinking' else 'writing'}, {tokens} tokens, {seconds:.0f}s")

    def call(self, name, arguments):
        self._show(name)

    def preparing(self, text):
        self._show(text)

    def note(self, text):
        self._show(text)

    def end(self, report):
        if self.stack:
            self.stack.pop()
        self._show(f"back, {report.ended or 'ended'} below" if self.stack else None)


def call_line(name: str, arguments: dict) -> str:
    """A tool call in a line: the tool and what it was given, in short."""
    a = arguments or {}

    def lines(key):
        n = len(str(a.get(key, "")).splitlines())
        return f"{n} line{'s' if n != 1 else ''}"

    detail = {
        "write": lambda: lines("program"),
        "edit": lambda: f"{lines('old_text')} → {lines('new_text')}",
        "run": lambda: " ".join(x for x in (
            str(a.get("input", ""))[:40].replace("\n", " "),
            f"show {a['show']}" if a.get("show") else "",
            f"+ {lines('rules')}" if a.get("rules") else "",
            "rules alone" if str(a.get("draft", "")).lower() == "false" else "") if x),
        "template": lambda: str(a.get("name", "")),
        "read": lambda: "expanded" if str(a.get("expanded", "")).lower() == "true" else "",
        "find_templates": lambda: f"\"{a.get('query', '')}\"",
        "skill": lambda: str(a.get("name", "")),
        "todo": lambda: f"{len(a['items'])} items" if isinstance(a.get("items"), list) else "",
        "remember": lambda: str(a.get("note", ""))[:80],
        "add_examples": lambda: ", ".join(str(e.get("name", "")) for e in a.get("examples") or [] if isinstance(e, dict)),
        "decompose": lambda: ", ".join(str(s.get("name", "")) for s in a.get("subproblems") or [] if isinstance(s, dict))
        + (" (split of the program)" if a.get("split_program") else ""),
        "subproblem": lambda: str(a.get("name", "")),
        "ask": lambda: str(a.get("question", ""))[:80],
        "done": lambda: str(a.get("reason", ""))[:80],
    }.get(name, lambda: "")
    try:
        text = detail()
    except (TypeError, AttributeError, KeyError):
        text = ""
    return f"{name}  {' '.join(text.split())}".rstrip()


class Rich(Display):
    """The work as it happens, in the terminal."""

    def __init__(self, console: Console | None = None, verbose: bool = False, quiet: bool = False):
        self.console = console or Console()
        self.verbose = verbose
        self.quiet = quiet  # only the live part, cleared each turn (tiger bench prints its own lines)
        self.reading: list[str] = []  # what the model reads this turn: the results it was sent, or a message
        self.sent: list[str] = []  # the results of this turn's calls: what it reads in the next
        self.context = 0  # tokens of the conversation, as the last call counted them
        self.levels: list[tuple[object, float]] = []  # (node, start) of the sessions open, the innermost last
        self.live: Live | None = None
        self.thinking: list[str] = []
        self.text: list[str] = []
        self.tokens, self.seconds, self.kind = 0, 0.0, ""
        self.status = "starting"
        self.since = time.monotonic()  # when the status began: the seconds waited are shown

    # ------------------------------------------------------------ the live part: spinner and preview
    def __enter__(self):
        self.live = Live(console=self.console, refresh_per_second=8, transient=True, get_renderable=self._live)
        self.live.__enter__()
        return self

    def __exit__(self, *exc):
        if self.live is not None:
            self.live.__exit__(*exc)
            self.live = None

    def pause(self) -> None:
        """The live part stops, for the user to type (tiger chat)."""
        if self.live is not None:
            self.live.stop()

    def resume(self) -> None:
        if self.live is not None:
            self._status("the model reads your message")
            self.sent = ["your message"]
            self.live.start()

    def _live(self):
        """A box with what the model does now (reads, thinks or writes), cleared when its answer comes; under it the
        spinner with the status."""
        parts = []
        shown = 3 * PREVIEW_LINES if self.verbose else PREVIEW_LINES
        room = max(self.console.width - len(self.pad) - 6, 20)
        thought, text = "".join(self.thinking).strip(), "".join(self.text).strip()
        if text:
            title, lines, style = "writing", text.splitlines()[-shown:], ""
        elif thought:
            title, lines, style = "thinking", thought.splitlines()[-shown:], "italic"
        elif self.reading:
            title, style = "the model reads" + (f" a conversation of ~{self.context} tokens" if self.context else ""), ""
            lines = self.reading[:shown]
        else:
            lines = []
        if lines:
            body = Text("\n".join(line if len(line) <= room else line[:room - 1] + "…" for line in lines), style=style)
            parts.append(Panel(body, title=title, title_align="left", border_style="dim", style="dim",
                               padding=(0, 1), width=self.console.width - len(self.pad)))
        what = f"{self.status} · {time.monotonic() - self.since:.0f}s" if not self.kind else (
            f"{'thinking' if self.kind == 'thinking' else 'writing'} · {self.tokens} tokens · {self.seconds:.0f}s")
        parts.append(Spinner("dots", text=Text(f"{self.pad}{what}", style="cyan")))
        if sides := list(getattr(self, "sides", {}).values()):
            parts.append(self._side_panels(sides))
        return Group(*parts)

    def _side_panels(self, sides: list["Buffered"]):
        """A panel per session running beside the others, one below the other, each as wide as the terminal."""
        return Group(*(side.panel(self.console.width) for side in sides))

    def _refresh(self):
        if self.live is not None:
            self.live.refresh()

    def beside(self, label: str, side: "Buffered | None") -> None:
        """A session running beside others, with its own panel in the live part (None: it ended, its panel goes)."""
        if not hasattr(self, "sides"):
            self.sides: dict[str, Buffered] = {}
        if side is None:
            self.sides.pop(label, None)
        else:
            self.sides[label] = side
        if isinstance(self, Buffered):  # nested: up to the display that is live
            self.main.beside(label, side)
            return
        self._refresh()

    def _status(self, text: str) -> None:
        self.status, self.since = text, time.monotonic()

    @staticmethod
    def name(node) -> str:
        return node.template_name if node.parent is not None else node.path.name

    @property
    def pad(self) -> str:
        return "  " * max(len(self.levels) - 1, 0)

    def print(self, *things, **kw):
        if not self.quiet:
            self.console.print(*things, **kw)

    # ------------------------------------------------------------ the events
    def session(self, node, level, conversation, went_on=""):
        self.levels.append((node, time.monotonic()))
        how = resumed_title(went_on)
        where = self.name(node) + (" (the root)" if node.parent is None else "")
        self.print(Text(f"{self.pad}╭ {how} on {where}", style="bold")
                   + Text(f"  {conversation}", style="dim"))
        self._status(f"{self.name(node)}: the first turn")
        self.sent = ["the node: its text, examples and solution, the templates, the skills, the memory"]
        self._refresh()

    def turn(self, number, turns, context=0):
        self.thinking, self.text, self.tokens, self.kind = [], [], 0, ""
        self.reading, self.sent, self.context = self.sent or ["the reminder of tiger"], [], context
        node = self.levels[-1][0] if self.levels else None
        self._status(f"{self.name(node) if node else ''}: turn {number}{f' of {turns}' if turns else ''}, waiting for the model")
        self._refresh()

    def stream(self, kind, delta, tokens, seconds):
        if kind == "waiting":  # llm.WAITING: why the turn waits
            self.print(Text(f"{self.pad}◦ {delta}", style="yellow"))
            return
        (self.thinking if kind == "thinking" else self.text).append(delta)
        self.tokens, self.seconds, self.kind = tokens, seconds, kind
        self._refresh()

    def answer(self, message):
        thought = (message.get("thinking") or "".join(self.thinking)).strip()
        if thought:
            self.print(Text(f"{self.pad}✻ thought for {self.seconds:.0f}s, {self.tokens} tokens", style="dim"))
            if self.verbose:
                self.print(Text("\n".join(f"{self.pad}  {line}" for line in thought.splitlines()), style="dim italic"))
        text = (message.get("content") or "").strip()
        if text:
            self.print(Text(self.pad + "● ", style="white") + Text(text))
        self.thinking, self.text, self.kind = [], [], ""
        self._refresh()

    def call(self, name, arguments):
        line = call_line(name, arguments)
        head, _, rest = line.partition("  ")
        self.print(Text(self.pad + "● ", style="green") + Text(head, style="bold") + Text(("  " + rest) if rest else ""))
        if self.verbose and name in ("write", "edit") and arguments:
            code = arguments.get("program") or arguments.get("new_text") or ""
            if code.strip():
                self.print(highlight.syntax(code.rstrip(), theme="ansi_dark", padding=(0, 0, 0, len(self.pad) + 4)))
        self._status(f"{name}…")
        self._refresh()

    def result(self, name, text):
        body, reminders = _split_reminders(text)
        lines = [line for line in body.strip().splitlines() if line.strip()]
        self.sent.append(f"{name}: {lines[0] if lines else '(nothing)'}")
        shown = lines if self.verbose else lines[:AGENT_LINES if name in AGENT_TOOLS else RESULT_LINES]
        room = max(self.console.width - len(self.pad) - 5, 20)
        if not self.verbose:
            shown = [line if len(line) <= room else line[:room - 1] + "…" for line in shown]
        for i, line in enumerate(shown):
            style = "red" if (" fail" in line or "does not run" in line or line.startswith("Not ")) else (
                "green" if ("pass" in line and "fail" not in line) or line.startswith(("Recorded", "Done", "All")) else "")
            self.print(Text(f"{self.pad}  {'⎿' if i == 0 else ' '} ", style="dim") + Text(line, style=style))
        if len(lines) > len(shown):
            self.print(Text(f"{self.pad}    … {len(lines) - len(shown)} more lines", style="dim"))
        for r in reminders:
            first = r.strip().splitlines()[0] if r.strip() else ""
            if not self.verbose and len(first) > room:  # one line, indented as the session's
                first = first[:room - 1] + "…"
            self.print(Text(f"{self.pad}  ⚑ ", style="yellow") + Text(first if not self.verbose else r.strip(),
                                                                       style="yellow"))

    def note(self, text):
        self.print(Text(f"{self.pad}  ◦ {text}", style="dim"))
        self._status(text)
        self._refresh()

    def preparing(self, text):
        self._status(text)
        self._refresh()

    def history(self, messages):
        turns = sum(1 for m in messages or [] if getattr(m, "kind", "") == "response")
        if turns:
            self.note(f"resumed after {turns} turns (tiger show, or the screen, has them)")

    def end(self, report):
        node, start = self.levels[-1] if self.levels else (None, time.monotonic())
        colour = {"done": "green", "ask": "yellow", "error": "red", "stopped": "yellow"}.get(report.ended, "white")
        self.print(Text(f"{self.pad}╰ ", style="bold") + Text(f"{report.ended or 'ended'}", style=f"bold {colour}")
                   + Text(f" after {report.turns} turns, {(time.monotonic() - start) / 60:.1f} min"
                          + (f": {escape(' '.join(report.reason.split()))[:120]}" if report.reason else ""), style="dim"))
        if self.levels:
            self.levels.pop()
        self._refresh()


class Buffered(Rich):
    """A session that runs beside others (subproblems solved at once): what it shows is kept, and printed whole on
    the main display when it ends, indented as a session inside the parent's; nothing live."""

    def __init__(self, main: Rich):
        self.buffer = io.StringIO()
        console = Console(file=self.buffer, width=main.console.width, force_terminal=main.console.is_terminal,
                          color_system=main.console.color_system)
        super().__init__(console, main.verbose, main.quiet)
        self.main = main
        self.levels = list(main.levels)
        self.depth = len(self.levels)
        self.label = ""

    def _status(self, text: str) -> None:  # what it does now: its panel on the main display
        super()._status(text)
        if self.label:
            self.main.beside(self.label, self)

    def panel(self, width: int) -> Panel:
        """Its own display, in the live part of the main one: what it does now, its last lines, and what the
        model writes or thinks as it comes."""
        what = (f"{'thinking' if self.kind == 'thinking' else 'writing'} · {self.tokens} tokens · {self.seconds:.0f}s"
                if self.kind else f"{self.status} · {time.monotonic() - self.since:.0f}s")
        room = max(width - 4, 10)
        printed = Text.from_ansi(self.buffer.getvalue().rstrip("\n")).split("\n") if self.buffer.getvalue() else []
        printed = [line for line in printed if line.plain.strip() and not line.plain.lstrip().startswith("╭ ")]
        indent = min((len(line.plain) - len(line.plain.lstrip(" ")) for line in printed), default=0)
        printed = [line[indent:] for line in printed]  # the session's own indentation is the panel's
        streaming = "".join(self.text or self.thinking).strip().splitlines()
        tail = streaming[-(SIDE_LINES // 2):] if streaming else []
        lines = printed[-(SIDE_LINES - len(tail)):] + [Text(t, style="italic dim") for t in tail]
        body = Text("\n").join(line if len(line.plain) <= room else line[:room - 1] + Text("…") for line in lines)
        return Panel(body or Text("starting", style="dim"), title=Text(f"{self.label} · {what}", style="cyan"),
                     title_align="left", border_style="cyan dim", width=width, height=SIDE_LINES + 2)

    def session(self, node, level, conversation, went_on=""):
        if len(self.levels) == self.depth:  # its own session: said at once on the main display
            self.label = self.name(node)
            self.main.print(Text(f"{self.pad}  ◦ {self.label}: a session beside the others (shown when it ends)",
                                 style="dim"))
        super().session(node, level, conversation, went_on)

    def end(self, report):
        super().end(report)
        if len(self.levels) <= self.depth:  # its own session is over: its lines go out together
            text = self.buffer.getvalue().rstrip("\n")
            self.buffer.seek(0)
            self.buffer.truncate()
            self.main.beside(self.label, None)
            if text:
                self.main.print(Text.from_ansi(text))


def fork(display: Display) -> Display:
    """The display of a session that runs beside others: Rich's is buffered (inside a buffered one, into its
    buffer: the blocks keep their order), the others are shared as they are."""
    if hasattr(display, "forked"):  # a display that knows its own (tiger/tui.py)
        return display.forked()
    if isinstance(display, Status):
        return Status(display.update, display.board)
    return Buffered(display) if isinstance(display, Rich) else display


def _split_reminders(text: str) -> tuple[str, list[str]]:
    """A tool's result without its <system-reminder> blocks, and the blocks."""
    reminders, out, rest = [], [], text
    while "<system-reminder>" in rest:
        before, _, after = rest.partition("<system-reminder>")
        inside, _, rest = after.partition("</system-reminder>")
        out.append(before)
        reminders.append(inside)
    out.append(rest)
    return "".join(out), reminders
