"""tiger: tools for an agent that writes an answer set program, and the benchmark of the agent.

    tiger mcp FOLDER        the tools, as an MCP server on stdio (Kilo starts it)
    tiger check FOLDER      solution.lp on every example
    tiger run FOLDER FILE INPUT     the answer sets of FILE on an example or on a file of facts
    tiger templates FOLDER [NAME] [--search WORDS]
    tiger bench             the experiment
"""
import json
import os
import time
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import Annotated, Optional

import typer
from rich.console import Console
from rich.markdown import Markdown

from tiger import checks, lint
from tiger.node import Node

app = typer.Typer(no_args_is_help=True, add_completion=False, help=__doc__.split("\n\n")[0])
console = Console()
PathArg = Annotated[Path, typer.Argument(help="the folder of a problem")]


def node_at(path: Path) -> Node:
    try:
        return Node(path)
    except FileNotFoundError as e:
        console.print(f"[red]{e}[/red]")
        raise typer.Exit(1)


def plain(text: str) -> None:
    console.print(text, markup=False, highlight=False, soft_wrap=True)


@app.command()
def mcp(path: PathArg = Path(".")):
    """The tools for the problem in PATH, as an MCP server on stdio (tiger/mcp_server.py)."""
    from tiger import mcp_server
    mcp_server.main(node_at(path).path)


@app.command()
def check(path: PathArg = Path("."),
          timeout: Annotated[Optional[float], typer.Option(help="seconds per clingo call (default: the example's)")] = None):
    """Run solution.lp on every example, and on the hidden instances where the folder has them."""
    node, failed = node_at(path), False
    for issue in lint.lint(node, holdout=True):
        plain(f"{issue.level}: {issue.where}: {issue.text}")
        failed |= issue.level == lint.ERROR
    for name, found in (("examples", checks.check_all(node, timeout)),
                        ("hidden", checks.check_all(node, timeout, holdout=True) if node.holdout else [])):
        if found or name == "examples":
            plain(f"{name}: {sum(o.ok for o in found)}/{len(found)}")
        for o in found:
            plain(f"- {o.text()}")
            failed |= not o.ok and o.status != checks.SKIP
    raise typer.Exit(1 if failed else 0)


@app.command()
def run(path: PathArg,
        program: Annotated[Path, typer.Argument(help="a file of ASP rules (they may apply templates)")],
        given: Annotated[str, typer.Argument(help="the name of an example, or a file of facts")],
        show: Annotated[str, typer.Option(help="the predicates to show, comma-separated (default: all but __x)")] = ""):
    """The first answer sets of PROGRAM on one input."""
    from tiger.running import predicates, run_program
    node = node_at(path)
    facts = Path(given).read_text() if Path(given).is_file() else given
    judged = program.resolve() == (node.path / "solution.lp").resolve()
    plain(run_program(node, program.read_text(), facts, predicates(show), judge=judged))


@app.command()
def templates(path: PathArg = Path("."),
              name: Annotated[str, typer.Argument(help='a template, "@dumbo/...": its documentation')] = "",
              search: Annotated[str, typer.Option(help="the best matches for these words")] = ""):
    """A template's documentation, or a search, as the agent gets them; with neither, the names."""
    from tiger import context, templates as known
    node = node_at(path)
    if name:
        plain(context.template_doc(node, name.strip().strip('"')))
    elif search:
        plain(context.find_templates(node, search))
    else:
        plain("\n".join(n for n in known.all_names(node) if not known.is_hidden(node, n)))


@app.command()
def bench(problems: Annotated[str, typer.Option("--problems", "-p", help="names, comma-separated (default: all)")] = "",
          runs: Annotated[int, typer.Option(help="runs of each problem")] = 1,
          minutes: Annotated[float, typer.Option(help="the time of a run")] = 20.0,
          agents: Annotated[str, typer.Option("--agent", help="kilo (with tiger), kilo-bare (clingo only)")] = "kilo",
          templates: Annotated[bool, typer.Option(help="kilo: with the library of templates")] = True,
          submit: Annotated[bool, typer.Option(help="the agent may submit on half of the hidden instances; the other "
                                                    "half scores (default: TIGER_SUBMIT)")] = False,
          isolated: Annotated[bool, typer.Option(help="the agent reads and writes in its own folder only (default: "
                                                      "TIGER_ISOLATED)")] = False,
          label: Annotated[str, typer.Option(help="added to the name of the results' folder")] = "",
          model: Annotated[Optional[str], typer.Option(help="default: TIGER_MODEL")] = None,
          problem_set: Annotated[Optional[Path], typer.Option("--set", help="a folder of problems")] = None):
    """Kilo on the benchmark problems. Results in results/tiger-bench/TIME-LABEL/: runs.jsonl, summary.md, and the
    folder of every run."""
    from tiger import bench as b, isolated as apart, submit as submissions, texts
    from tiger.settings import Settings
    folders = b.problems(problem_set.resolve() if problem_set else b.PROBLEMS)
    wanted = [p.strip() for p in problems.split(",") if p.strip()]
    if unknown := set(wanted) - {f.name for f in folders}:
        raise typer.BadParameter(f"unknown problems: {', '.join(sorted(unknown))}", param_hint="--problems")
    chosen = [a.strip() for a in agents.split(",") if a.strip()]
    if not chosen or set(chosen) - {"kilo", b.KILO_BARE}:
        raise typer.BadParameter(f"kilo or {b.KILO_BARE} (got {agents})", param_hint="--agent")
    env = {k: "1" for k, given in ((submissions.Submit.ON, submit), (apart.Isolated.ENV, isolated)) if given}
    if not templates:
        env[texts.Templates.ENV] = "off"
    out = b.RESULTS / (datetime.now().strftime("%Y%m%d-%H%M%S") + (f"-{label}" if label else ""))
    out.mkdir(parents=True)
    with b.environment(env):
        settings = Settings.from_env(model)
        info = {"model": settings.model, "provider": settings.provider, "minutes": minutes, "agents": ", ".join(chosen),
                "templates": texts.templates_on(), "submit": submissions.on(), "isolated": apart.on(),
                "output": os.environ.get(b.OUTPUT_ENV, b.OUTPUT)}
        plain(f"tiger bench -> {out}\n  " + ", ".join(f"{k} {v}" for k, v in info.items()) + f"\n  LLM server: "
              f"{settings.url}; problems: {', '.join(f.name for f in folders if not wanted or f.name in wanted)}")
        done, clock = [], [0.0]

        def say(text: str) -> None:
            elapsed = int(time.monotonic() - clock[0])
            plain(f"  {elapsed // 60}:{elapsed % 60:02d} {text}")

        for f, i, who in [(f, i, who) for f in folders if not wanted or f.name in wanted
                          for i in range(1, runs + 1) for who in chosen]:
            try:
                root = b.make_tree(f, out / f"{f.name}-{who}-{i}")
                plain(f"{f.name} {who} run {i}: {root.path} ({len(root.examples)} examples, {len(root.holdout)} hidden)")
                clock[0] = time.monotonic()
                done.append(result := b.kilo(root, settings, minutes, say=say, bare=who == b.KILO_BARE))
            except b.LeftOut as e:
                plain(f"left out: {e}")
                continue
            result.problem, result.run = f.name, i
            b.measure(result, root)
            plain(f"  hidden {result.holdout_passed}/{result.holdout_total}, examples {result.examples}, stopped: "
                  f"{result.stopped}, {result.seconds / 60:.1f} min, {result.submissions} submissions"
                  + (f", error: {result.error}" if result.error else ""))
            with (out / "runs.jsonl").open("a") as file:
                file.write(json.dumps(asdict(result) | {"settings": info}) + "\n")
            (out / "summary.md").write_text(b.summary(done, info))
    if done:
        console.print(Markdown(b.summary(done, info)))


if __name__ == "__main__":
    app()
