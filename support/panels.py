"""The panels of the screen (screen.py), each opened by a key over the work and closed by the same key or esc: the
instances, the steps, the plan, the files, the time, the calls, the tokens, the keys. After the tiger of Mario Alviano
(branch tiger-pydantic-ai, tiger/tui.py)."""

import re
import time
from pathlib import Path
from typing import Callable

from rich.console import Group
from rich.table import Table
from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Static, Tree

from core.folder import Folder
from support import runner
from support.blocks import clock, counted, md, numbered, short, tokens

COLOUR = {"correct": "green", "wrong": "yellow", "error": "red"}  # of how an encoding ran
DETAILS = 3  # errors shown of an instance
TURNS = 12  # the last turns listed in the tokens
HELP = (  # (keys or click, what it does), in groups separated by None
    ("click", "open or fold a call, a thought or a step"),
    ("e  /  c", "open all  /  fold all"),
    ("ctrl+end", "the bottom (scrolled up, the screen stays where it is)"),
    None,
    ("x", "the instances: how an encoding did on each, and its code (or click them in the bar)"),
    ("s", "the steps: every encoding, its step, its strategy, how it ran (or click the folder's name)"),
    ("p", "the plan (or click the step)"),
    ("f", "the files of the problem folder"),
    ("m", "the time: where it went (or click the clock)"),
    ("l", "the calls of each tool (or click them)"),
    ("t", "the tokens: where they went (or click them)"),
    None,
    ("the box below", "write to the model: enter sends; alt+enter, a new line"),
    ("esc  /  enter", "out of the box (then the keys here work)  /  back into it (or click it)"),
    None,
    ("drag, ctrl+c", "select text, copy it"),
    ("2 / 3 clicks", "select a word / a line"),
    ("ctrl+c", "stop (nothing selected): before the next turn; again: now"),
    ("esc", "go on (after a first ctrl+c)"),
    ("q", "leave (when it ended)"),
    ("?", "this help (or click ? help)"),
)


class Turn:
    """One turn of the LLM: what it read and generated, the tool it called, its times."""

    def __init__(self, step: str, label: str):
        self.step, self.label = step, label
        self.read = self.thinking = self.generated = 0  # tokens (thinking: a part of the generated)
        self.tool, self.good, self.ran = "", "", None  # the tool called, how it came back (klass), its seconds
        self.started, self.first, self.answered = time.monotonic(), None, None  # asked; its first token; complete

    def times(self, now: float) -> tuple[float, float, float]:
        """The seconds reading the prompt (up to the first token), thinking, writing: the last two shared by tokens."""
        end = self.answered or now
        reading = (self.first or end) - self.started
        thinking = (end - self.started - reading) * self.thinking / max(self.generated, 1)
        return reading, thinking, end - self.started - reading - thinking


def grid(*justify: str) -> Table:
    table = Table.grid(padding=(0, 2))
    for j in justify:
        table.add_column(justify=j)
    return table


def share(part: float, total: float, width: int = 24) -> tuple[str, Text]:
    """A part of a total: its percentage and a bar."""
    filled = min(round(width * part / total), width) if total else 0
    return f"{100 * part / total:.0f}%" if total else "", Text("█" * filled, style="cyan") + Text("·" * (width - filled), style="dim")


class Panel(ModalScreen):
    """A panel with one text, drawn again every second. key: the key that opens and closes it."""

    BINDINGS = [Binding("escape", "app.pop_screen", "close"), Binding("q", "app.pop_screen", "close")]
    DEFAULT_CSS = """
    Panel { align: center middle; }
    Panel > .frame { width: 120; max-width: 95%; height: auto; max-height: 92%; padding: 1 2; background: $panel;
                     border: round $primary; border-title-color: $text-muted; border-subtitle-color: $text-muted; }
    Panel > .whole { height: 92%; padding: 0 1; }
    """

    def __init__(self, title: str, key: str, draw: Callable | None = None):
        super().__init__()
        self.heading, self.key, self.draw = title, key, draw

    def compose(self) -> ComposeResult:
        with VerticalScroll(classes="frame") as frame:
            self.name_it(frame)
            yield Static(self.draw(), id="panel")

    def name_it(self, frame, keys: str = "") -> None:
        frame.border_title, frame.border_subtitle = self.heading, f"{keys}{'?' if self.key == 'question_mark' else self.key} / esc close"

    def on_mount(self) -> None:
        self.set_interval(1.0, self.redraw)

    def redraw(self) -> None:
        self.query_one("#panel", Static).update(self.draw())

    def on_key(self, event) -> None:
        if event.key == self.key:
            event.stop()
            self.app.pop_screen()

    def on_click(self, event) -> None:
        if event.widget is self:  # outside the frame
            self.app.pop_screen()


class InstancesPanel(Panel):
    """How an encoding did on the instances, those wrong first, and its code: the last one that ran, or another."""

    BINDINGS = [Binding("n", "other(1)", "the next encoding"), Binding("p", "other(-1)", "the previous one"),
                Binding("b", "best", "the best one")]
    DEFAULT_CSS = """
    InstancesPanel #instances { height: auto; max-height: 40vh; padding: 1 1 0 1; }
    InstancesPanel #which { height: 1; padding: 0 1; }
    InstancesPanel #code { height: 1fr; background: $surface; padding: 0 1; margin: 0 0 1 0; }
    """

    def __init__(self, folder: Folder):
        super().__init__("The instances", "x")
        self.folder, self.chosen, self.shown = folder, None, None  # chosen: None, the last that ran; shown: whose code

    def compose(self) -> ComposeResult:
        with Vertical(classes="frame whole") as frame:
            self.name_it(frame, "p / n another encoding · b the best · ")
            with VerticalScroll(id="instances"):
                yield Static(id="panel")
            yield Static(id="which")
            with VerticalScroll(id="code"):
                yield Static(id="program")

    def on_mount(self) -> None:  # besides Panel's, which Textual calls too
        self.redraw()

    def ran(self) -> list[int]:
        return [k for k in self.folder.encodings() if self.folder.run(k)]

    def encoding(self) -> int | None:
        found = self.ran()
        return self.chosen if self.chosen in found else found[-1] if found else None

    def action_other(self, by: int) -> None:
        if found := self.ran():
            self.chosen = found[(found.index(self.encoding()) + by) % len(found)]
            self.redraw()

    def action_best(self) -> None:
        self.chosen = self.folder.kept()
        self.redraw()

    def redraw(self) -> None:
        k = self.encoding()
        if k is None:
            self.query_one("#panel", Static).update(Text("No encoding has run yet", style="dim"))
            return
        run = self.folder.run(k)
        self.query_one("#panel", Static).update(self.table(run))
        code = self.folder.encoding(k).rstrip()
        self.query_one("#which", Static).update(Text.assemble(
            (f"Encoding {k}", "bold"), (f" · {counted(len(code.splitlines()), 'line')}", "dim"),
            (" · the best so far" if k == self.folder.kept() else "", "green")))
        if self.shown != k:  # drawn once: its scroll is kept
            self.shown = k
            self.query_one("#program", Static).update(numbered(code))

    @staticmethod
    def table(run: dict):
        if run["status"] == "error":
            return Text(f"It does not run: {run['error']}", style="red")
        table = Table(box=None, padding=(0, 1), show_header=False)
        for column in ({"no_wrap": True}, {"no_wrap": True}, {"no_wrap": True, "style": "dim"}, {"ratio": 1}):
            table.add_column(**column)
        for name, i in sorted(run["instances"].items(), key=lambda kv: (not kv[1]["errors"], kv[0])):
            mark, style = ("✗", "red") if i["errors"] else ("✓", "green")
            why = Text("\n".join(short(e, 200) for e in i["errors"][:DETAILS]))
            table.add_row(Text(f"{mark} {name}", style=style), Text(i["status"], style=style),
                          f"grounding {i.get('ground_s') or 0:.1f}s, solving {i.get('solve_s') or 0:.1f}s, {i.get('rules', 0):,} ground rules", why)
        found = [Text(f"{runner.right(run)}/{len(run['instances'])} right", style=f"bold {COLOUR[run['status']]}"), table]
        return Group(*found, *([Text(""), Text(runner.unsat_text(run["unsat"]), style="dim")] if run.get("unsat") else []))


class FilesPanel(Panel):
    """The files of the problem folder; the one under the cursor beside them."""

    BINDINGS = [Binding("r", "reload", "read the folder again")]
    DEFAULT_CSS = """
    FilesPanel > .frame { width: 95%; }
    FilesPanel #files { width: 45; min-width: 30; height: 1fr; background: $panel; }
    FilesPanel #right { width: 1fr; height: 1fr; }
    FilesPanel #where { height: 1; padding: 0 1; }
    FilesPanel #view { height: 1fr; background: $surface; padding: 0 1; }
    """
    LARGEST = 200_000  # characters of a file shown

    def __init__(self, folder: Folder):
        super().__init__("The files of the problem folder", "f")
        self.folder, self.shown = folder, None

    def compose(self) -> ComposeResult:
        with Horizontal(classes="frame whole") as frame:
            self.name_it(frame, "↑↓ a file · enter open/fold · r read again · ")
            yield Tree(self.folder.path.name, id="files")
            with Vertical(id="right"):
                yield Static(id="where")
                with VerticalScroll(id="view"):
                    yield Static(id="file")

    def on_mount(self) -> None:
        self.action_reload()
        self.query_one("#files", Tree).focus()

    def redraw(self) -> None:
        """Nothing by itself: the folder is read again with r."""

    def action_reload(self) -> None:
        tree = self.query_one("#files", Tree)
        tree.clear()
        self.fill(tree.root, self.folder.path)
        tree.root.expand()

    def fill(self, branch, path: Path) -> None:
        def natural(p: Path) -> list:  # encoding_2 before encoding_10
            return [(0, int(t), "") if t.isdigit() else (1, 0, t) for t in re.split(r"(\d+)", p.name)]
        for entry in sorted(path.iterdir(), key=lambda p: (p.is_dir(), natural(p))):
            if entry.name.startswith("."):
                continue
            if entry.is_dir():
                self.fill(branch.add(Text(entry.name + "/", style="cyan")), entry)
            else:
                branch.add_leaf(entry.name, data=entry)

    def on_tree_node_highlighted(self, event: Tree.NodeHighlighted) -> None:
        path = event.node.data
        if path is None or path == self.shown or not path.is_file():
            return
        self.shown, text = path, path.read_text(encoding="utf-8", errors="replace")
        about = f" · {counted(len(text.splitlines()), 'line')}" + (" · its start" if len(text) > self.LARGEST else "")
        text = text[:self.LARGEST]
        self.query_one("#where", Static).update(Text.assemble((str(path.relative_to(self.folder.path)), "bold"), (about, "dim")))
        self.query_one("#file", Static).update(md(text) if path.suffix == ".md" else numbered(text) if path.suffix == ".lp" else Text(text))
        self.query_one("#view", VerticalScroll).scroll_home(animate=False)


def help_text() -> Table:
    table = Table(box=None, padding=(0, 2), show_header=False)
    table.add_column(style="bold cyan", no_wrap=True)
    table.add_column()
    for row in HELP:
        table.add_row(*(("", "") if row is None else (row[0], row[1][:1].upper() + row[1][1:])))
    return table


def plan_text(folder: Folder):
    """The plan as the agent wrote it."""
    file = folder.path / "notes" / "direct.md"
    return md(file.read_text(encoding="utf-8")) if file.is_file() else Text("No plan yet", style="dim")


def steps_table(folder: Folder):
    """Every encoding: the step that wrote it, how it ran, its strategy; then the portions taken out."""
    table = Table(box=None, padding=(0, 1), header_style="bold dim")
    for column in ("encoding", "step", "how it ran", "strategy"):
        table.add_column(column, no_wrap=column != "strategy", ratio=1 if column == "strategy" else None)
    for k in folder.encodings():
        info, run = folder.encoding_info(k), folder.run(k)
        how = Text("running", style="cyan") if not run else Text(
            run["status"] + (f", {runner.right(run)}/{len(run['instances'])} right" if run["status"] != "error" else ""), style=COLOUR[run["status"]])
        table.add_row(Text(f"{k}" + (" ★" if k == folder.kept() else ""), style="bold"), info.get("state", "-"), how,
                      Text((info.get("strategy") or "-") + (f" (portion {info['portion']})" if info.get("portion") else "")))
    parts = [table, Text(""), Text("★ the best so far, which the round ends with", style="dim")]
    for p in folder.portions():
        lines = ", ".join(f"{a}-{b}" if b > a else str(a) for a, b in p["spans"])
        parts.append(Text(f"Portion {p['id']}: lines {lines} of encoding {p['encoding']}"))
    return Group(*parts) if folder.encodings() else Text("No encoding yet", style="dim")


def calls_table(turns: list[Turn]):
    """The tools called: how many times, how each came back, how long they ran."""
    table = Table(box=None, padding=(0, 1), header_style="bold dim")
    for column in ("tool", "calls", "how they came back", "time", "each", "longest", "tokens written"):
        table.add_column(column, justify="left" if column in ("tool", "how they came back") else "right", no_wrap=True)
    tools: dict[str, list[Turn]] = {}
    for t in turns:
        if t.tool:
            tools.setdefault(t.tool, []).append(t)
    marks = (("good", "✓", "green"), ("bad", "✗", "red"), ("warned", "⚑", "yellow"), ("plain", "·", "dim"))
    for name, ts in sorted(tools.items(), key=lambda kv: -len(kv[1])):
        back = Text(" ").join(Text(f"{n} {mark}", style=style) for klass, mark, style in marks if (n := sum(t.good == klass for t in ts)))
        ran = [t.ran for t in ts if t.ran is not None]
        table.add_row(Text(name, style="bold"), str(len(ts)), back, clock(sum(ran)), f"{sum(ran) / max(len(ran), 1):.1f}s",
                      f"{max(ran, default=0):.1f}s", f"{sum(t.generated - t.thinking for t in ts):,}")
    return Group(Text(f"Tool calls: {sum(len(ts) for ts in tools.values())}", style="bold"), Text(""), table, Text(""),
                 Text("✓ a good result, ✗ a bad one (an error; no instance right), ⚑ some instances right, · the rest. answer: the "
                      "plan, or an encoding with its run on the instances", style="dim"))


def time_table(turns: list[Turn], start: float, ended: float | None):
    """Where the time went: the model (reading, thinking, writing), each tool, the rest; then by step."""
    now = ended or time.monotonic()
    elapsed, table = now - start, grid("left", "right", "right", "left", "left")

    def row(name: str, seconds: float, note: str = "") -> None:
        table.add_row(name, clock(seconds), *share(seconds, elapsed), Text(note, style="dim"))

    split = [sum(x) for x in zip(*(t.times(now) for t in turns))] or [0.0, 0.0, 0.0]
    table.add_row(Text("The model", style="bold"), clock(sum(split)), "", "", "")
    for name, seconds in zip(("  reading the prompt", "  thinking", "  writing"), split):
        row(name, seconds)
    tools: dict[str, list[float]] = {}
    for t in turns:
        if t.ran is not None:
            tools.setdefault(t.tool, []).append(t.ran)
    ran = sum(map(sum, tools.values()))
    table.add_row(Text("Tools", style="bold"), clock(ran), "", "", "")
    for name, runs in sorted(tools.items(), key=lambda kv: -sum(kv[1])):
        row(f"  {name}", sum(runs), f"{len(runs)}×, {sum(runs) / len(runs):.1f}s each" + (": the encodings run on the instances" if name == "answer" else ""))
    row("The rest", max(elapsed - sum(split) - ran, 0.0), "starting, searching the templates, what runs now")
    steps, by = grid("left", "right", "left"), {}
    for t in turns:
        by.setdefault(t.step, []).append(t)
    for name, ts in by.items():
        steps.add_row(name, clock(sum(sum(t.times(now)) + (t.ran or 0) for t in ts)), Text(counted(len(ts), "turn"), style="dim"))
    return Group(Text(f"Time: {clock(elapsed)}{'' if ended else ' so far'}", style="bold"), Text(""), table, Text(""),
                 Text("By step", style="bold"), steps, Text(""),
                 Text("The model's time after the first token is shared by its tokens", style="dim"))


def tokens_table(turns: list[Turn]):
    """Where the tokens went: generated (thinking, each tool's calls), by step, read; then the last turns."""
    total, thinking = sum(t.generated for t in turns), sum(t.thinking for t in turns)
    made = grid("left", "right", "right", "left")
    tools: dict[str, int] = {}
    steps: dict[str, list[Turn]] = {}
    for t in turns:
        tools[t.tool or "(unreadable)"] = tools.get(t.tool or "(unreadable)", 0) + t.generated - t.thinking
        steps.setdefault(t.step, []).append(t)
    made.add_row(Text("thinking", style="bold"), f"{thinking:,}", *share(thinking, total))
    for name, n in sorted(tools.items(), key=lambda kv: -kv[1]):
        made.add_row(name, f"{n:,}", *share(n, total))
    by = grid("left", "right", "left")
    for name, ts in steps.items():
        by.add_row(name, f"{sum(t.generated for t in ts):,}", Text(counted(len(ts), "turn"), style="dim"))
    last = Table(box=None, padding=(0, 1), header_style="bold dim")
    for column in ("step", "turn", "read", "thinking", "written", "tool", "first token", "all"):
        last.add_column(column, justify="left" if column in ("step", "tool") else "right", no_wrap=True)
    for t in turns[-TURNS:]:
        last.add_row(t.step, t.label, tokens(t.read), f"{t.thinking:,}", f"{t.generated - t.thinking:,}", t.tool or "-",
                     f"{t.first - t.started:.0f}s" if t.first else "-", f"{t.answered - t.started:.0f}s" if t.answered else "-")
    return Group(Text(f"Tokens generated: {total:,} in {counted(len(turns), 'turn')}; read: {sum(t.read for t in turns):,}", style="bold"),
                 Text(""), made, Text(""), Text("By step", style="bold"), by, Text(""),
                 Text(f"The last {TURNS} turns" if len(turns) > TURNS else "The turns", style="bold"), last)
