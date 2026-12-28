"""tiger: work on an ASP problem one step at a time, decomposing it into subproblems (in sub/<name>) until each one
is easy to encode. See tiger/node.py for the layout of a problem folder.

    tiger --help        (installed by poetry install; or: python -m tiger --help)
"""

import os
import subprocess
import re
import shutil
import sys
import threading
import time
from pathlib import Path
from typing import Annotated, Optional

import clingo
import typer
import yaml
from rich.console import Console, Group
from rich.markdown import Markdown
from rich.panel import Panel
from rich.table import Table
from rich.tree import Tree

from tiger import asp, attempts, checks, highlight, lint as linting, mutants, state as node_state, templates, tree
from tiger.node import CONVERSATIONS, SUB, Example, Node, init as init_node

app = typer.Typer(no_args_is_help=True, add_completion=False, help=__doc__.split("\n\n")[0])
console = Console()

PathArg = Annotated[Path, typer.Argument(help="the folder of a problem or subproblem")]
STYLE = {"solved": "green", "failing": "red", "open": "yellow", "decomposed": "cyan", "untested": "magenta"}


def node_at(path: Path) -> Node:
    try:
        return Node(path)
    except FileNotFoundError as e:
        console.print(f"[red]{e}[/red]")
        raise typer.Exit(1)


def signatures(text: str) -> list[str]:
    return [s.strip() for s in text.split(",") if s.strip()]


def which(n: Node) -> str:
    """Which attempt the solution is, out of how many."""
    found = attempts.all_of(n)
    if not found:
        return ""
    now = attempts.current(n)
    return f"attempt {now.number if now else '?'} of {len(found)}"


def summary(outcomes: list[checks.Outcome]) -> str:
    passed = sum(o.ok for o in outcomes)
    return f"{passed}/{len(outcomes)}" if outcomes else "no examples"


InputOpt = Annotated[str, typer.Option("--input", help="input predicates, e.g. node/1,edge/2")]
OutputOpt = Annotated[str, typer.Option("--output", help="output predicates, e.g. color/2")]
TitleOpt = Annotated[Optional[str], typer.Option(help="default: the folder name")]


def create(path: Path, inputs: str, outputs: str, title: str | None, text: str = "",
           examples: list[tuple[Path, Path | None]] = ()) -> None:
    if (path / "problem.md").exists():
        console.print(f"[red]{path} already has a problem.md[/red]")
        raise typer.Exit(1)
    node = init_node(path, title or path.name, signatures(inputs), signatures(outputs), text)
    for instance, expect in examples:
        shutil.copyfile(instance, node.path / "examples" / instance.name)
        if expect is not None:
            shutil.copyfile(expect, node.path / "examples" / expect.name)
    where = f"subproblem {node.template_name}" if node.parent else "problem"
    if examples:
        console.print(f"[green]created[/green] {where} in {node.path} with {len(examples)} example"
                      f"{'' if len(examples) == 1 else 's'}")
    else:
        console.print(f"[green]created[/green] {where} in {node.path}: edit problem.md, add examples/NAME.in.lp and NAME.expect.yaml")


def text_file(file: Path) -> tuple[dict, str | None, str]:
    """A problem's text from a file: its front matter (as problem.md's: input, output), its title (a first line
    "# Title") and the rest."""
    text = file.read_text()
    front: dict = {}
    if text.startswith("---"):
        try:
            _, head, text = text.split("---", 2)
            front = yaml.safe_load(head) or {}
        except (ValueError, yaml.YAMLError) as error:
            raise ValueError(f"{file}: its front matter is not YAML ({error})")
        if not isinstance(front, dict):
            raise ValueError(f"{file}: its front matter is not a mapping")
    lines = text.strip().splitlines()
    title = None
    if lines and re.match(r"#\s", lines[0]):
        title, lines = lines[0].lstrip("#").strip(), lines[1:]
    return front, title, "\n".join(lines).strip()


def example_files(folder: Path) -> tuple[list[tuple[Path, Path | None]], list[str]]:
    """The examples of a folder (NAME.in.lp, with NAME.expect.yaml when it has one), each checked: its facts parse,
    its expectations are well formed. ValueError for the first that is not; the files that are not examples too."""
    if not folder.is_dir():
        raise ValueError(f"{folder} is not a folder")
    found, other = [], []
    for file in sorted(folder.iterdir()):
        if file.name.endswith(".in.lp"):
            expect = folder / (file.name.removesuffix(".in.lp") + ".expect.yaml")
            try:
                clingo.Control(["--warn=none"]).add("base", [], file.read_text())
            except RuntimeError as error:
                raise ValueError(f"{file}: not ASP ({str(error).strip() or 'a syntax error'})")
            try:
                checks.spec_of(Example(file.name.removesuffix(".in.lp"), file, expect if expect.exists() else None))
            except (ValueError, yaml.YAMLError) as error:
                raise ValueError(f"{expect}: {error}")
            found.append((file, expect if expect.exists() else None))
        elif file.name.endswith(".expect.yaml"):
            if not (folder / (file.name.removesuffix(".expect.yaml") + ".in.lp")).exists():
                raise ValueError(f"{file}: no {file.name.removesuffix('.expect.yaml')}.in.lp beside it")
        else:
            other.append(file.name)
    if not found:
        raise ValueError(f"{folder}: no NAME.in.lp")
    return found, other


def instance_predicates(examples: list[tuple[Path, Path | None]]) -> list[str]:
    """The predicates the examples' facts use (name/arity), in their order of first use: the input of the problem."""
    seen: dict[str, None] = {}
    for instance, _ in examples:
        control = clingo.Control(["--warn=none"])
        control.add("base", [], instance.read_text())
        control.ground([("base", [])])
        for atom in control.symbolic_atoms:
            seen.setdefault(f"{atom.symbol.name}/{len(atom.symbol.arguments)}", None)
    return list(seen)


@app.command(rich_help_panel="Create")
def init(path: PathArg, inputs: InputOpt = "", outputs: OutputOpt = "", title: TitleOpt = None,
         text: Annotated[Optional[Path], typer.Option(
             "--text", help="a file with the problem's text: problem.md's body (a first line '# Title' is its title; "
                            "front matter with input/output, as problem.md's, is its interface)")] = None,
         examples: Annotated[Optional[Path], typer.Option(
             "--examples", help="a folder of examples to copy (NAME.in.lp, NAME.expect.yaml), each checked first; "
                                "without --input, the predicates of their facts are the input")] = None):
    """Create a problem folder: problem.md and examples/ (from --text and --examples, when given)."""
    body, found, inferred = "", [], False
    try:
        if text is not None:
            front, text_title, body = text_file(text)
            title = title or text_title
            inputs = inputs or ",".join(front.get("input") or [])
            outputs = outputs or ",".join(front.get("output") or [])
        if examples is not None:
            found, other = example_files(examples)
            if other:
                console.print(f"[yellow]not examples, left out:[/yellow] {', '.join(other)}")
            if not inputs:
                inputs, inferred = ",".join(instance_predicates(found)), True
    except (OSError, ValueError) as error:
        console.print(f"[red]{error}[/red]")
        raise typer.Exit(1)
    create(path, inputs, outputs, title, body, found)
    if inferred:
        console.print(f"input (from the examples' facts): {inputs or 'none'}")
    if not signatures(outputs):
        console.print("[yellow]no output predicates: give them in problem.md's front matter (output: [...])[/yellow]")


@app.command(rich_help_panel="Create")
def migrate(path: Annotated[Path, typer.Argument(help="a problem folder, or a folder of them (searched below)")],
            dry_run: Annotated[bool, typer.Option("--dry-run", help="say what would move, move nothing")] = False):
    """Move what tiger wrote in each node under PATH into _tiger/: question.md, answer.md (was answers.md), spec.md
    there, everything else (attempts, log, state, conversations, oracle, brief, report, memory) in _tiger/.trace/."""
    from tiger.node import migrate as moving
    if not path.is_dir():
        console.print(f"[red]{path} is not a folder[/red]")
        raise typer.Exit(1)
    moved, left = moving(path, dry_run)
    for line in moved:
        console.print(("would move " if dry_run else "moved ") + line, soft_wrap=True, highlight=False)
    for line in left:
        console.print(f"[yellow]left[/yellow] {line}: its place in _tiger/ is taken", soft_wrap=True, highlight=False)
    console.print(f"{len(moved)} {'to move' if dry_run else 'moved'}" + (f", {len(left)} left" if left else "")
                  + ("" if moved or left else ": nothing in the old layout"))


@app.command(rich_help_panel="Create")
def sub(path: PathArg, name: Annotated[str, typer.Argument(help="the name of the subproblem")],
        inputs: InputOpt = "", outputs: OutputOpt = "", title: TitleOpt = None):
    """Create a subproblem of PATH, in PATH/sub/NAME (applied by PATH as the template @tiger/.../NAME)."""
    node_at(path)
    create(path / SUB / name, inputs, outputs, title)


@app.command(rich_help_panel="Look")
def status(path: PathArg = Path("."),
           run: Annotated[bool, typer.Option(help="run the examples (off: only what is on disk)")] = True):
    """The tree of the problem: status of every node and examples passed."""
    node = node_at(path)

    def label(n: Node) -> str:
        outcomes = (CHECKED.pop(n.path, None) or checks.check_all(n)) if run and n.solution is not None else None
        if outcomes is not None:
            attempts.sync(n, outcomes)
        state = checks.status(n, outcomes) if run or n.solution is None else "?"
        passed = f" {summary(outcomes)}" if outcomes is not None else f" ({len(n.examples)} examples)"
        io = f"[dim]{', '.join(n.inputs) or '-'} → {', '.join(n.outputs) or '-'}[/dim]"
        tried = f" [dim]{which(n)}[/dim]" if which(n) else ""
        if run and n.holdout and n.solution is not None:
            held = checks.check_all(n, holdout=True)
            colour = "green" if all(o.ok for o in held) else "red"
            tried += f" [{colour}]holdout {summary(held)}[/]"
        asks = " [yellow]waits for a human (_tiger/question.md)[/yellow]" if (n.path / tree.QUESTION).exists() else ""
        if run and n.solution is not None and state == "failing" and tree.accepted(n):
            asks += " [cyan]accepted: fails only examples the model kept against it[/cyan]"
        if node_state.unused(n):
            asks += " [dim]set aside (not applied)[/dim]"
        if shared := node_state.load(n).shared.get("name"):
            asks += f" [dim]shared as {shared}[/dim]"
        return f"[bold]{n.path.name}[/bold] [{STYLE.get(state, 'white')}]{state}[/]{passed}{tried}{asks}  {io}"

    def grow(branch: Tree, n: Node) -> None:
        for child in n.children:
            grow(branch.add(label(child)), child)

    shown = Tree(label(node))
    grow(shown, node)
    console.print(shown)


@app.command(rich_help_panel="Look")
def show(path: PathArg = Path("."),
         expanded: Annotated[bool, typer.Option("--expand", help="the solution with its templates expanded")] = False,
         last: Annotated[int, typer.Option(help="the entries of attempts.md shown (0: all)")] = 3):
    """The problem, its examples, its solution, the agent's to-do list and the latest attempts."""
    node = node_at(path)
    attempts.sync(node)
    parts = [Panel(Markdown(node.description), title=f"{node.template_name}  "
                   f"input: {', '.join(node.inputs) or '-'}  output: {', '.join(node.outputs) or '-'}")]
    table = Table("example", "input (.in.lp)", "expected (.expect.yaml)", title="examples")
    for e in node.examples:
        table.add_row(e.name, e.input.read_text().strip(), e.expect.read_text().strip() if e.expect else "[red]none[/red]")
    parts.append(table)
    if node.solution is not None:
        code = templates.expand(node) if expanded else node.solution
        title = "solution.lp" + (" (expanded)" if expanded else "") + (f", {which(node)}" if which(node) else "")
        parts.append(Panel(highlight.syntax(code, line_numbers=True, word_wrap=True), title=title))
    if node.children:
        parts.append("subproblems: " + ", ".join(c.path.name for c in node.children))
    from tiger.workspace import todo_items, todo_text
    if items := todo_items(node):
        parts.append(Panel(todo_text(items), title="to-do ([ ] pending, [>] in progress, [x] done)"))
    if node.attempts:
        entries = ["## " + e for e in node.attempts.split("\n## ") if e.strip()]
        entries[0] = entries[0].removeprefix("## ")
        shown = entries[-last:] if last else entries
        title = "attempts.md" + (f", the last {len(shown)} of {len(entries)}" if len(shown) < len(entries) else "")
        parts.append(Panel(Markdown("\n\n".join(shown)), title=title))
    console.print(Group(*parts))


@app.command(rich_help_panel="Check")
def check(path: PathArg = Path("."),
          recursive: Annotated[bool, typer.Option("--recursive", "-r", help="also every subproblem")] = False,
          timeout: Annotated[Optional[float], typer.Option(help="seconds per clingo call (default: the example's, else 20)")] = None,
          mutations: Annotated[bool, typer.Option(help="when all pass: the constraints no example tests (each removed in turn)")] = True,
          only_lint: Annotated[bool, typer.Option("--lint", help="only the mistakes no test points at (interface, "
                                                                  "examples, solution, subproblems): nothing run")] = False):
    """Run the examples on the solution (quick, in a table), after the mistakes no test points at (--lint: only
    those). `test` runs the same checks with pytest."""
    node = node_at(path)
    if only_lint:
        errors = False
        nodes = [*node.descendants(), node] if recursive else [node]
        for n in nodes:
            errors |= print_issues(n)
        if not errors:
            console.print(f"[green]no errors[/green] in {len(nodes)} node{'s' if len(nodes) > 1 else ''}")
        raise typer.Exit(1 if errors else 0)
    failed = False
    for n in ([*node.descendants(), node] if recursive else [node]):
        failed |= print_issues(n)
        with Running(f"{n.template_name}: examples", len(n.examples)) as shown:
            outcomes = checks.check_all(n, timeout, progress=shown.event)
        attempts.sync(n, outcomes)
        tried = f", {which(n)}" if which(n) else ""
        failed |= print_outcomes(outcomes, f"{n.template_name}: {summary(outcomes)}{tried}")
        if n.holdout:
            with Running(f"{n.template_name}: holdout", len(n.holdout)) as shown:
                held = checks.check_all(n, timeout, holdout=True, progress=shown.event)
            failed |= print_outcomes(held, f"{n.template_name}: holdout {summary(held)} (never shown to the agent)")
        if n.children and any(o.status == checks.FAIL for o in outcomes):
            from tiger import context
            for f in context.findings(n):
                colour = {"child": "yellow", "parent": "red"}.get(f.verdict, "dim")
                console.print(f"[{colour}]blame ({f.verdict})[/] {n.template_name}: {f.line()}", soft_wrap=True)
        if mutations and outcomes and all(o.ok or o.status == "skip" for o in outcomes):
            with console.status(f"[cyan]{n.template_name}: the constraints no example tests (each removed in turn)"):
                untested, cuts = mutants.untested_cached(n), mutants.pruning_cached(n)
            for c, how in cuts.items():
                console.print(f"[dim]info[/] {n.template_name}: the constraint `{c}` is implied on the examples "
                              f"but cuts the search ({how})", soft_wrap=True)
            for c in untested:
                console.print(f"[yellow]warning[/] {n.template_name}: the examples pass also without the "
                              f"constraint `{c}` (the other rules imply it, or no example tests it)", soft_wrap=True)
    raise typer.Exit(1 if failed else 0)


class Running:
    """What a check runs, while it runs (on a terminal, gone when it ends): a bar of the examples done, the ones
    running with their time, the grounding profiled after a timeout. clingo may take its whole timeout on one."""

    def __init__(self, title: str, total: int):
        from rich.progress import BarColumn, MofNCompleteColumn, Progress, SpinnerColumn, TextColumn, TimeElapsedColumn
        self.title, self.total, self.running, self.lock = title, total, {}, threading.Lock()
        self.bar = Progress(SpinnerColumn(), TextColumn("[cyan]{task.description}"), BarColumn(), MofNCompleteColumn(),
                            TimeElapsedColumn(), TextColumn("{task.fields[now]}"), console=console, transient=True,
                            disable=not console.is_terminal or total == 0, refresh_per_second=4)
        self.task, self.ended = None, threading.Event()

    def __enter__(self) -> "Running":
        self.bar.__enter__()
        self.task = self.bar.add_task(self.title, total=self.total, now="")
        threading.Thread(target=self._ticking, daemon=True).start()  # the seconds of a long run, as they pass
        return self

    def __exit__(self, *exc) -> None:
        self.ended.set()
        self.bar.__exit__(*exc)

    def _ticking(self) -> None:
        while not self.ended.wait(0.5):
            self.tick()

    def event(self, what: str, name: str, outcome=None) -> None:
        with self.lock:
            if what == "start":
                self.running[name] = time.monotonic()
            elif what == "done":
                self.running.pop(name, None)
                self.bar.advance(self.task)
                if outcome is not None and not outcome.ok and outcome.status != checks.SKIP:
                    colour = "yellow" if outcome.status == checks.TIMEOUT else "red"
                    self.bar.console.print(f"  [{colour}]{name}: {outcome.status}[/]", highlight=False)
            elif what == "profile":
                self.running = {f"profiling the grounding of {name}": time.monotonic()}
            self._show()

    def _show(self) -> None:
        now = time.monotonic()
        text = ", ".join(f"{n} {now - t:.0f}s" for n, t in sorted(self.running.items(), key=lambda x: x[1]))
        self.bar.update(self.task, now=f"[dim]{text}[/dim]" if text else "")

    def tick(self) -> None:
        with self.lock:
            self._show()


def print_outcomes(outcomes: list[checks.Outcome], title: str) -> bool:
    """Prints a table of outcomes; True when one is not a pass (or a skip)."""
    table = Table("example", "status", "details", title=title)
    for o in outcomes:
        colour = {"pass": "green", "skip": "yellow"}.get(o.status, "red")
        table.add_row(o.example, f"[{colour}]{o.status}[/]", "\n".join([o.reason, *o.details]).strip())
    console.print(table)
    return any(o.status not in ("pass", "skip") for o in outcomes)


def print_issues(n: Node, title: bool = True) -> bool:
    """Prints the issues of a node (its holdout instances included); True when one is an error."""
    issues = linting.lint(n, holdout=True)
    for i in issues:
        colour = "red" if i.level == linting.ERROR else "yellow"
        console.print(f"[{colour}]{i.level}[/] {n.template_name}: {i.where}: {i.text}", soft_wrap=True)
    return any(i.level == linting.ERROR for i in issues)


@app.command(context_settings={"allow_extra_args": True, "ignore_unknown_options": True}, rich_help_panel="Check")
def test(ctx: typer.Context, path: PathArg = Path(".")):
    """Run the examples with pytest (of PATH and its subproblems); extra options go to pytest."""
    node = node_at(path)
    for n in [*node.descendants(), node]:
        attempts.sync(n)
    command = [sys.executable, "-m", "pytest", "-p", "tiger.pytest_plugin", "-p", "no:cacheprovider",
               "--rootdir", str(path), str(path), *ctx.args]
    raise typer.Exit(subprocess.call(command))


@app.command("attempts", rich_help_panel="Look")
def list_attempts(path: PathArg = Path("."),
                  restore: Annotated[Optional[int], typer.Option("--restore", metavar="NUMBER",
                                                                 help="make this attempt the solution again")] = None):
    """The attempts of a node: action, examples passed, which one is the solution. --restore N: attempt N is the
    solution again."""
    node = node_at(path)
    if restore is not None:
        try:
            attempt = attempts.restore(node, restore)
        except KeyError as e:
            console.print(f"[red]{e.args[0]}[/red]")
            raise typer.Exit(1)
        console.print(f"[green]solution.lp[/green] is attempt {attempt.number} ({attempt.passed}/{attempt.total} "
                      f"passed when recorded)")
        return
    now = attempts.sync(node)
    table = Table("#", "action", "passed", "time", "reason", title=f"{node.template_name}: attempts")
    for a in attempts.all_of(node):
        info = a.info
        mark = "[green]← solution[/green]" if now and a.number == now.number else ""
        colour = "green" if a.passed == a.total and a.total else "red"
        note = " ".join(a.reason.split())[:80]
        table.add_row(f"{a.number} {mark}", info.get("action", ""),
                      f"[{colour}]{a.passed}/{a.total}[/]", str(info.get("time", "")).replace("T", " "), note)
    console.print(table)


def transpiled(node: Node, show: bool) -> str:
    """The solution with its templates expanded; with show, #show for the output predicates only."""
    code = templates.expand(node)
    if show:
        code = "\n".join(line for line in code.splitlines() if not line.lstrip().startswith("#show")) + "\n"
        code += "".join(f"#show {s}.\n" for s in node.outputs) or "#show.\n"
    return code


@app.command(rich_help_panel="Look")
def solution(path: PathArg = Path("."),
             template: Annotated[bool, typer.Option("--template", help="the node's own code as its template, the "
                                                                       "one its parent applies")] = False,
             expand: Annotated[bool, typer.Option("--expand", help="the templates expanded: plain ASP that clingo "
                                                                   "reads")] = False,
             show: Annotated[bool, typer.Option("--show", help="with --expand: #show for the output predicates "
                                                               "(the other #show dropped)")] = False,
             tests: Annotated[bool, typer.Option("--tests", help="the examples as dumbo-asp's __test__ blocks, in "
                                                                 "each template (and of the program): a file "
                                                                 "dumbo-asp tests on its own")] = False,
             output: Annotated[Optional[Path], typer.Option("--output", "-o", help="write it to this file")] = None):
    """The solution as written, after the templates it applies (its subproblems', the library's, each after those it
    applies): with dumbo-asp, all it needs (dumbo-asp's own templates are known to dumbo-asp). --expand: plain ASP,
    e.g. `tiger solution PATH --expand --show | clingo - instance.lp`. Highlighted on a terminal, plain when piped or
    written."""
    node = node_at(path)
    if template and expand:
        console.print("[red]--template or --expand, not both[/red]")
        raise typer.Exit(2)
    if show and not expand:
        console.print("[red]--show goes with --expand[/red]")
        raise typer.Exit(2)
    if tests and expand:
        console.print("[red]--tests or --expand, not both: an expanded program has no tests[/red]")
        raise typer.Exit(2)
    try:
        if expand:
            code = transpiled(node, show)
        else:
            if node.solution is None:
                raise ValueError(f"{node.path} has no solution")
            own = templates.template_of(node, tests) if template else node.solution
            if tests and not template:
                from tiger import testblocks
                if blocks := testblocks.program_tests(node):
                    own = f"{own.rstrip()}\n\n{blocks}\n"
            used = templates.definitions(node, node.solution, tests)
            code = f"{used}\n{own}" if used else own
    except ValueError as e:
        console.print(f"[red]{e}[/red]")
        raise typer.Exit(1)
    if output is not None:
        output.write_text(code)
        console.print(f"[green]written[/green] {output}")
    elif sys.stdout.isatty():
        console.print(highlight.syntax(code, word_wrap=True))
    else:
        sys.stdout.write(code)


@app.command("templates", rich_help_panel="Look")
def list_templates(path: PathArg = Path("."),
                   name: Annotated[str, typer.Argument(help='a template, "@dumbo/...", "lib/..." or "@tiger/...": its '
                                                            'documentation (default: the list)')] = "",
                   search: Annotated[str, typer.Option(help="the best matches for these words, as the agent's "
                                                            "find_templates gives them")] = "",
                   topic: Annotated[str, typer.Option(help="only the topics containing this text (graphs, grids, "
                                                           "\"this tree\", ...)")] = "",
                   topics: Annotated[bool, typer.Option("--topics", help="the topics, with how many templates "
                                                                         "each")] = False,
                   source: Annotated[str, typer.Option(help="only these: dumbo, lib or tree")] = "",
                   used: Annotated[bool, typer.Option("--used", help="only those a solution of the tree "
                                                                     "applies")] = False,
                   hidden: Annotated[bool, typer.Option("--hidden", help="the hidden ones too, marked")] = False,
                   as_json: Annotated[bool, typer.Option("--json", help="everything known of each, as JSON")] = False):
    """The templates a solution of PATH may apply: dumbo-asp's (by topic), the library's, its subproblems'; not the
    hidden ones (hide_templates in the root's problem.md, TIGER_HIDE_TEMPLATES) unless --hidden. Each with its
    interface (in -> out), what it does, and the nodes of the tree that apply it; a family (one template per arity)
    is one row. With NAME: its documentation, as the agent's template tool gives it (what it does, the shape of
    each predicate, an example call)."""
    import dataclasses
    import json
    from tiger import context
    node = node_at(path)
    if name:
        console.print(context.template_doc(node, name.strip().strip('"')), markup=False, highlight=False)
        return
    if search:
        console.print(context.find_templates(node, search), markup=False, highlight=False)
        return
    if source and source not in ("dumbo", "lib", "tree"):
        raise typer.BadParameter("one of dumbo, lib, tree", param_hint="--source")
    found = [i for i in templates.catalogue(node, hidden=hidden)
             if (not topic or topic.lower() in i.topic.lower()) and (not source or i.source == source)
             and (not used or i.applied_by)]
    if as_json:
        console.print_json(json.dumps([dataclasses.asdict(i) for i in found]))
        return
    by_topic: dict[str, list] = {}
    for i in found:
        by_topic.setdefault(i.topic, []).append(i)
    if topics:
        table = Table("topic", "templates", "applied here", "source")
        for t, items in by_topic.items():
            table.add_row(t, str(len(items)), str(sum(1 for i in items if i.applied_by)),
                          ", ".join(sorted({i.source for i in items})))
        console.print(table)
        return
    if not found:
        console.print("No template matches.")
        return

    def shape(signatures) -> str:
        return ", ".join(s.split(":")[0] for s in signatures) or "-"

    for t, items in by_topic.items():
        table = Table("template", "in -> out", "what it does", "applied by", title=f"{t} ({len(items)})",
                      title_justify="left", show_lines=False)
        for i in items:
            label = i.name + (f"  [dim]x{len(i.members)}[/dim]" if i.members else "") + (
                "  [dim]+ guaranteed[/dim]" if i.guaranteed else "") + ("  [red]hidden[/red]" if i.hidden else "")
            table.add_row(label, f"{shape(i.inputs)} -> {shape(i.outputs)}", i.summary,
                          ", ".join(i.applied_by))
        console.print(table)
    shown = len(found)
    console.print(f"[dim]{shown} template{'s' * (shown != 1)} in {len(by_topic)} topic{'s' * (len(by_topic) != 1)}; a family (xN) is one template per arity; "
                  f"+ guaranteed: a variant that also requires what it computes. tiger templates NAME for one's "
                  f"interface and example call.[/dim]")
    if not hidden:
        from tiger import generated
        made = () if generated.visible() else generated.names()
        default = set(templates.hidden_by_default()) | set(made)
        others = [n for n in templates.all_names(node) if templates.is_hidden(node, n) and n not in default]
        if others:
            console.print(f"[dim]{len(others)} hidden: {', '.join(others)} (--hidden to list them)[/dim]",
                          soft_wrap=True)
        console.print(f"[dim]hidden in every tree: dumbo-asp's {', '.join(templates.HIDDEN_TOPICS)} (one rule "
                      f"each)" + (f"; tiger's {len(made)} generated templates ({generated.ENV}=1 shows them)"
                                  if made else "") + "[/dim]", soft_wrap=True)


@app.command(rich_help_panel="Look")
def skills(name: Annotated[str, typer.Argument(help="a skill: its whole note (default: the list)")] = ""):
    """The skills: notes on ASP for kinds of problems (tiger/prompts/skills), as the agent's skill tool gives them."""
    from tiger import skills as notes
    if name:
        console.print(notes.text(name), markup=False, highlight=False)
        return
    for s in notes.available().values():
        console.print(f"[bold]{s.name}[/bold]" + (f" [dim](pushed: {s.push})[/dim]" if s.push else "")
                      + f": {s.description}", highlight=False)


@app.command(rich_help_panel="Look")
def draft(path: PathArg = Path("."),
          submit: Annotated[bool, typer.Option("--submit", help="record it as an attempt, whatever it does (the "
                                                                 "agent's drafts are recorded only when better)")] = False):
    """The draft a session left, when it is not the solution (_tiger/.trace/conversations/draft.lp), with its results on the examples;
    the next session starts from it."""
    from tiger.tools import Workbench
    node = node_at(path)
    bench = Workbench(node)
    if not bench.unsubmitted:
        console.print("[dim]no draft: the next session starts from the solution[/dim]")
        return
    console.print(highlight.syntax(bench.draft, word_wrap=True) if sys.stdout.isatty() else bench.draft,
                  markup=False, highlight=False)
    said = bench.submit("submitted by the user") if submit else bench.results()
    said = re.sub(r"\n?<system-reminder>.*?</system-reminder>", "", said, flags=re.S)  # for the agent, not for you
    console.print(said, markup=False, highlight=False)


# ---------------------------------------------------------------- the shared library (TIGER_LIBRARY: tiger/library.py)
library_app = typer.Typer(no_args_is_help=True, help="The shared library: templates solved in one tree, applied in any "
                                                     "other as lib/NAME (folder: TIGER_LIBRARY).")
app.add_typer(library_app, name="library", rich_help_panel="Other")


def shared_folder():
    from tiger import library
    if library.folder() is None:
        console.print(f"[red]no shared library: set {library.ENV} to its folder[/red]")
        raise typer.Exit(2)
    return library


@library_app.command("list")
def library_list(search: Annotated[str, typer.Option(help="the best matches for this text")] = ""):
    """The templates of the shared library (with --search, the best matches for a text)."""
    library = shared_folder()
    table = Table("template", "problem", "from")
    for e in (library.search(search, limit=20) if search else library.entries()):
        origin = (e.path / "origin.yaml").read_text().split("node: ", 1)[-1].split("\n")[0] \
            if (e.path / "origin.yaml").exists() else ""
        table.add_row(e.template_name, e.summary(), origin)
    console.print(table)


@library_app.command("add")
def library_add(path: PathArg, name: Annotated[Optional[str], typer.Argument(help="default: the node's folder name")] = None):
    """Put a solved node's template in the shared library, with its text and examples."""
    library = shared_folder()
    node = node_at(path)
    if checks.status(node) != "solved":
        console.print("[red]the node does not pass all its examples[/red]")
        raise typer.Exit(1)
    try:
        entry = library.add(node, name)
    except ValueError as e:
        console.print(f"[red]{e}[/red]")
        raise typer.Exit(1)
    console.print(f"[green]shared[/green] as {entry.template_name}: {entry.path}")


@library_app.command("check")
def library_check():
    """Every template of the shared library on its own examples."""
    library = shared_folder()
    failing = 0
    for e in library.entries():
        outcomes = library.check(e)
        ok = all(o.ok or o.status == checks.SKIP for o in outcomes)
        failing += not ok
        console.print(f"[{'green' if ok else 'red'}]{summary(outcomes)}[/] {e.template_name}")
        for o in outcomes:
            if not o.ok:
                console.print(f"    {o.text().splitlines()[0]}", soft_wrap=True)
    if failing:
        raise typer.Exit(1)


# ---------------------------------------------------------------- the agent (LLM: tiger/llm.py)
HintOpt = Annotated[str, typer.Option(help="for the model: what to do or to avoid, or the answer to its question")]
ModelOpt = Annotated[Optional[str], typer.Option(help="the model (default TIGER_MODEL, else MODEL_NAME)")]
TurnsOpt = Annotated[Optional[int], typer.Option(help="turns of a session on a node, at most (default TIGER_TURNS, "
                                                      "else 40)")]


VerboseOpt = Annotated[bool, typer.Option("--verbose", "-v", help="the model's reasoning, the programs and the "
                                                                  "tools' results in full")]
AutoOpt = Annotated[bool, typer.Option("--auto", help="auto mode on: the questions of the agent (ask) are answered "
                                                     "by the model, as a reviewer that sees the whole problem, not by "
                                                     "a human (also TIGER_AUTO=1)")]
PlainOpt = Annotated[bool, typer.Option("--plain", help="the work as lines in the terminal, not on the screen "
                                                       "with collapsible blocks (also TIGER_SCREEN=0)")]
DecomposeOpt = Annotated[str, typer.Option(help="auto: the model decides whether to split a node; always: the root is "
                                                "split first; never: nothing is split (default TIGER_DECOMPOSE, else "
                                                "auto)")]


def auto_from_env() -> bool:
    return os.environ.get("TIGER_AUTO", "").strip().lower() in ("1", "true", "yes", "on")


def session_for(model: str | None, shown, turns: int | None = None, resume=None, decompose: str = "",
                auto: bool = False):
    """A session with the model; shown: a tiger.display.Display, or a console.status spinner (one line)."""
    from tiger.display import Display, Status
    from tiger.llm import Settings, client
    from tiger.session import Session, decompose_mode
    try:
        mode = decompose_mode(decompose)
    except ValueError as e:
        console.print(f"[red]{e}[/red]")
        raise typer.Exit(2)
    llm = client(Settings.from_env(model))
    problem = llm.check()
    if problem:
        console.print(f"[red]{problem}[/red] (settings: tiger/llm.py)")
        raise typer.Exit(2)
    display = shown if isinstance(shown, Display) else Status(lambda text: shown.update(f"[cyan]{text}[/cyan]"))
    return Session(llm, display=display, turns=turns or 0, resume=resume, decompose=mode,
                   auto=auto or auto_from_env())


CHECKED: dict[Path, list] = {}  # the outcomes print_report found, for status right after it (one check, not two)


def print_report(report, indent: str = "") -> None:
    tools = ", ".join(f"{k} {v}" for k, v in report.tools.items())
    colour = {"done": "green", "ask": "yellow", "waiting": "yellow"}.get(report.ended, "red")
    console.print(f"{indent}[bold]{report.node.template_name}[/bold] [{colour}]{report.ended}[/]"
                  + (f" [dim]{report.turns} turns, {report.seconds / 60:.1f} min{'; ' + tools if tools else ''}[/dim]"
                     if report.turns else ""), soft_wrap=True)
    if report.reason:
        console.print(f"{indent}  [dim]{' '.join(report.reason.split())}[/dim]", soft_wrap=True)
    for line in report.lines:
        console.print(f"{indent}  {line}", soft_wrap=True)
    solution = (report.node.solution or "").strip()
    for a in report.tried:
        good = a.total and a.passed == a.total
        line = (f"{indent}  attempt {a.number} ({a.info['action']}): [{'green' if good else 'red'}]"
                f"{a.passed}/{a.total} passed[/] when recorded")
        if solution and a.code.strip() == solution:  # the solution: its examples may have changed since
            outcomes = CHECKED[report.node.path] = checks.check_all(report.node)  # status, next, reuses them
            now = sum(o.ok for o in outcomes)
            if (now, len(outcomes)) != (a.passed, a.total):
                line += (f"; [{'green' if now == len(outcomes) else 'red'}]{now}/{len(outcomes)} now[/] "
                         f"(the solution, on the examples as they are now)")
        console.print(line, soft_wrap=True)
    for child in report.created:
        console.print(f"{indent}  created {child.path}")
    for child in report.children:
        print_report(child, indent + "  ")


@app.command(rich_help_panel="Agent")
def solve(path: PathArg = Path("."), hint: HintOpt = "", model: ModelOpt = None, turns: TurnsOpt = None,
          resume: Annotated[bool, typer.Option("--resume", help="go on with the last conversation of the tree, shown "
                                                                "first (also one that ended with done or ask)")] = False,
          verbose: VerboseOpt = False, decompose: DecomposeOpt = "", auto: AutoOpt = False, plain: PlainOpt = False,
          split: Annotated[bool, typer.Option("--split", help="split the current program as it is (each part's "
                                                               "rules), to find the part that is wrong (implies "
                                                               "--decompose always)")] = False,
          compact: Annotated[bool, typer.Option("--compact", help="with --resume: the model summarizes the "
                                                                   "conversation first (as Claude Code's /compact), "
                                                                   "and the session goes on from the summary")] = False,
          agent_name: Annotated[str, typer.Option("--agent", help="who works: tiger, or kilo (Kilo with tiger's "
                                                                  "tools through MCP, shown on tiger's screen)")]
          = "tiger"):
    """The agent works on the node in a session, with tools (write, edit, run, template, skill, add_examples,
    decompose, ask, done), as Claude Code does: subproblems not solved come first, each in a session of its own. The
    model decides whether to split a node (--decompose auto), or the root is split first (always). --decompose always
    on a node with a program or subproblems: a session that splits it (solved or not), then writes its program
    applying the parts; --split: its current program split as it is. A hint answers the question a node waits on.
    A session stopped keeps its draft (the next one starts from it), and --resume goes on with its conversation.
    --agent kilo: Kilo works on the node instead (tiger/kilo.py), with tiger's tools through MCP (the v2
    toolset; TIGER_MCP_TOOLS= for the seven tools only)."""
    if agent_name not in ("tiger", "kilo"):
        console.print(f"[red]--agent: tiger or kilo (got {agent_name})[/red]")
        raise typer.Exit(2)
    if agent_name == "kilo":
        if resume or compact or split or decompose or turns:
            console.print("[red]--agent kilo: no --resume, --compact, --split, --decompose or --turns[/red]")
            raise typer.Exit(2)
        kilo_agent(path, hint, model, verbose, plain)
        return
    if compact and not resume:
        console.print("[red]--compact goes with --resume[/red]")
        raise typer.Exit(2)
    if compact:
        compact_last(path, model)
    node = node_at(path)
    if split and node.solution is None:
        console.print("[red]--split: there is no program to split[/red]")
        raise typer.Exit(1)
    always = split or decompose.strip().lower() == "always"
    if always and not resume and (node.solution is not None or node.children):
        note = "Split the current program as it is: decompose with split_program true." if split else ""
        agent(path, hint, model, turns, False, verbose, "auto", "decompose", note, auto=auto, plain=plain)
        return
    agent(path, hint, model, turns, resume, verbose, decompose, "solve", auto=auto, plain=plain)


def kilo_agent(path: Path, hint: str, model: str | None, verbose: bool, plain: bool) -> None:
    """tiger solve --agent kilo: Kilo on the node, shown as a session (tiger/kilo.py); its report and the status."""
    from tiger import bench, kilo
    from tiger.llm import Settings
    node = node_at(path)
    settings = Settings.from_env(model)
    try:
        bench.kilo_command()
    except bench.LeftOut as e:
        console.print(f"[red]{e}[/red]")
        raise typer.Exit(2)
    report = shown(lambda display: kilo.solve(node, settings, display, message=hint), verbose, plain,
                   about=screen_about("solve · kilo", settings.model), messages=True)
    print_report(report)
    console.print()
    status(path, run=True)


def compact_last(path: Path, model: str | None) -> None:
    """Compacts the last conversation of the tree (as Claude Code's /compact): the model summarizes it, and the
    session resumed goes on from the summary. Sessions also compact by themselves, near the context window."""
    from tiger.llm import LLMError
    from tiger.session import last_conversation
    node = node_at(path)
    found = last_conversation(node)
    if found is None:
        console.print("[yellow]no conversation to compact[/yellow]")
        raise typer.Exit(1)
    with console.status("compacting") as spinner:
        try:
            made = session_for(model, spinner).compact_file(found)
        except LLMError as e:
            console.print(f"[red]compact: {e}[/red]")
            raise typer.Exit(1)
    console.print(f"compacted {found.relative_to(node.path)} into {made.relative_to(node.path)}")


ASKING = threading.Lock()  # one question on the terminal at a time (subproblems run at once)


def at_terminal() -> bool:
    """Whether a human is at a terminal (stdin and stdout). Ask it before a live display starts: Rich's Live
    replaces sys.stdout with a proxy that is no terminal."""
    return sys.__stdin__.isatty() and sys.__stdout__.isatty()


class Answer(str):
    """A human's answer, with who gave it: the human, or the model's proposal the human accepted."""
    by: str = "the human"


ACCEPTED = "the human (the model's proposal, accepted)"
WAIT = "wait"  # typed instead of an answer: the node waits, as with no human


def put_to_human(node, question: str, proposal: str | None, title: str = "asks you") -> Answer | None:
    """The question shown at the terminal, with the model's proposed answer when there is one; the answer read.
    Enter accepts the proposal (with none: leaves the node waiting); `wait`, Ctrl-D or Ctrl-C leave it waiting."""
    console.print(Panel(Markdown(question), title=f"[yellow]{node.template_name} {title}[/yellow]",
                        border_style="yellow"))
    if proposal:
        console.print(Panel(Markdown(proposal), title="[cyan]proposed answer (the model, as a reviewer of the whole "
                                                      "problem)[/cyan]", border_style="cyan"))
    hint = (f"Enter: accept the proposal; {WAIT}: leave it waiting" if proposal else "empty: leave it waiting")
    try:
        said = console.input(f"[bold yellow]your answer[/bold yellow] ({hint}) [bold]>[/bold] ").strip()
    except (EOFError, KeyboardInterrupt):
        return None
    if said.lower() == WAIT or (not said and not proposal):
        return None
    answer = Answer(said or proposal)
    answer.by = "the human" if said else ACCEPTED
    return answer


def proposal_for(session, node, question: str) -> str | None:
    """The model's proposed answer to a question, while the human waits (none when TIGER_PROPOSE is off)."""
    from tiger.session import propose_from_env
    if session is None or session.llm is None or not propose_from_env():
        return None
    with console.status("[dim]the model proposes an answer...[/dim]"):
        return session.propose(node, question)


def ask_human(display, session=None):
    """What asks the human at the terminal a question of ask: the live display paused, the question shown with the
    model's proposed answer, the answer read (wait, Ctrl-D or Ctrl-C: none, the node waits as without a human)."""
    def asking(node, question: str) -> str | None:
        with ASKING:
            display.pause()
            try:
                return put_to_human(node, question, proposal_for(session, node, question))
            finally:
                console.print()
                display.resume()
    return asking


def on_screen(plain: bool = False) -> bool:
    """The work on the Textual screen (tiger/tui.py): at a terminal, unless --plain or TIGER_SCREEN=0."""
    return (not plain and at_terminal()
            and os.environ.get("TIGER_SCREEN", "").strip().lower() not in ("0", "false", "no", "off"))


def screen_about(task: str, model: str | None) -> str:
    """The screen's header: the command and the model."""
    model = model or os.environ.get("TIGER_MODEL", "")
    return f"{task} · {model}" if model else task


def shown(work, verbose: bool, plain: bool = False, about: str = "", messages: bool = False):
    """work(display), on the screen with collapsible blocks, or as lines in the terminal (display.Rich). messages: the
    screen has a box where the user writes to the model while it works."""
    if on_screen(plain):
        from tiger import tui
        return tui.run(work, console, verbose, about, messages=messages)
    from tiger.display import Rich
    with Rich(console, verbose) as display:
        return work(display)


def agent(path: Path, hint: str, model: str | None, turns: int | None, resume: bool, verbose: bool, decompose: str,
          task: str, note: str = "", auto: bool = False, plain: bool = False) -> None:
    """A session of the agent on the node (solve, decompose), its report and the tree's status after it. note:
    tiger's own instruction for the session, given with the hint (which alone answers a question)."""
    from tiger.llm import LLMError
    from tiger.session import last_conversation
    node = node_at(path)
    found = None
    if resume:
        found = last_conversation(node)
        console.print(f"resuming {found.relative_to(node.path)}" if found else
                      "[yellow]no conversation to resume: a new session[/yellow]")
    answers = []
    if hint and (waiting := tree.waiting_in(node)):  # the answer to its question: it goes to that node
        tree.answered(waiting, f"hint: {hint}", hint)
        console.print(f"answered the question of {waiting.template_name} with the hint")
    here = at_terminal()  # before the live display: it replaces sys.stdout with a proxy that is no terminal

    def work(display):
        nonlocal hint
        session = session_for(model, display, turns, found, decompose, auto)
        if here and not hint and not session.auto:  # the questions waiting, to the human here, one by one
            display.pause()
            try:
                for waiting in tree.all_waiting(node):
                    question = (waiting.path / tree.QUESTION).read_text().split("## To answer")[0].strip()
                    said = put_to_human(waiting, question, proposal_for(session, waiting, question), "waits for you")
                    if said:
                        tree.answered(waiting, f"by {said.by}: {said}", said, by=said.by)
                        answers.append(f"The human answered the question of {waiting.template_name}"
                                       + (" (accepting the model's proposal)" if said.by == ACCEPTED else "")
                                       + f": {said}")
            finally:
                display.resume()
            hint = "\n".join(answers)
        if session.auto:  # the questions waiting, answered by the model first
            said = []
            for waiting in tree.all_waiting(node):
                question = (waiting.path / tree.QUESTION).read_text().split("## To answer")[0].strip()
                if answer := session.auto_answer(waiting, question):
                    tree.answered(waiting, f"by the model (auto mode): {answer}", answer, by="the model (auto mode)")
                    said.append(f"The model (auto mode) answered the question of {waiting.template_name}: {answer}")
            hint = "\n".join(x for x in (hint, *said) if x)
        elif here:  # a question of ask is put to the human now, and the session goes on with the answer
            session.human = ask_human(display, session)
        try:
            return session.run(node, " ".join(x for x in (note, hint) if x), task=task)
        except (LLMError, ValueError) as e:
            after.append(f"[red]{task}: {e}[/red]")
            raise typer.Exit(1)
    after: list[str] = []  # said once the screen is gone
    try:
        report = shown(work, verbose, plain, about=screen_about(task, model), messages=True)  # notes to the model
    except KeyboardInterrupt:
        after.append("[yellow]stopped[/yellow]: the draft and the conversation are saved; `tiger solve --resume` "
                     "goes on with them (`tiger solve` starts a new session from the draft)")
        raise typer.Exit(130)
    finally:
        for line in after:
            console.print(line)
    print_report(report)
    if waiting := tree.waiting_in(node):
        console.print(f"\n[yellow]waiting for a human:[/yellow] {waiting.path / tree.QUESTION}\n")
        console.print((waiting.path / tree.QUESTION).read_text().split("## To answer")[0].strip(), soft_wrap=True)
    console.print()
    status(path, run=True)


CHAT_COMMANDS = (  # /help: one line per command
    ("/check", "the examples on the solution"),
    ("/draft", "the draft and its results"),
    ("/todo", "the model's to-do list"),
    ("/memory", "the memory of the tree"),
    ("/decompose [TEXT]", "ask the model to split the node into subproblems (TEXT: how)"),
    ("/split [TEXT]", "ask the model to split the current program as it is, to find the part that is wrong"),
    ("/btw TEXT", "a note the model reads at its next turn, without stopping (while it waits for you: a message)"),
    ("/compact", "summarize the conversation"),
    ("/exit", "leave (also Ctrl-D); `tiger chat --resume` goes on later"),
    ("Ctrl-C", "stop the model's turn"),
    ("an empty line", "tell the model to go on"),
)
CHAT_HELP = "\n".join(f"{keys:<19}{what}" for keys, what in CHAT_COMMANDS)
CHAT_DECOMPOSE = ("Decompose this node: split it into subproblems with the decompose tool (names, texts and "
                  "interfaces; examples and code are optional), each solved in a session of its own, then write this "
                  "node's program applying them. Do not write one program for the whole node.")
CHAT_SPLIT = ("Split the current program as it is: call decompose with split_program true (each part's code is its "
              "rules as they are, and this node's code applies them; the split must behave as the program on the "
              "examples). Then the part that fails its own examples is the wrong one.")
CHAT_SENDS = {"/decompose": CHAT_DECOMPOSE, "/split": CHAT_SPLIT}  # commands that are a message to the model


def chat_sends(command: str) -> str | None:
    """The message to the model that a /command sends (its words after it added), None when it sends none."""
    name, _, rest = command.strip().partition(" ")
    return " ".join([CHAT_SENDS[name], rest.strip()]).strip() if name in CHAT_SENDS else None


def tui_run(work, verbose: bool, about: str, commands):
    from tiger import tui
    return tui.run(work, console, verbose, about, commands)


def chat_command(path: Path, said: str) -> tuple[str, str]:
    """A /command of the chat on the screen: ("show", what it prints), ("send", the message to the model) or
    ("unknown", why not). Run in a thread of its own: /check runs the examples."""
    command = said.strip()
    if (message := chat_sends(command)) is not None:
        return "send", message
    if command == "/help":
        return "show", CHAT_HELP
    shown = {"/check": lambda: check(path, recursive=False, timeout=None, mutations=False),
             "/draft": lambda: draft(path, submit=False), "/todo": lambda: _print_todo(path),
             "/memory": lambda: memory(path, add="")}.get(command)
    if shown is None:
        return "unknown", f"unknown command {command} (/help)"
    with COMMAND_OUTPUT, console.capture() as captured:  # what it prints, for the screen
        try:
            shown()
        except typer.Exit:  # it found nothing to show, or a failure: said already
            pass
    return "show", captured.get() or "(nothing to show)"


COMMAND_OUTPUT = threading.Lock()  # one command's output captured at a time


def _print_todo(path: Path) -> None:
    """The to-do list the agent keeps for the node (its todo tool): [ ] pending, [>] in progress, [x] done."""
    from tiger.workspace import todo_items, todo_text
    items = todo_items(node_at(path))
    console.print(todo_text(items) if items else "[dim]no to-do list[/dim]", markup=False, highlight=False)


@app.command(rich_help_panel="Agent")
def chat(path: PathArg = Path("."), model: ModelOpt = None, turns: TurnsOpt = None,
         resume: Annotated[bool, typer.Option("--resume", help="go on with the node's last conversation")] = False,
         verbose: VerboseOpt = False, decompose: DecomposeOpt = ""):
    """Work on the node with the agent, as in Claude Code: you write, it works with the tools until it answers you
    (text with no tool, done or ask), then you write again, in the same conversation. /help for the commands."""
    from tiger.display import Rich
    from tiger.llm import LLMError, load_conversation
    node = node_at(path)
    found = None
    if resume:
        saved = [f for f in (node.path / CONVERSATIONS).glob("[0-9][0-9][0-9]-*.yaml")
                 if (load_conversation(f).get("ended") or "") != "compacted"]
        found = max(saved, key=lambda f: f.stat().st_mtime, default=None)
        console.print(f"resuming {found.relative_to(node.path)}" if found else "[yellow]no conversation: a new one")
    if on_screen():  # as the other commands: on the screen, the user writing in a box at its bottom
        def work(display):
            session = session_for(model, display, turns, found, decompose)
            session.human = ask_human(display, session)
            return session.chat(node, display.app.listen)
        try:
            report = tui_run(work, verbose, screen_about("chat", model), lambda said: chat_command(path, said))
        except (LLMError, ValueError) as e:
            console.print(f"[red]chat: {e}[/red]")
            raise typer.Exit(1)
        print_report(report)
        return
    console.print(f"[dim]chat on {node.path}: /help for the commands, /exit or Ctrl-D to leave[/dim]")
    with Rich(console, verbose) as display:
        def listen() -> str | None:
            display.pause()
            try:
                while True:
                    said = console.input("[bold cyan]> [/bold cyan]")
                    command = said.strip()
                    if command in ("/exit", "/quit"):
                        return None
                    shown = {"/help": lambda: console.print(CHAT_HELP, markup=False, highlight=False),
                             "/check": lambda: check(path, recursive=False, timeout=None, mutations=False),
                             "/draft": lambda: draft(path, submit=False), "/todo": lambda: _print_todo(path),
                             "/memory": lambda: memory(path, add="")}.get(command)
                    if shown is not None:
                        try:
                            shown()
                        except typer.Exit:  # it found nothing to show, or a failure: said already
                            pass
                    elif (message := chat_sends(command)) is not None:
                        return message
                    elif command.split(maxsplit=1)[:1] == ["/btw"]:  # the model waits for the user: a message
                        return command.removeprefix("/btw").strip()
                    elif command.startswith("/") and command != "/compact":
                        console.print(f"[yellow]unknown command {command}[/yellow] (/help)")
                    else:
                        return said
            except (EOFError, KeyboardInterrupt):
                return None
            finally:
                display.resume()

        session = session_for(model, display, turns, found, decompose)
        session.human = ask_human(display, session)  # a question of ask: answered here, with a proposal
        try:
            report = session.chat(node, listen)
        except (LLMError, ValueError) as e:
            console.print(f"[red]chat: {e}[/red]")
            raise typer.Exit(1)
    print_report(report)


@app.command(rich_help_panel="Agent")
def examples(path: PathArg = Path("."), hint: HintOpt = "", model: ModelOpt = None, turns: TurnsOpt = None,
             count: Annotated[int, typer.Option(help="new examples, at most (0: as many as the text needs)")] = 0,
             verbose: VerboseOpt = False, plain: PlainOpt = False):
    """The agent writes examples for the node from its text, as its add_examples tool does: one per requirement the
    examples do not test yet. They are the model's (they never replace yours, and count less); with a solution,
    each one it fails is shown, to decide by the text."""
    from tiger.llm import LLMError
    node = node_at(path)
    try:
        report = shown(lambda display: session_for(model, display, turns).examples(node, hint, count), verbose, plain,
                       about=screen_about("examples", model))
    except LLMError as e:
        console.print(f"[red]examples: {e}[/red]")
        raise typer.Exit(1)
    except KeyboardInterrupt:
        console.print("[yellow]stopped[/yellow]")
        raise typer.Exit(130)
    print_report(report)
    console.print(f"\nwritten: {', '.join(report.examples)}" if report.examples else "\nno example written")
    if report.examples and node.solution is not None:
        check(path, recursive=False, timeout=None, mutations=False)


@app.command(rich_help_panel="Look")
def memory(path: PathArg = Path("."),
           add: Annotated[str, typer.Option("--add", help="a note for every later session of the tree")] = ""):
    """The memory of the tree (_tiger/memory.md at its root, as Claude Code's CLAUDE.md): read by every session of every
    node. --add writes a note."""
    from tiger import memory as tree_memory
    node = node_at(path)
    if add:
        console.print(f"written to {tree_memory.path(node)}: {tree_memory.add(node, add, 'by the user')}",
                      markup=False)
        return
    console.print(tree_memory.text(node) or "[dim]no memory yet: tiger memory PATH --add TEXT[/dim]",
                  markup=not tree_memory.text(node), highlight=False)


@app.command(rich_help_panel="Check")
def run(path: PathArg,
        program: Annotated[Path, typer.Argument(help="a file of ASP rules (they may apply templates)")],
        given: Annotated[str, typer.Argument(help="the name of an example of the node, or a file of facts")],
        show: Annotated[str, typer.Option(help="the predicates to show, comma-separated (default: all but __x)")] = ""):
    """Run some rules on one input of the node, as the agent's run tool does: the first answer sets (no LLM)."""
    from tiger.running import predicates, run_program
    node = node_at(path)
    facts = Path(given).read_text() if Path(given).is_file() else given
    shown = predicates(show)
    judged = program.resolve() == (node.path / "solution.lp").resolve()  # the solution itself, not a scratch encoding
    console.print(run_program(node, program.read_text(), facts, shown, judge=judged), markup=False, highlight=False, soft_wrap=True)


@app.command(rich_help_panel="Other")
def hook(name: Annotated[str, typer.Argument(help="post-edit or stop")]):
    """A hook of Claude Code (tiger/claude_code.py): its event on stdin (JSON), the answer on stdout."""
    from tiger import claude_code
    if name not in claude_code.HOOKS:
        console.print(f"[red]no hook {name!r}: {', '.join(claude_code.HOOKS)}[/red]")
        raise typer.Exit(2)
    if answer := claude_code.hook(name, sys.stdin.read()):
        print(answer)


@app.command("mcp", rich_help_panel="Other")
def mcp_command(path: PathArg = Path("."),
                tools: Annotated[Optional[str], typer.Option("--tools", help="the toolset: v2 adds compare, "
                                                             "add_example, step, check_step and apply_template "
                                                             "(default: TIGER_MCP_TOOLS, else the seven tools)")]
                = None):
    """tiger as an MCP server on stdio, for the problem folder PATH: its checks as tools of any agent (Kilo, OpenCode,
    Claude Code, ...): write_solution and edit_solution answer with the results on every example (tiger/mcp_server.py)."""
    from tiger import mcp_server
    try:
        tools = mcp_server.toolset(tools)
    except ValueError as e:
        console.print(f"[red]--tools: {e}[/red]")
        raise typer.Exit(2)
    mcp_server.main(node_at(path).path, tools)


claude_app = typer.Typer(no_args_is_help=True, help="tiger for Claude Code: its plugin (skills and hooks) and "
                                                     "CLAUDE.md (tiger/claude_code.py).")
app.add_typer(claude_app, name="claude", rich_help_panel="Other")


@claude_app.command("plugin")
def claude_plugin(folder: Annotated[Path, typer.Argument(help="where to write it (then claude --plugin-dir FOLDER)")]):
    """Write the plugin: skills (tiger's), a hook that runs the examples after each edit of solution.lp, a hook that
    refuses to stop while one fails."""
    from tiger import claude_code
    console.print(f"written: {claude_code.write_plugin(folder)}")


@claude_app.command("guide")
def claude_guide(path: PathArg = Path("."),
                 write: Annotated[bool, typer.Option(help="write it to PATH/CLAUDE.md")] = False):
    """CLAUDE.md for a problem folder: tiger's rules, for Claude Code."""
    from tiger import claude_code
    text = claude_code.guide(node_at(path))
    if write:
        (path / "CLAUDE.md").write_text(text)
        console.print(f"written: {path / 'CLAUDE.md'}")
    else:
        print(text)


@app.command(rich_help_panel="Check")
def replay(conversation: Annotated[Path, typer.Argument(help="a saved conversation: NODE/_tiger/.trace/conversations/NNN-session.yaml")],
           task: Annotated[str, typer.Option(help="the session's task: solve, decompose or examples")] = "solve",
           decompose: DecomposeOpt = "",
           as_is: Annotated[bool, typer.Option("--as-is", help="replay on the tree as it is now, not on the node as "
                                                               "the session found it")] = False,
           every: Annotated[bool, typer.Option("--all", help="every call, not only those whose answer changed")] = False):
    """The tool calls of a saved session made again by tiger as it is now (no LLM; on a copy of the tree): which
    answers changed. Exit code 1 when some did."""
    from tiger import replay as replaying
    try:
        steps = replaying.replay(conversation, task=task, decompose=decompose, as_is=as_is)
    except (ValueError, FileNotFoundError) as e:
        console.print(f"[red]{e}[/red]")
        raise typer.Exit(2)
    changed = [s for s in steps if s.changed]
    for s in steps if every else changed:
        colour = "yellow" if s.changed else "dim"
        console.print(f"[{colour}]{s.number:>3} {s.tool}[/{colour}]  {'changed' if s.changed else 'same'}")
        for when, text in (("then", s.before), ("now", s.after)) if s.changed else (("then", s.before),):
            shown = "\n            ".join(line[:160] for line in replaying.verdict(text).splitlines())
            console.print(f"      {when + ':':<5} {shown}", markup=False, soft_wrap=True)
    first = f"; the first at call {changed[0].number} ({changed[0].tool})" if changed else ""
    console.print(f"{len(changed)} of {len(steps)} answers changed{first}")
    if changed:
        raise typer.Exit(1)


@app.command(rich_help_panel="Check")
def blame(path: PathArg = Path("."),
          write: Annotated[bool, typer.Option("--write", help="write each counterexample into its subproblem, as the "
                                                               "agent's subproblem tool does")] = False):
    """Where the failures of a node that applies subproblems are: a subproblem, or the node's own rules (no LLM)."""
    from tiger import blame as blaming
    node = node_at(path)
    if write:
        from tiger import examples as writing
        lines = writing.write_counterexamples(node)
        console.print("\n".join(lines) if lines else "[dim]no counterexample to write[/dim]", markup=not lines)
        return
    found = blaming.blame(node)
    if not found:
        console.print("nothing to blame: the node passes, or applies no solved subproblem, or no failure misses an "
                      "answer set")
        return
    for f in found:
        colour = {"child": "yellow", "parent": "red"}.get(f.verdict, "dim")
        console.print(f"[{colour}]{f.verdict}[/{colour}] {f.line()}", soft_wrap=True)
        if f.counterexample:
            import yaml
            ce = f.counterexample
            console.print(f"  counterexample for sub/{f.child} (`tiger blame --write` writes it):\n"
                          f"    examples/{ce['name']}.in.lp: {ce['input']}\n"
                          f"    examples/{ce['name']}.expect.yaml: "
                          f"{yaml.safe_dump(ce['expect'], default_flow_style=True).strip()}", soft_wrap=True)


@app.command(rich_help_panel="Other")
def ping(model: ModelOpt = None):
    """Check the LLM settings: the server answers and has the model."""
    from tiger.llm import Settings, client
    settings = Settings.from_env(model)
    llm = client(settings)
    problem = llm.check()
    if problem:
        console.print(f"[red]{problem}[/red]")
        raise typer.Exit(2)
    console.print(f"[green]ok[/green] {settings.model} on {settings.url}, {settings.provider} "
                  f"(think: {think_text(settings.think, getattr(llm, 'capabilities', list)())}, "
                  f"temperature {settings.temperature}, context {settings.num_ctx} ({context_source(llm)}), "
                  f"answer at most {settings.max_tokens} tokens)")


def context_source(llm) -> str:
    """Where the context size comes from: the model as the server has it loaded (a request cannot change it), else
    TIGER_NUM_CTX or the default."""
    loaded = getattr(llm, "loaded_context", lambda: 0)()
    if loaded and loaded == llm.settings.num_ctx:
        return "as the server has the model loaded"
    return "TIGER_NUM_CTX: the model is not loaded" if llm.settings.num_ctx_given else \
        "the default: the model is not loaded"


def think_text(think, capabilities: list[str]) -> str:
    """What TIGER_THINK means for this model: unset, the server decides (Ollama: a model that can think, thinks)."""
    if think is None:
        if "thinking" in capabilities:
            return "on, the model's default (TIGER_THINK=false turns it off)"
        return "off, the model cannot think" if capabilities else "the server's default"
    return {True: "on", False: "off"}.get(think, str(think))


@app.command("bench", rich_help_panel="Other")
def bench_command(
        problems: Annotated[str, typer.Option("-p", "--problems", help="comma-separated (default: all)")] = "",
        problem_set: Annotated[Optional[Path], typer.Option("--set", help="the folder of the problems (default: "
                                                            "benchmarks/problems; benchmarks/validazione: the "
                                                            "problems never used to build tiger)")] = None,
        runs: Annotated[int, typer.Option("-n", "--runs", help="runs of each problem")] = 1,
        label: Annotated[str, typer.Option(help="a name for the results folder")] = "",
        sessions: Annotated[int, typer.Option(help="sessions of a run on the root, at most (a session that runs out "
                                                   "of turns is followed by a new one)")] = 3,
        minutes: Annotated[float, typer.Option(help="minutes of a run, at most (checked between turns)")] = 60,
        model: ModelOpt = None, turns: TurnsOpt = None,
        prompts: Annotated[Optional[Path], typer.Option(help="a folder of prompts replacing tiger's, file by file "
                                                             "(TIGER_PROMPTS): an ablation")] = None,
        shared: Annotated[Optional[Path], typer.Option("--library", help="the shared library (TIGER_LIBRARY), shared "
                                                                       "by the runs; default: none")] = None,
        prepare: Annotated[Optional[Path], typer.Option(help="only make the trees, in this folder")] = None,
        listing: Annotated[bool, typer.Option("--list", help="list the problems and exit")] = False,
        decompose: DecomposeOpt = "",
        agents: Annotated[str, typer.Option("--agent", help="comma-separated: tiger, claude-code (Claude Code on the "
                                                            "same LLM server, the same tree, as a baseline), claude-asp "
                                                            "(Claude Code with tiger's plugin and CLAUDE.md), kilo (Kilo with "
                                                            "tiger's MCP server and AGENTS.md), kilo-bare (Kilo as "
                                                            "claude-code runs: its own tools)")] = "tiger",
        generated_templates: Annotated[bool, typer.Option("--generated-templates", help="tiger's generated templates "
                                                          "visible (TIGER_GENERATED_TEMPLATES=1; hidden by default): "
                                                          "whether they help")] = False,
        mcp_tools: Annotated[str, typer.Option("--mcp-tools", help="the toolset of tiger's MCP server for kilo "
                                               "and kilo-template: v2 adds compare, add_example, step, check_step "
                                               "and apply_template (TIGER_MCP_TOOLS; default: the seven tools)")]
        = "",
        claude_login: Annotated[bool, typer.Option("--claude-login", help="claude-code and claude-asp on Claude "
                                                   "Code's own login and models (TIGER_CLAUDE_MODEL), not on the LLM "
                                                   "server; tiger itself on Claude Code: TIGER_PROVIDER=claude-code")]
        = False):
    """tiger on the benchmark problems: a tree per problem (examples: the example and two instances; holdout: the
    others), tiger solve on it, the holdout scored. Results in results/tiger-bench/<time>-<label>/."""
    import json
    from dataclasses import asdict
    from datetime import datetime
    from tiger import bench
    from tiger.session import turns_from_env
    from tiger.llm import Settings
    from tiger.session import decompose_mode
    try:
        mode = decompose_mode(decompose)
    except ValueError as e:
        console.print(f"[red]{e}[/red]")
        raise typer.Exit(2)
    folders = bench.problems(problem_set.resolve() if problem_set else bench.PROBLEMS)
    if listing:
        for f in folders:
            meta = (f / "meta.yaml").read_text().split("\n")
            left = next((why for key, why in bench.LEFT_OUT.items() if f"score: {key}" in " ".join(meta)), "")
            console.print(f"{f.name}" + (f"  [dim](left out: {left})[/dim]" if left else ""))
        return
    wanted = [p.strip() for p in problems.split(",") if p.strip()]
    unknown = set(wanted) - {f.name for f in folders}
    if unknown:
        console.print(f"[red]unknown problems: {', '.join(sorted(unknown))}[/red]")
        raise typer.Exit(2)
    folders = [f for f in folders if not wanted or f.name in wanted]
    if claude_login:
        os.environ[bench.CLAUDE_LOGIN_ENV] = "1"
    from tiger import mcp_server
    try:
        mcp_tools = mcp_server.toolset(mcp_tools or None)
    except ValueError as e:
        console.print(f"[red]--mcp-tools: {e}[/red]")
        raise typer.Exit(2)
    chosen = [a.strip() for a in agents.split(",") if a.strip()]
    if not chosen or set(chosen) - {"tiger", "claude-code", bench.CLAUDE_ASP, "kilo", bench.KILO_BARE,
                                    bench.KILO_TEMPLATE}:
        console.print(f"[red]--agent: tiger, claude-code, {bench.CLAUDE_ASP}, kilo, {bench.KILO_BARE}, "
                      f"{bench.KILO_TEMPLATE} "
                      f"(got {agents})[/red]")
        raise typer.Exit(2)
    if prepare is not None:
        for f in folders:
            try:
                bench.make_tree(f, prepare / f.name)
                console.print(f"made {prepare / f.name}")
            except bench.LeftOut as e:
                console.print(f"[yellow]left out: {e}[/yellow]")
        return
    out = bench.RESULTS / (datetime.now().strftime("%Y%m%d-%H%M%S") + (f"-{label}" if label else ""))
    out.mkdir(parents=True)
    env = {"TIGER_PROMPTS": str(prompts.resolve()) if prompts else "",
           "TIGER_LIBRARY": str(shared.resolve()) if shared else "", "TIGER_DECOMPOSE": mode,
           "TIGER_GENERATED_TEMPLATES": "1" if generated_templates else os.environ.get("TIGER_GENERATED_TEMPLATES", ""),
           mcp_server.Toolsets.ENV: mcp_tools}
    with bench.environment(env):
        settings = Settings.from_env(model)
        info = {"model": settings.model, "provider": settings.provider, "think": settings.think,
                "turns": turns if turns is not None else turns_from_env(), "sessions": sessions, "minutes": minutes,
                "prompts": env["TIGER_PROMPTS"], "library": env["TIGER_LIBRARY"], "agents": ", ".join(chosen),
                "decompose": mode, "clingo": os.environ.get(asp.CLINGO_ENV, ""),
                "generated templates": "visible" if env["TIGER_GENERATED_TEMPLATES"] == "1" else "",
                "mcp tools": mcp_tools,
                "claude": ("login " + (os.environ.get("TIGER_CLAUDE_MODEL") or "default")) if claude_login else ""}
        done = []
        console.print(f"[bold]tiger bench[/bold] → {out}")
        console.print("  " + ", ".join(f"{k} {v}" for k, v in info.items() if v not in (None, "")), soft_wrap=True)
        console.print(f"  LLM server: {settings.url}; problems: {', '.join(f.name for f in folders)}; "
                      f"{runs} run(s) each", soft_wrap=True)
        clock = {"start": 0.0}
        import time as timing

        def say(text: str) -> None:
            elapsed = timing.monotonic() - clock["start"]
            console.print(f"  [dim]{int(elapsed // 60)}:{int(elapsed % 60):02d}[/dim] {text}", soft_wrap=True)
        for f, i, who in [(f, i, who) for f in folders for i in range(1, runs + 1) for who in chosen]:
            try:
                root = bench.make_tree(f, out / f"{f.name}-{who}-{i}")
            except bench.LeftOut as e:
                console.print(f"[yellow]left out: {e}[/yellow]")
                continue
            console.print(f"[bold]{f.name}[/bold] {who} run {i}: {root.path} ({len(root.examples)} examples, "
                          f"{len(root.holdout)} in the holdout)")
            clock["start"] = timing.monotonic()
            if who in ("kilo", bench.KILO_BARE, bench.KILO_TEMPLATE):
                try:
                    with console.status(f"Kilo on {f.name} (up to {minutes:g} minutes)"):
                        run = bench.kilo(root, settings, minutes, say=say, bare=who == bench.KILO_BARE,
                                         template=who == bench.KILO_TEMPLATE)
                except bench.LeftOut as e:
                    console.print(f"[red]{e}[/red]")
                    raise typer.Exit(2)
            elif who in ("claude-code", bench.CLAUDE_ASP):
                try:
                    with console.status(f"Claude Code on {f.name} (up to {minutes:g} minutes)"):
                        run = bench.claude_code(root, settings, minutes, say=say, asp=who == bench.CLAUDE_ASP)
                except bench.LeftOut as e:
                    console.print(f"[red]{e}[/red]")
                    raise typer.Exit(2)
            else:
                from tiger.display import Rich
                with Rich(console, quiet=True) as display:  # what the model does now, cleared each turn
                    session = session_for(model, display, turns)
                    run = bench.solve(root, session, sessions, minutes, say=say)
            run.problem, run.run = f.name, i
            bench.sessions_done(f"{f.name} {who} {i}")  # (Claude Code and Kilo: already when they stopped)
            bench.measure(run, root)
            done.append(run)
            colour = "green" if run.holdout_correct else "red"
            console.print(f"  [{colour}]holdout {run.holdout_passed}/{run.holdout_total}[/], examples {run.examples}, "
                          f"{run.status}, stopped: {run.stopped}, {run.seconds / 60:.1f} min, {run.llm_calls} LLM "
                          f"calls" + (f" [red]{run.error}[/red]" if run.error else ""), soft_wrap=True)
            with (out / "runs.jsonl").open("a") as file:
                file.write(json.dumps(asdict(run) | {"settings": info}) + "\n")
            (out / "summary.md").write_text(bench.summary(done, info))
    console.print(f"\n{out / 'summary.md'}")
    if done:
        console.print(Markdown(bench.summary(done, info)))


if __name__ == "__main__":
    app()
