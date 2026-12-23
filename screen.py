"""The screen of tiger solve and tiger code at a terminal: what the agent does, as it does it.

Each step (ANALYZE, WRITE, ...) is a title with its work under it. The reasoning is a line, `✻ thought for 12s`; a tool
call is a line, `● clingo(12 lines on c1)`, coloured by how it came back, with the first line of its result; an encoding
is one too, with its change from the one before and the instances it runs on. A click (or e, for all) shows them whole.
The keys open the panels (support/panels.py). In the box at the bottom the user writes notes: the model reads them at its
next turn. The bar says how it goes.

The agent works in a thread of its own; its progress events (support/progress.py) come in a queue, read on the
screen's timer: only the screen's thread touches the blocks (support/blocks.py). When the agent ends the screen stays,
until q; then its lines are printed on the terminal. The screen comes from the tiger of Mario Alviano (branch
tiger-pydantic-ai, tiger/tui.py), on the steps and the events of tigerASP."""

import ctypes
import os
import queue
import random
import re
import signal
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from rich.console import Console
from rich.style import Style
from rich.table import Table
from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Static

from core import llm as llm_layer
from core.asp import run_limited
from core.folder import Folder
from support import highlight, panels, progress, runner
from support.blocks import (TITLE_CHARS, Clipboard, Item, Para, Prompt, Section, after, clock, counted, diff_lines, hang, md, more,
                            short, spinner, tokens, under)
from support.panels import Turn

STREAM_EVERY = 0.5  # seconds between two events of a streamed answer, while the screen shows it
TICK = 0.2  # seconds between two looks at the events
LIVE_LINES = 12  # the last lines of what the model thinks or writes, shown while it does
PREVIEW = 4  # lines of a program shown under its call before it is opened
DIFF_LINES = 10  # lines of an encoding's change shown before it is opened
VERBS = ("pondering", "mulling", "untangling", "musing", "puzzling", "weighing", "turning it over", "sifting", "piecing",
         "deliberating", "ruminating", "sketching", "connecting dots", "unknotting", "figuring", "reckoning", "contemplating")
MARK = {"working": "cyan", "good": "green", "bad": "red", "warned": "yellow", "plain": "white"}  # the bullet of a call
ENDS = ("DONE", "STOP")


def call_line(tool: str, args: dict) -> str:
    """What a call was given, in short."""
    def lines(key: str) -> str:
        return counted(len(str(args.get(key) or "").splitlines()), "line")
    if tool == "clingo":
        return (lines("code") if args.get("code") else str(args.get("path") or "")) + (f" on {args['instance']}" if args.get("instance") else "")
    if tool == "echo":
        return f"{args.get('path')}, {lines('text')}"
    if tool == "grep":
        return f"\"{args.get('pattern')}\"" + (f" in {args['path']}" if args.get("path") else "")
    return " ".join(str(v) for v in args.values() if v)


def klass(result: str) -> str:
    """How a tool call came back."""
    if re.search(r"^(error: |status: ERROR|there is no |give the code)|it cannot be written$", result, re.M):
        return "bad"
    return "good" if result.startswith("written ") else "plain"


def unescaped(text: str) -> str:
    """The JSON of an answer as it is written, readable: its line breaks and quotes."""
    return text.replace("\\n", "\n").replace('\\"', '"').replace("\\t", "\t")


class Screen(App):
    """The work of the agent on a folder. work(heard) runs it, in its thread; heard() gives it the user's notes."""

    TITLE = "tiger"
    AUTO_FOCUS = ""  # nothing has the focus until enter or a click on the box: the keys are the screen's
    CSS = """
    #bottom { dock: bottom; height: auto; }
    #sayrow { height: auto; background: $surface; border-top: wide $primary 70%; }
    #sayrow:focus-within { border-top: wide $primary; }
    #mark { width: 3; height: 1; padding: 0 0 0 1; color: $primary 70%; text-style: bold; }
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
    .section { height: auto; margin: 1 0 0 0; }
    .section-title { height: auto; background: #1f6feb 35%; padding: 0 1; }  /* ANALYZE and PLAN: blue */
    .section-body { height: auto; padding: 0 0 0 1; margin: 0 0 0 1; border-left: solid #1f6feb 70%; }
    .write > .section-title { background: #8957e5 40%; }  /* WRITE: purple */
    .write > .section-body { border-left: solid #8957e5 80%; }
    .correct > .section-title { background: #1a9e8f 40%; }  /* the steps after a run: teal */
    .correct > .section-body { border-left: solid #1a9e8f 80%; }
    .item, .line { height: auto; margin: 1 0 0 0; }
    """
    BINDINGS = [Binding("ctrl+c", "stop", "stop", priority=True), Binding("escape", "go_on", "go on"), Binding("q", "leave", "leave"),
                Binding("e", "fold(False)", "open all"), Binding("c", "fold(True)", "fold all"),
                Binding("end", "bottom", "the bottom"), Binding("ctrl+end", "bottom", "the bottom"),
                Binding("enter", "write", "write to the model")] + [
                Binding(key, f"panel('{key}')", name) for key, name in (
                    ("x", "the instances"), ("s", "the steps"), ("p", "the plan"), ("f", "the files"), ("m", "the time"),
                    ("l", "the calls"), ("t", "the tokens"), ("question_mark", "help"))]

    def __init__(self, work, folder: Folder, about: str = ""):
        super().__init__()
        self.work, self.folder, self.about = work, folder, about
        self.events: queue.SimpleQueue = queue.SimpleQueue()  # from the agent's thread
        self.notes: queue.SimpleQueue = queue.SimpleQueue()  # to it: what the user wrote
        self.thread = threading.Thread(target=self.run_work, daemon=True)
        self.outcome: dict | None = None  # what the work gave
        self.error: BaseException | None = None
        self.stopping = 0  # ctrl+c: 1, before the next turn; 2, now
        self.start, self.ended = time.monotonic(), None
        self.turns: list[Turn] = []
        self.blocks: list[tuple[int, object]] = []  # every block shown, with its indent: printed at the end
        self.section: Section | None = None  # the step now
        self.step_turns = 0  # the turns before it
        self.streaming: Item | None = None  # the block of the answer that comes
        self.kind, self.thought, self.wrote = "", "", ""  # what comes now: thinking or writing; its text
        self.came = self.came_before = 0  # tokens of the stream now, and of those before it in the same turn
        self.waiting, self.since, self.verb = "starting", time.monotonic(), VERBS[0]
        self.call: Item | None = None  # the call, or the encoding, that runs
        self.call_title, self.call_parts, self.call_start = Text(), ([], []), 0.0  # its line; what is under it, short and whole
        self.running_k: int | None = None  # the encoding that runs
        self.instances: dict[str, tuple[str, float]] = {}  # of that encoding: running, right, wrong or unsat, and since when
        self.passing = ""  # how the last encoding did
        self.frame, self.following, self.unseen = 0, True, 0  # following: the log scrolls to each new block
        self.copier = Clipboard()

    # ------------------------------------------------------------ the agent's thread

    def run_work(self) -> None:
        try:
            self.outcome = self.work(self.heard)
        except BaseException as e:  # noqa: BLE001 - KeyboardInterrupt (stop) too: raised again by show()
            self.error = e

    def heard(self) -> list[str]:
        """Asked by the agent before every turn: the user's new notes. A stop asked before is raised here."""
        if self.stopping:
            raise KeyboardInterrupt
        found = []
        while not self.notes.empty():
            found.append(self.notes.get())
        return found

    # ------------------------------------------------------------ the screen

    def compose(self) -> ComposeResult:
        with Vertical(id="bottom"):
            with Horizontal(id="jumprow"):
                yield Static(id="jump")
            with Horizontal(id="sayrow"):
                yield Static("❯", id="mark")
                yield Prompt(id="say", placeholder="a note for the model (enter; alt+enter: a new line): it reads it at its next turn")
            yield Static(id="header")
        yield VerticalScroll(id="log")

    def on_mount(self) -> None:
        self.log_view = self.query_one("#log", VerticalScroll)
        self.watch(self.log_view, "scroll_y", self.scrolled, init=False)
        self.thread.start()
        self.set_interval(TICK, self.tick)

    async def tick(self) -> None:
        """What came from the agent, then what moves."""
        self.frame += 1
        alive = self.thread.is_alive()  # looked at first: after it, no event can be missed
        while not self.events.empty():
            event = self.events.get()
            before = self.section
            getattr(self, f"show_{event.get('kind')}", self.show_note)(event)
            if self.section and self.section is not before:  # on the screen before its work comes
                await self.log_view.mount(self.section)
                self.follow(new=True)
        self.copier.serve()
        if self.ended is None and not alive:
            self.finish()
        if self.ended is None:
            self.animate_answer()
            self.animate_call()
            if self.section and self.section.collapsed:
                self.section.heading.update(self.section.heading_text(spinner("step", self.frame)))
        self.bar()

    def add(self, block) -> None:
        """A new block, under the step now."""
        self.blocks.append((int(self.section is not None), block))
        (self.section.body if self.section else self.log_view).mount(block)
        self.follow(new=True)

    def note(self, text: str, style: str = "dim") -> None:
        self.add(Para(Text("◦ ", style=style), Text(text, style=style)))

    # ------------------------------------------------------------ the events (support/progress.py), by kind

    def show_note(self, event: dict) -> None:
        """An event with no block of its own: a line."""
        self.settle()
        if event.get("kind") == "step" and "the plan is written" in event["text"]:
            plan = (self.folder.path / "notes" / "direct.md").read_text(encoding="utf-8")
            self.open_call("plan", counted(len(plan.splitlines()), "line"), whole=[md(plan)])
            self.close_call(Text("written in notes/direct.md"), [], "good")
        elif event.get("kind") in ("error", "decision", "portion", "step"):
            self.note(event["text"], "yellow" if event["kind"] == "error" else "dim")

    def show_state(self, event: dict) -> None:
        """A step starts: the one before is closed."""
        self.settle()
        self.close_step()
        state = event["state"]
        if state in ENDS:
            return
        self.section = Section(event["text"].removeprefix(f"{event['where']}: "),
                               "" if state in ("ANALYZE", "PLAN") else "write" if state == "WRITE" else "correct")
        self.section.state, self.step_turns = state, len(self.turns)
        self.blocks.append((0, self.section))

    def close_step(self) -> None:
        if self.section:
            self.section.ended = f" · {counted(len(self.turns) - self.step_turns, 'turn')}, {clock(time.monotonic() - self.section.started)}"
            self.section.show_title()
        self.section = None

    def show_llm(self, event: dict) -> None:
        status = event.get("status")
        if status == "waiting" and "turn" not in event:  # the server failed: asked again after a while
            self.note(event["text"], "yellow")
        elif status == "waiting":
            self.settle()
            self.turns.append(Turn(self.section.state if self.section else "", str(event["turn"])))
            self.kind = self.thought = self.wrote = ""
            self.came = self.came_before = 0
            self.waiting, self.since, self.verb = f"turn {event['turn']}: the server reads the prompt", time.monotonic(), random.choice(VERBS)
            self.streaming = Item(Text(""), classes="thought")
            self.add(self.streaming)
        elif status == "streaming" and self.turns:
            self.stream(event)
        elif status == "answered" and self.turns:
            self.answered(event)

    def stream(self, event: dict) -> None:
        """A piece of the answer. A turn asked again (an empty answer) streams anew: its tokens add up."""
        turn = self.turns[-1]
        turn.first = turn.first or time.monotonic()
        if event["tokens"] < self.came:
            self.came_before += self.came
        self.came = event["tokens"]
        self.kind = "writing" if event.get("phase") == "answer" else "thinking"
        self.thought += event.get("thought", "")
        self.wrote += event.get("wrote", "")
        turn.generated = self.came_before + self.came
        if self.kind == "thinking":
            turn.thinking = turn.generated

    def answered(self, event: dict) -> None:
        """The answer is complete: its block becomes the line of the thought (or goes, when it had none)."""
        turn, block, self.streaming, self.kind = self.turns[-1], self.streaming, None, ""
        turn.answered, turn.tool = time.monotonic(), event.get("tool", "")
        turn.read, turn.generated = event.get("read", 0), event.get("generated") or turn.generated
        thought = (event.get("thinking") or self.thought).strip()
        turn.thinking = min(turn.thinking, turn.generated) if thought else 0
        if thought and block:
            thinking = turn.times(turn.answered)[1]
            block.whole, block.short = after(md(thought, "italic dim")), None
            block.title = Text.assemble(("✻ ", "dim"), (f"thought for {thinking:.0f}s, {tokens(turn.thinking)} tokens", "italic dim"),
                                        (f" · {counted(len(thought.splitlines()), 'line')}", "dim"))
            block.collapsed = True
        elif block:
            self.blocks = [b for b in self.blocks if b[1] is not block]
            block.remove()
        if not turn.tool:
            self.note("a message that cannot be read: asked again", "yellow")

    def show_tool(self, event: dict) -> None:
        self.settle()
        tool, args = event["tool"], event.get("args") or {}
        text = str(args.get("code") or args.get("text") or "").rstrip()
        self.open_call(tool, call_line(tool, args), *self.program(text) if tool == "clingo" and args.get("code") else ([], [md(text)] if text else []))

    def show_result(self, event: dict) -> None:
        result = event.get("result") or event["text"]
        lines = [line for line in result.strip().splitlines() if line.strip()] or ["(nothing)"]
        first = Text(short(lines[0], 140), style="red" if klass(result) == "bad" else "")
        self.close_call(first, lines[1:], klass(result))

    def show_encoding(self, event: dict) -> None:
        """An encoding answered: its change from the one before it, or its first lines; it runs on the instances."""
        self.settle()
        k, code = event["encoding"], self.folder.encoding(event["encoding"]).rstrip()
        before = self.folder.encoding(k - 1) if k > 1 else ""
        parts = self.program(code)
        if before:
            whole = diff_lines(before, code)
            changed = [line for line in whole if not line.plain.startswith("  ")]
            if len(changed) < len(whole):  # the same program, changed
                parts = changed[:DIFF_LINES] + ([more(len(changed) - DIFF_LINES)] if len(changed) > DIFF_LINES else []), whole
        self.running_k, self.instances = k, {}
        self.open_call(f"encoding {k}", self.folder.encoding_info(k).get("strategy") or "-", *parts)

    def show_instance(self, event: dict) -> None:
        self.instances[event["instance"]] = (event["status"], time.monotonic())

    def show_run(self, event: dict) -> None:
        if event.get("status"):
            self.settle()

    def settle(self) -> None:
        """The encoding that runs has ended when its run is saved (one with no code does not even start)."""
        run = self.folder.run(self.running_k) if self.running_k else None
        if not run:
            return
        right, of = max(runner.right(run), 0), len(run["instances"])
        if of:
            self.passing = f"{right}/{of} instances right"
        how = {"correct": "good", "error": "bad"}.get(run["status"], "warned" if right else "bad")
        lines = runner.report(run).splitlines()
        self.running_k, self.instances = None, {}
        self.close_call(Text(short(lines[0].removeprefix("Outcome: "), 200), style=MARK[how]), lines[1:], how)

    @staticmethod
    def program(code: str) -> tuple[list, list]:
        """A program under its call: its first lines, and whole."""
        lines = code.splitlines()
        return ([highlight.syntax("\n".join(lines[:PREVIEW]))] + ([more(len(lines) - PREVIEW)] if len(lines) > PREVIEW else []),
                [highlight.syntax(code)])

    def open_call(self, name: str, about: str, brief: list = (), whole: list = ()) -> None:
        """The line of a call that runs, with what goes under it: brief, and whole when it is opened."""
        self.call_title = Text.assemble((name, "bold"), f"({short(about, TITLE_CHARS - len(name))})" if about else "")
        self.call_parts, self.call_start = (list(brief), list(whole)), time.monotonic()
        self.call = Item(Text(""), classes="call")
        self.add(self.call)
        self.animate_call()

    def close_call(self, first: Text, rest: list[str], how: str) -> None:
        """How the call came back: the first line, the others when it is opened."""
        if not self.call:
            return
        brief, whole = self.call_parts
        said = first + Text(f"  (+{counted(len(rest), 'line')})" if rest else "", style="dim")
        self.call.set(Text.assemble(("● ", f"bold {MARK[how]}"), self.call_title),
                      under(hang(said), *([after(*brief)] if brief else [])),
                      under(hang(first), *([after(Text("\n".join(rest)))] if rest else []), *([after(*whole)] if whole else [])))
        if self.turns and self.turns[-1].ran is None and not self.call_title.plain.startswith("plan("):
            self.turns[-1].ran, self.turns[-1].good = time.monotonic() - self.call_start, how
        self.call = None
        self.follow()

    # ------------------------------------------------------------ what moves

    def animate_answer(self) -> None:
        """The answer that comes: the wait, then the last lines the model thinks or writes."""
        block = self.streaming
        if not block:
            return
        waited = time.monotonic() - self.since
        if not self.kind:
            last = next((t.read for t in reversed(self.turns[:-1]) if t.read), 0)
            block.set(Text.assemble((f"{spinner('waiting', self.frame)} ", "cyan"), (self.waiting, "bold"),
                                    (f" ({waited:.0f}s" + (f"; the last one had {tokens(last)} tokens" if last else "") + ")", "dim")))
            return
        text = unescaped(self.wrote).strip() if self.kind == "writing" else self.thought.strip()
        lines, style = text.splitlines(), "" if self.kind == "writing" else "italic dim"
        doing = "writing" if self.kind == "writing" else ("still " if waited > 60 else "") + self.verb
        scope = f" · its last {LIVE_LINES} of {len(lines)} lines" if len(lines) > LIVE_LINES and not block.opened else ""
        block.set(Text.assemble((f"{spinner(self.kind, self.frame)} ", "cyan"), (f"{doing}… ", "italic"),
                                (f"({waited:.0f}s · ↓ {tokens(self.came_before + self.came)} tokens){scope}", "dim")),
                  after(Text("\n".join(lines[-LIVE_LINES:]), style=style)), after(Text(text, style=style)))
        self.follow()

    def animate_call(self) -> None:
        if not self.call:
            return
        now, (brief, whole) = time.monotonic(), self.call_parts
        title = Text.assemble((f"{spinner('call', self.frame)} ", "bold cyan"), self.call_title, (f"  {now - self.call_start:.0f}s", "dim"))
        state = []
        if self.instances:
            shown = {"right": ("✓", "green"), "wrong": ("✗", "red"), "running": ("◌", "yellow"), "unsat": ("✗", "red")}
            parts = [Text(f"{shown[s][0]} {name}" + (f" {now - since:.0f}s" if s == "running" else
                          f": UNSAT, looking for the constraints that make it so {now - since:.0f}s" if s == "unsat" else ""), style=shown[s][1])
                     for name, (s, since) in self.instances.items()]
            state = [hang(Text(" · ").join(parts))]
        self.call.set(title, under(*state, *([after(*brief)] if brief else [])) if state or brief else None,
                      under(*state, *([after(*whole)] if whole else [])) if state or whole else None)

    def doing(self) -> str:
        """What the agent does now, for the bar."""
        if self.ended is not None:
            return "q leaves and prints the record"
        if self.stopping:
            return ("⏹ stopping before the next turn · esc: go on · ctrl+c: now" if self.stopping == 1 else
                    "⏹ stopping now · ctrl+c again leaves at once")
        what = self.call_title.plain.split("(")[0] if self.call else self.kind or ("waiting" if self.streaming else "starting" if not self.turns else "")
        return " · ".join(x for x in (f"turn {self.turns[-1].label}" if self.turns else "", what) if x)

    def bar(self) -> None:
        """The bar: how it goes; at its right the step and what it does. A click on a part opens its panel."""
        def part(text: str, key: str) -> Text:
            return Text(text, style=Style(underline=True, meta={"@click": f"app.panel('{key}')"})) if text else Text("")
        state = "" if self.ended is None else "finished" if self.correct() else "ended"
        left = [Text(state), part(self.passing, "x"), part(clock((self.ended or time.monotonic()) - self.start), "m"),
                part(counted(sum(t.generated for t in self.turns), "token"), "t"), part(counted(sum(bool(t.tool) for t in self.turns), "call"), "l"),
                part(self.folder.path.name, "s"), Text(self.about)]
        right = [part(self.section.state if self.section else "", "p"), Text(self.doing())]
        table = Table.grid(expand=True, padding=(0, 0, 0, 3))
        table.add_column(ratio=1, no_wrap=True, overflow="ellipsis")
        table.add_column(justify="right", no_wrap=True)
        table.add_row(Text(" · ").join(p for p in left if p), Text(" · ").join(p for p in right if p) + Text("   ") + part("? help", "question_mark"))
        header = self.query_one("#header", Static)
        header.update(table)
        header.set_class(self.ended is not None and self.correct(), "ended")
        header.set_class(self.ended is not None and not self.correct(), "failed")
        header.set_class(self.ended is None and self.stopping > 0, "stopping")

    # ------------------------------------------------------------ the end

    def correct(self) -> bool:
        return self.error is None and (self.outcome or {}).get("status") == "correct"

    def finish(self) -> None:
        """The agent has ended: its last blocks closed, the summary."""
        self.settle()
        if self.streaming:  # stopped while it answered
            self.streaming.set(Text("✻ stopped", style="dim"))
        if self.call:
            self.close_call(Text("stopped"), [], "plain")
        self.streaming = None
        self.close_step()
        self.ended = time.monotonic()
        if isinstance(self.error, KeyboardInterrupt):
            self.exit()
            return
        summary = Static(self.summary(), id="summary")
        if not self.correct():
            summary.add_class("failed")
        self.log_view.mount(summary)
        self.follow(always=True)

    def summary(self):
        if self.error is not None:
            return Text(f"tiger stopped on an error: {self.error!r}", style="bold red")
        found, turns, table = self.outcome, self.turns, panels.grid("left", "left")
        colour = panels.COLOUR.get(found["status"], "red")
        table.add_row(Text("Ended", style=f"bold {colour}"), Text(found["status"], style=f"bold {colour}") +
                      Text(f": encoding {found['encoding']} of {len(self.folder.encodings())}" if found["encoding"] else ""))
        run = self.folder.run(found["encoding"]) if found["encoding"] else None
        rows = [("Instances", f"{max(runner.right(run), 0)}/{len(run['instances'])} right" if run and run["instances"] else ""),
                ("Time", clock(self.ended - self.start)), ("Turns", str(len(turns))),
                ("Tokens", f"{sum(t.generated for t in turns):,} generated, {sum(t.read for t in turns):,} read"),
                ("Tool calls", ", ".join(f"{name} {sum(t.tool == name for t in turns)}" for name in dict.fromkeys(t.tool for t in turns if t.tool))),
                ("Failed attempts", str(len(self.folder.failures())))]
        for name, value in rows:
            if value:
                table.add_row(Text(name, style="bold"), value)
        return table

    def record(self, console: Console) -> None:
        """The lines of the screen, on the terminal."""
        for indent, block in self.blocks:
            if isinstance(block, Section):
                console.print(Text(f"▾ {block.title_text}", style="bold") + Text(block.ended, style="dim"))
                continue
            block.opened = False  # each call and thought as its line
            for line in block.content().split("\n"):
                console.print(Text("  " * indent) + line, no_wrap=True, overflow="ellipsis", crop=True)
        if self.error is None:
            console.print(self.summary())

    # ------------------------------------------------------------ the log follows the new blocks, until the user scrolls up

    def follow(self, always: bool = False, new: bool = False) -> None:
        if always:
            self.following = True
        if self.following:
            self.call_after_refresh(lambda: self.following and self.log_view.scroll_end(animate=False))
        elif new:
            self.unseen += 1
            self.jump_line()

    def scrolled(self, y: float) -> None:
        at_end = y >= self.log_view.max_scroll_y - 1
        if at_end != self.following:
            self.following, self.unseen = at_end, 0
            self.jump_line()

    def jump_line(self) -> None:
        self.query_one("#jumprow").set_class(not self.following, "shown")
        what = f"↓ {self.unseen} new below" if self.unseen else "↓ more below"
        self.query_one("#jump", Static).update(Text(f"{what} · jump to the bottom (ctrl+end)", style=Style(meta={"@click": "app.bottom"})))

    def action_bottom(self) -> None:
        self.follow(always=True)
        self.jump_line()

    # ------------------------------------------------------------ the keys

    def action_panel(self, key: str) -> None:
        if isinstance(self.screen, ModalScreen):
            return
        f = self.folder
        self.push_screen({
            "x": lambda: panels.InstancesPanel(f),
            "s": lambda: panels.Panel("The steps: every encoding", key, lambda: panels.steps_table(f)),
            "p": lambda: panels.Panel("The plan", key, lambda: panels.plan_text(f)),
            "f": lambda: panels.FilesPanel(f),
            "m": lambda: panels.Panel("The time", key, lambda: panels.time_table(self.turns, self.start, self.ended)),
            "l": lambda: panels.Panel("The calls", key, lambda: panels.calls_table(self.turns)),
            "t": lambda: panels.Panel("The tokens", key, lambda: panels.tokens_table(self.turns)),
            "question_mark": lambda: panels.Panel("Keys and clicks", key, panels.help_text)}[key]())

    def action_fold(self, folded: bool) -> None:
        for item in self.query(Item):
            item.collapsed = folded

    def action_write(self) -> None:
        if not isinstance(self.screen, ModalScreen):
            self.query_one("#say", Prompt).focus()

    def on_prompt_submitted(self, event: Prompt.Submitted) -> None:
        text = event.value.strip()
        self.set_focus(None)
        if text and self.ended is None:
            self.notes.put(text)
            self.add(Para(Text("> ", style="bold cyan"), Text(text) + Text("  (the model reads it at its next turn)", style="dim")))
            self.follow(always=True)

    def action_stop(self) -> None:
        """ctrl+c: copies the text selected; else stops before the next turn, then now, then leaves."""
        if selected := self.screen.get_selected_text():
            reached = self.copier.copy(self, selected)
            self.screen.clear_selection()
            self.notify(f"copied to {' and '.join(reached)}" if reached else "sent to the terminal's clipboard", timeout=3)
            return
        self.stopping += 1
        if self.ended is not None or self.stopping > 2:
            self.error = self.error or (KeyboardInterrupt() if self.ended is None else None)
            self.exit()
        elif self.stopping == 2 and self.thread.is_alive():  # raised in the agent's thread, at its next line of Python
            ctypes.pythonapi.PyThreadState_SetAsyncExc(ctypes.c_ulong(self.thread.ident), ctypes.py_object(KeyboardInterrupt))

    def action_go_on(self) -> None:
        if self.stopping == 1 and self.ended is None:
            self.stopping = 0
            self.notify("not stopping: the work goes on", timeout=2)

    def action_leave(self) -> None:
        if self.ended is not None:
            self.exit()


@contextmanager
def stderr_in(file: Path):
    """What is written on stderr goes to file (clingo's parser writes its errors there itself, also the helper
    processes): it would break the screen, which Textual draws on sys.__stderr__, the terminal."""
    terminal, before = os.dup(2), sys.__stderr__
    with file.open("a", encoding="utf-8") as log:
        os.dup2(log.fileno(), 2)
    with os.fdopen(terminal, "w", encoding="utf-8", closefd=False) as screen:
        sys.__stderr__ = screen
        try:
            yield
        finally:
            sys.__stderr__ = before
            os.dup2(terminal, 2)
    os.close(terminal)


def show(work, folder: Folder, console: Console, about: str = "") -> dict:
    """work(heard) on the screen, then its record on the console: what it gave, or its exception again."""
    run_limited("a.")  # multiprocessing starts its helper process now, with the real stderr: Textual replaces it
    app, every = Screen(work, folder, about), llm_layer.STREAM_EVERY
    handler, llm_layer.STREAM_EVERY = progress.to_queue(app.events), STREAM_EVERY
    interrupt = signal.signal(signal.SIGINT, signal.SIG_IGN)  # ctrl+c is a key of the screen, also while it closes
    try:
        with stderr_in(folder.path / "terminal.log"):
            app.run()
    finally:
        signal.signal(signal.SIGINT, interrupt)
        progress.stop(handler)
        llm_layer.STREAM_EVERY = every
    app.record(console)
    if app.error is not None:
        raise app.error
    return app.outcome
