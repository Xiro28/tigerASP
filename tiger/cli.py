"""tiger: work on an ASP problem one step at a time, decomposing it into subproblems (in sub/<name>) until each one
is easy to encode. See tiger/node.py for the layout of a problem folder.

    tiger --help        (installed by poetry install; or: python -m tiger --help)
"""

import difflib
import subprocess
import sys
from pathlib import Path
from typing import Annotated, Optional

import typer
from rich.console import Console, Group
from rich.markdown import Markdown
from rich.panel import Panel
from rich.syntax import Syntax
from rich.table import Table
from rich.tree import Tree

from tiger import attempts, checks, lint as linting, mutants, templates
from tiger.node import SUB, Node, init as init_node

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


def create(path: Path, inputs: str, outputs: str, title: str | None) -> None:
    if (path / "problem.md").exists():
        console.print(f"[red]{path} already has a problem.md[/red]")
        raise typer.Exit(1)
    node = init_node(path, title or path.name, signatures(inputs), signatures(outputs))
    where = f"subproblem {node.template_name}" if node.parent else "problem"
    console.print(f"[green]created[/green] {where} in {node.path}: edit problem.md, add examples/NAME.in.lp and NAME.expect.yaml")


@app.command()
def init(path: PathArg, inputs: InputOpt = "", outputs: OutputOpt = "", title: TitleOpt = None):
    """Create a problem folder: problem.md and examples/."""
    create(path, inputs, outputs, title)


@app.command()
def sub(path: PathArg, name: Annotated[str, typer.Argument(help="the name of the subproblem")],
        inputs: InputOpt = "", outputs: OutputOpt = "", title: TitleOpt = None):
    """Create a subproblem of PATH, in PATH/sub/NAME (applied by PATH as the template tiger/.../NAME)."""
    node_at(path)
    create(path / SUB / name, inputs, outputs, title)


@app.command()
def status(path: PathArg = Path("."),
           run: Annotated[bool, typer.Option(help="run the examples (off: only what is on disk)")] = True):
    """The tree of the problem: status of every node and examples passed."""
    node = node_at(path)

    def label(n: Node) -> str:
        outcomes = checks.check_all(n) if run and n.solution is not None else None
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
        asks = " [yellow]waits for a human (question.md)[/yellow]" if (n.path / "question.md").exists() else ""
        return f"[bold]{n.path.name}[/bold] [{STYLE.get(state, 'white')}]{state}[/]{passed}{tried}{asks}  {io}"

    def grow(tree: Tree, n: Node) -> None:
        for child in n.children:
            grow(tree.add(label(child)), child)

    tree = Tree(label(node))
    grow(tree, node)
    console.print(tree)


@app.command()
def show(path: PathArg = Path("."),
         expanded: Annotated[bool, typer.Option(help="show the solution with its templates expanded")] = False,
         last: Annotated[int, typer.Option(help="the entries of attempts.md shown (0: all)")] = 3):
    """The problem, its examples, its solution and the latest attempts."""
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
        parts.append(Panel(Syntax(code, "prolog", line_numbers=True, word_wrap=True), title=title))
    if node.children:
        parts.append("subproblems: " + ", ".join(c.path.name for c in node.children))
    if node.attempts:
        entries = ["## " + e for e in node.attempts.split("\n## ") if e.strip()]
        entries[0] = entries[0].removeprefix("## ")
        shown = entries[-last:] if last else entries
        title = "attempts.md" + (f", the last {len(shown)} of {len(entries)}" if len(shown) < len(entries) else "")
        parts.append(Panel(Markdown("\n\n".join(shown)), title=title))
    console.print(Group(*parts))


@app.command()
def check(path: PathArg = Path("."),
          recursive: Annotated[bool, typer.Option("--recursive", "-r", help="also every subproblem")] = False,
          timeout: Annotated[Optional[float], typer.Option(help="seconds per clingo call (default: the example's, else 20)")] = None,
          mutations: Annotated[bool, typer.Option(help="when all pass: the constraints no example tests (each removed in turn)")] = True):
    """Run the examples on the solution (quick, in a table). `test` runs the same checks with pytest."""
    node = node_at(path)
    failed = False
    for n in ([*node.descendants(), node] if recursive else [node]):
        failed |= print_issues(n)
        outcomes = checks.check_all(n, timeout)
        attempts.sync(n, outcomes)
        tried = f", {which(n)}" if which(n) else ""
        failed |= print_outcomes(outcomes, f"{n.template_name}: {summary(outcomes)}{tried}")
        if n.holdout:
            held = checks.check_all(n, timeout, holdout=True)
            failed |= print_outcomes(held, f"{n.template_name}: holdout {summary(held)} (never shown to the agent)")
        if mutations and outcomes and all(o.ok or o.status == "skip" for o in outcomes):
            for c in mutants.untested_cached(n):
                console.print(f"[yellow]warning[/] {n.template_name}: no example tests the constraint `{c}` "
                              "(the examples pass also without it)", soft_wrap=True)
    raise typer.Exit(1 if failed else 0)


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


@app.command()
def lint(path: PathArg = Path("."),
         recursive: Annotated[bool, typer.Option("--recursive", "-r", help="also every subproblem")] = False):
    """Mistakes no test points at: interface, examples, solution, subproblems."""
    node = node_at(path)
    errors = False
    nodes = [*node.descendants(), node] if recursive else [node]
    for n in nodes:
        errors |= print_issues(n)
    if not errors:
        console.print(f"[green]no errors[/green] in {len(nodes)} node{'s' if len(nodes) > 1 else ''}")
    raise typer.Exit(1 if errors else 0)


@app.command(context_settings={"allow_extra_args": True, "ignore_unknown_options": True})
def test(ctx: typer.Context, path: PathArg = Path(".")):
    """Run the examples with pytest (of PATH and its subproblems); extra options go to pytest."""
    node = node_at(path)
    for n in [*node.descendants(), node]:
        attempts.sync(n)
    command = [sys.executable, "-m", "pytest", "-p", "tiger.pytest_plugin", "-p", "no:cacheprovider",
               "--rootdir", str(path), str(path), *ctx.args]
    raise typer.Exit(subprocess.call(command))


@app.command("attempts")
def list_attempts(path: PathArg = Path(".")):
    """The attempts of a node: action, examples passed, which one is the solution."""
    node = node_at(path)
    now = attempts.sync(node)
    table = Table("#", "action", "from", "passed", "time", "reason / hint", title=f"{node.template_name}: attempts")
    for a in attempts.all_of(node):
        info = a.info
        mark = "[green]← solution[/green]" if now and a.number == now.number else ""
        colour = "green" if a.passed == a.total and a.total else "red"
        note = " ".join(a.reason.split())[:80] + (f" [dim](hint: {info['hint']})[/dim]" if info.get("hint") else "")
        table.add_row(f"{a.number} {mark}", info.get("action", ""), str(info.get("from") or ""),
                      f"[{colour}]{a.passed}/{a.total}[/]", str(info.get("time", "")).replace("T", " "), note)
    console.print(table)


@app.command()
def diff(path: PathArg,
         a: Annotated[int, typer.Argument(help="an attempt")],
         b: Annotated[Optional[int], typer.Argument(help="another attempt (default: the solution)")] = None):
    """The changes from attempt A to attempt B (or to solution.lp)."""
    node = node_at(path)
    try:
        old = attempts.get(node, a)
        new_code, new_name = (attempts.get(node, b).code, f"attempt {b}") if b is not None else (node.solution or "", "solution.lp")
    except KeyError as e:
        console.print(f"[red]{e.args[0]}[/red]")
        raise typer.Exit(1)
    lines = difflib.unified_diff(old.code.splitlines(), new_code.splitlines(), f"attempt {a}", new_name, lineterm="")
    text = "\n".join(lines)
    console.print(Syntax(text, "diff", word_wrap=True) if text else "[dim]no change[/dim]")


@app.command()
def restore(path: PathArg, number: Annotated[int, typer.Argument(help="the attempt")]):
    """Make attempt NUMBER the solution again."""
    node = node_at(path)
    try:
        attempt = attempts.restore(node, number)
    except KeyError as e:
        console.print(f"[red]{e.args[0]}[/red]")
        raise typer.Exit(1)
    console.print(f"[green]solution.lp[/green] is attempt {attempt.number} ({attempt.passed}/{attempt.total} passed when recorded)")


def transpiled(node: Node, show: bool) -> str:
    """The solution with its templates expanded; with show, #show for the output predicates only."""
    code = templates.expand(node)
    if show:
        code = "\n".join(line for line in code.splitlines() if not line.lstrip().startswith("#show")) + "\n"
        code += "".join(f"#show {s}.\n" for s in node.outputs) or "#show.\n"
    return code


ShowOpt = Annotated[bool, typer.Option(help="add #show for the output predicates (and drop the other #show)")]


@app.command()
def expand(path: PathArg = Path("."),
           output: Annotated[Optional[Path], typer.Option("--output", "-o", help="write it to this file")] = None,
           show: ShowOpt = False):
    """The solution with its templates expanded: plain ASP that clingo reads, e.g.
    `tiger expand PATH --show | clingo - instance.lp`. Highlighted on a terminal, plain when piped or written."""
    node = node_at(path)
    try:
        code = transpiled(node, show)
    except ValueError as e:
        console.print(f"[red]{e}[/red]")
        raise typer.Exit(1)
    if output is not None:
        output.write_text(code)
        console.print(f"[green]written[/green] {output}")
    elif sys.stdout.isatty():
        console.print(Syntax(code, "prolog", word_wrap=True))
    else:
        sys.stdout.write(code)


@app.command()
def transpile(path: PathArg = Path("."),
              output: Annotated[Optional[Path], typer.Option("--output", "-o", help="write it to this file")] = None,
              show: ShowOpt = False):
    """The same as expand."""
    expand(path, output, show)


@app.command("templates")
def list_templates(path: PathArg = Path("."),
                   search: Annotated[str, typer.Option(help="only those whose name or doc contains this")] = ""):
    """The templates a solution of PATH may apply: dumbo-asp's, the library's, its subproblems'; not the hidden ones
    (hide_templates in the root's problem.md, TIGER_HIDE_TEMPLATES)."""
    node = node_at(path)
    table = Table("template", "documentation")
    for name, doc in templates.available(node):
        if search.lower() in (name + doc).lower():
            table.add_row(name, doc)
    console.print(table)
    default = set(templates.hidden_by_default())
    hidden = [n for n in templates.all_names(node) if templates.is_hidden(node, n) and n not in default]
    if hidden:
        console.print(f"[dim]{len(hidden)} hidden: {', '.join(hidden)}[/dim]", soft_wrap=True)
    console.print(f"[dim]hidden in every tree: dumbo-asp's {', '.join(templates.HIDDEN_TOPICS)} (one rule each)[/dim]")


@app.command()
def template(path: PathArg = Path("."),
             alone: Annotated[bool, typer.Option("--alone", help="only this node's template, not those it applies")] = False):
    """Print the template a solved node gives to its parent, after the templates it applies (its subproblems',
    the library's): with dumbo-asp, all a program needs to apply it."""
    node = node_at(path)
    text = templates.template_of(node) if alone else templates.with_definitions(node)
    if sys.stdout.isatty():
        console.print(Syntax(text, "prolog", word_wrap=True))
    else:
        print(text, end="")


@app.command()
def promote(path: PathArg, name: Annotated[str, typer.Argument(help="its name in the library: lib/NAME")]):
    """Copy a node's template into the library of the tree, so that any node may apply it as lib/NAME."""
    node = node_at(path)
    if checks.status(node) != "solved":
        console.print("[yellow]warning: the node does not pass all its examples[/yellow]")
    console.print(f"[green]written[/green] {templates.promote(node, name)}")



# ---------------------------------------------------------------- the agent (LLM on Ollama: tiger/llm.py)
HintOpt = Annotated[str, typer.Option(help="advice for the model: what to do or to avoid")]
ModelOpt = Annotated[Optional[str], typer.Option(help="the model (default TIGER_MODEL, else MODEL_NAME)")]
FixesOpt = Annotated[int, typer.Option(help="fixes asked for a program that does not run (syntax, safety, templates)")]


def agent_for(model: str | None, fixes: int, status):
    from tiger.agent import Agent
    from tiger.llm import Ollama, Settings
    llm = Ollama(Settings.from_env(model))
    problem = llm.check()
    if problem:
        console.print(f"[red]{problem}[/red] (settings: tiger/llm.py)")
        raise typer.Exit(2)
    return Agent(llm, progress=lambda text: status.update(f"[cyan]{text}[/cyan]"), fixes=fixes)


def print_report(report, indent: str = "") -> None:
    title = f"{indent}[bold]{report.action}[/bold] {report.node.template_name}"
    console.print(title)
    if report.reason:
        console.print(f"{indent}  [dim]{' '.join(report.reason.split())}[/dim]", soft_wrap=True)
    for line in report.lines:
        console.print(f"{indent}  {line}", soft_wrap=True)
    for a in report.tried:
        colour = "green" if a.total and a.passed == a.total else "red"
        mark = " ← solution" if (now := attempts.current(report.node)) and now.number == a.number else ""
        console.print(f"{indent}  attempt {a.number} ({a.info['action']}): [{colour}]{a.passed}/{a.total} passed[/]{mark}")
        for o in a.outcomes:
            if not o.ok:
                console.print(f"{indent}    {o.text().splitlines()[0]}", soft_wrap=True)
    for child in report.created:
        console.print(f"{indent}  created {child.path}")
    if report.then is not None:
        print_report(report.then, indent + "  ")


def run_action(path: Path, action: str, hint: str, model: str | None, fixes: int) -> None:
    from tiger.llm import LLMError
    node = node_at(path)
    with console.status("starting") as status:
        agent = agent_for(model, fixes, status)
        try:
            report = getattr(agent, action)(node, hint)
        except (LLMError, ValueError) as e:
            console.print(f"[red]{action}: {e}[/red]")
            raise typer.Exit(1)
    print_report(report)


@app.command()
def step(path: PathArg = Path("."), hint: HintOpt = "", model: ModelOpt = None, fixes: FixesOpt = 2,
         steps: Annotated[int, typer.Option(help="how many steps, at most: it stops when the tree is solved, or a "
                                                 "node waits for a human")] = 30):
    """Steps until the tree is solved or a node asks a human: a subproblem not solved comes first; otherwise the
    agent chooses: solve, decompose, examples, or ask. A hint answers the question a node waits on."""
    from tiger.agent import Agent
    from tiger.llm import LLMError
    node = node_at(path)
    if hint and (waiting := Agent.waiting_in(node)):  # the answer to its question: it goes to that node
        Agent.answered(waiting, f"hint: {hint}")
        console.print(f"answered the question of {waiting.template_name} with the hint")
    failed = 0  # model calls failed in a row: one ends its step, the next steps go on; two in a row stop
    for i in range(steps):
        with console.status("starting") as spinner:
            agent = agent_for(model, fixes, spinner)
            try:
                report = agent.step(node, hint if i == 0 else "")
            except LLMError as e:
                failed += 1
                console.print(f"[red]step: {e}[/red]")
                if failed == 2 or i == steps - 1:
                    raise typer.Exit(1)
                continue
            except ValueError as e:
                console.print(f"[red]step: {e}[/red]")
                raise typer.Exit(1)
        failed = 0
        print_report(report)
        if waiting := Agent.waiting_in(node):
            console.print(f"\n[yellow]waiting for a human:[/yellow] {waiting.path / 'question.md'}\n")
            console.print((waiting.path / "question.md").read_text().split("## To answer")[0].strip(), soft_wrap=True)
            break
        if report.then is None:  # done
            break
    console.print()
    status(path, run=True)


@app.command()
def decide(path: PathArg = Path("."), hint: HintOpt = "", model: ModelOpt = None):
    """What step would do on the node, and why, without doing it."""
    from tiger.llm import LLMError
    node = node_at(path)
    with console.status("starting") as status:
        agent = agent_for(model, 0, status)
        try:
            d = agent.decide(node, hint)
        except LLMError as e:
            console.print(f"[red]decide: {e}[/red]")
            raise typer.Exit(1)
    console.print(f"[bold]{d.action}[/bold]{' ' + d.child if d.child else ''}  [dim]{' '.join(d.reason.split())}[/dim]",
                  soft_wrap=True)
    if d.hint:
        console.print(f"hint: {' '.join(d.hint.split())}", soft_wrap=True)


@app.command()
def encode(path: PathArg = Path("."), hint: HintOpt = "", model: ModelOpt = None, fixes: FixesOpt = 2):
    """The agent writes a solution from scratch (recorded as an attempt)."""
    run_action(path, "encode", hint, model, fixes)


@app.command()
def refine(path: PathArg = Path("."), hint: HintOpt = "", model: ModelOpt = None, fixes: FixesOpt = 2):
    """The agent changes the solution to pass the failing examples (recorded as an attempt)."""
    run_action(path, "refine", hint, model, fixes)


@app.command()
def compose(path: PathArg = Path("."), hint: HintOpt = "", model: ModelOpt = None, fixes: FixesOpt = 2):
    """The agent writes the solution by applying the templates of the subproblems (recorded as an attempt)."""
    run_action(path, "compose", hint, model, fixes)


@app.command()
def decompose(path: PathArg = Path("."), hint: HintOpt = "", model: ModelOpt = None, fixes: FixesOpt = 2):
    """The agent splits the problem into subproblems, sub/NAME, each with its examples."""
    run_action(path, "decompose", hint, model, fixes)


@app.command("examples")
def write_examples(path: PathArg = Path("."), hint: HintOpt = "", model: ModelOpt = None):
    """The agent writes new examples for the node."""
    run_action(path, "examples", hint, model, 0)


@app.command()
def ping(model: ModelOpt = None):
    """Check the LLM settings: the server answers and has the model."""
    from tiger.llm import Ollama, Settings
    settings = Settings.from_env(model)
    problem = Ollama(settings).check()
    if problem:
        console.print(f"[red]{problem}[/red]")
        raise typer.Exit(2)
    console.print(f"[green]ok[/green] {settings.model} on {settings.url} (think: {settings.think}, "
                  f"temperature {settings.temperature}, context {settings.num_ctx})")


if __name__ == "__main__":
    app()
