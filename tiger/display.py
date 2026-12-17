"""What tiger shows while it works, as Claude Code does in its terminal: each session, the model's reasoning as it
comes (a live preview, then one line), its text, every tool call and what came back, the reminders.

The session reports events to a Display (session, turn, stream, answer, call, result, note, end); the base class
shows nothing. Status shows one line (tiger bench); Rich shows the work (tiger solve, tiger examples), and with
verbose the reasoning and the programs in full.
"""

import time

from rich.console import Console, Group
from rich.live import Live
from rich.markup import escape
from rich.panel import Panel
from rich.spinner import Spinner
from rich.syntax import Syntax
from rich.text import Text

PREVIEW_LINES = 6  # lines of the reasoning shown live while the model thinks
RESULT_LINES = 4  # lines of a tool's result shown (all with verbose)


class Display:
    """Shows nothing: a session with no display (tests, a library use of tiger)."""

    def session(self, node, level: int, conversation: str, went_on: str = "") -> None: ...
    def turn(self, number: int, turns: int, context: int = 0) -> None: ...
    def stream(self, kind: str, delta: str, tokens: int, seconds: float) -> None: ...
    def answer(self, message: dict) -> None: ...
    def call(self, name: str, arguments: dict) -> None: ...
    def result(self, name: str, text: str) -> None: ...
    def note(self, text: str) -> None: ...
    def end(self, report) -> None: ...


class Status(Display):
    """One line, updated: where the work is (tiger bench, and every command with a spinner)."""

    def __init__(self, update):
        self.update = update
        self.where = ""

    def session(self, node, level, conversation, went_on=""):
        self.where = Rich.name(node)
        self.update(f"{self.where}: session")

    def turn(self, number, turns, context=0):
        self.update(f"{self.where}: turn {number}")

    def stream(self, kind, delta, tokens, seconds):
        self.update(f"{self.where}: {'thinking' if kind == 'thinking' else 'writing'}, {tokens} tokens, {seconds:.0f}s")

    def call(self, name, arguments):
        self.update(f"{self.where}: {name}")

    def note(self, text):
        self.update(f"{self.where}: {text}")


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
        "find_templates": lambda: f"\"{a.get('query', '')}\"",
        "skill": lambda: str(a.get("name", "")),
        "todo": lambda: f"{len(a['items'])} items" if isinstance(a.get("items"), list) else "",
        "remember": lambda: str(a.get("note", ""))[:80],
        "add_examples": lambda: ", ".join(str(e.get("name", "")) for e in a.get("examples") or [] if isinstance(e, dict)),
        "decompose": lambda: ", ".join(str(s.get("name", "")) for s in a.get("subproblems") or [] if isinstance(s, dict))
        + (" (split of the program)" if a.get("split_program") else ""),
        "plan": lambda: ("split: " if str(a.get("split", "")).lower() == "true" else "one program: ")
        + ", ".join(str(x.get("name", "")) for x in a.get("parts") or [] if isinstance(x, dict)),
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
        return Group(*parts)

    def _refresh(self):
        if self.live is not None:
            self.live.refresh()

    def _status(self, text: str) -> None:
        self.status, self.since = text, time.monotonic()

    @staticmethod
    def name(node) -> str:
        return node.template_name if node.template_name != "tiger" else node.path.name

    @property
    def pad(self) -> str:
        return "  " * max(len(self.levels) - 1, 0)

    def print(self, *things, **kw):
        if not self.quiet:
            self.console.print(*things, **kw)

    # ------------------------------------------------------------ the events
    def session(self, node, level, conversation, went_on=""):
        self.levels.append((node, time.monotonic()))
        how = {"": "session", "stopped": "session resumed", "chat ": "chat", "chat stopped": "chat resumed"}.get(
            went_on, "session")
        where = self.name(node) + (" (the root)" if node.template_name == "tiger" else "")
        self.print(Text(f"{self.pad}╭ {how} on {where}", style="bold")
                   + Text(f"  {conversation}", style="dim"))
        self._status(f"{self.name(node)}: the first turn")
        self.sent = ["the node: its text, examples and solution, the templates, the skills, the memory"]
        self._refresh()

    def turn(self, number, turns, context=0):
        self.thinking, self.text, self.tokens, self.kind = [], [], 0, ""
        self.reading, self.sent, self.context = self.sent or ["the reminder of tiger"], [], context
        node = self.levels[-1][0] if self.levels else None
        self._status(f"{self.name(node) if node else ''}: turn {number} of {turns}, waiting for the model")
        self._refresh()

    def stream(self, kind, delta, tokens, seconds):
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
                self.print(Syntax(code.rstrip(), "prolog", theme="ansi_dark", padding=(0, 0, 0, len(self.pad) + 4)))
        self._status(f"{name}…")
        self._refresh()

    def result(self, name, text):
        body, reminders = _split_reminders(text)
        lines = [line for line in body.strip().splitlines() if line.strip()]
        self.sent.append(f"{name}: {lines[0] if lines else '(nothing)'}")
        shown = lines if self.verbose else lines[:RESULT_LINES]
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
            self.print(Text(f"{self.pad}  ⚑ ", style="yellow") + Text(first if not self.verbose else r.strip(),
                                                                       style="yellow"))

    def note(self, text):
        self.print(Text(f"{self.pad}  ◦ {text}", style="dim"))
        self._status(text)
        self._refresh()

    def end(self, report):
        node, start = self.levels[-1] if self.levels else (None, time.monotonic())
        colour = {"done": "green", "ask": "yellow", "error": "red", "stopped": "yellow"}.get(report.ended, "white")
        self.print(Text(f"{self.pad}╰ ", style="bold") + Text(f"{report.ended or 'ended'}", style=f"bold {colour}")
                   + Text(f" after {report.turns} turns, {(time.monotonic() - start) / 60:.1f} min"
                          + (f": {escape(' '.join(report.reason.split()))[:120]}" if report.reason else ""), style="dim"))
        if self.levels:
            self.levels.pop()
        self._refresh()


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
