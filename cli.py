"""tiger: the command line of tigerASP v4, an agent that writes ASP encodings for clingo from the text of a problem.

    tiger --help        (installed by poetry install; or: python cli.py --help)

The agent's commands on the folder of a problem (core/folder.py): solve, decompose, code, run. The benchmark: bench.
The console in the terminal: chat; the web page: debugger. To look and check, without the agent: ping (the LLM
servers), templates and template (the library), expand (an encoding as clingo reads it), status and show (a folder)."""

import json
import logging
import os
from pathlib import Path
from typing import Annotated, Optional

import httpx
import typer
from dotenv import load_dotenv
from rich.console import Console
from rich.markdown import Markdown
from rich.panel import Panel
from rich.syntax import Syntax
from rich.table import Table

from core.vote import VOTES

app = typer.Typer(no_args_is_help=True, add_completion=False, help=__doc__.split("\n\n")[0],
                  context_settings={"help_option_names": ["-h", "--help"]})
console = Console()

FolderArg = Annotated[Path, typer.Argument(help="the folder of a problem (problem.md and instances/*.lp)")]
ModelOpt = Annotated[Optional[str], typer.Option("--model", help="model name, overrides MODEL_NAME")]
EnvOpt = Annotated[Optional[Path], typer.Option("--env", help="settings file (default: tigerASP/.env, else agentic-asp-solver/.env)")]
StreamOpt = Annotated[bool, typer.Option("--no-stream", help="Ollama answers in one piece (no progress events while it comes; LLM_STREAM=0)")]
VotesOpt = Annotated[int, typer.Option("--votes", help="how many times a decision by vote is asked")]
WorkersOpt = Annotated[Optional[Path], typer.Option("--workers", help="JSON file of the workers (LLM servers) and of the strategy (workers.example.json)")]
UseOpt = Annotated[Optional[str], typer.Option("--use", help="from the decomposition, with these subtasks (numbers from 1 or ids: 1,4,5) as "
                                                             "templates, no choice; the others are written in the final encoding")]
EncodingOpt = Annotated[Optional[int], typer.Option("--encoding-n", "-k", help="the number of the encoding (default: the last one)")]


def options(model, env, no_stream, votes, workers):
    """The settings every command shares."""
    from run import Options
    return Options(model=model, env=env, no_stream=no_stream, votes=votes, workers=workers)


def folder_at(path: Path):
    """The folder of a problem; exits when it has no problem.md."""
    from core.folder import Folder
    if not (path / "problem.md").exists():
        console.print(f"[red]{path} has no problem.md[/red]")
        raise typer.Exit(1)
    return Folder(path)


def settings(env: Path | None = None) -> None:
    """Load the .env (tigerASP/.env, else agentic-asp-solver/.env), without overriding the environment."""
    from run import env_file
    load_dotenv(env or env_file())


# ---------------------------------------------------------------- the agent's commands


def command(name: str, path: Path, given, k: int | None = None, use: str | None = None) -> None:
    """A command of the agent on a folder; at its end one JSON line (what the console reads), then the report."""
    from run import execute, setup, setup_logging
    setup_logging(threads=False)
    llm, workers = setup(given)
    folder = folder_at(path)
    logging.info("%s on %s: model %s, %d workers (%s), %d votes", name, folder.path, llm.model, len(workers.llms),
                 workers.strategy, given.votes)
    found = execute(folder, name, llm, workers, given.votes, k, use)
    print(json.dumps({key: v for key, v in found.items() if key != "report"}), found.get("report", ""), sep="\n", flush=True)


@app.command()
def solve(path: FolderArg, use: UseOpt = None, model: ModelOpt = None, env: EnvOpt = None, no_stream: StreamOpt = False,
          votes: VotesOpt = VOTES, workers: WorkersOpt = None):
    """A whole round on the folder, up to a final encoding (also wrong)."""
    command("solve", path, options(model, env, no_stream, votes, workers), use=use)


@app.command()
def decompose(path: FolderArg, model: ModelOpt = None, env: EnvOpt = None, no_stream: StreamOpt = False,
              votes: VotesOpt = VOTES, workers: WorkersOpt = None):
    """Only the decomposition (subtasks/)."""
    command("decompose", path, options(model, env, no_stream, votes, workers))


@app.command()
def code(path: FolderArg, use: UseOpt = None, model: ModelOpt = None, env: EnvOpt = None, no_stream: StreamOpt = False,
         votes: VotesOpt = VOTES, workers: WorkersOpt = None):
    """The final encoding, once: from the decomposition if any, else direct."""
    command("code", path, options(model, env, no_stream, votes, workers), use=use)


@app.command()
def run(path: FolderArg, encoding_n: EncodingOpt = None, model: ModelOpt = None, env: EnvOpt = None,
        no_stream: StreamOpt = False, votes: VotesOpt = VOTES, workers: WorkersOpt = None):
    """The instances of the folder on an encoding."""
    command("run", path, options(model, env, no_stream, votes, workers), k=encoding_n)


@app.command()
def bench(problems: Annotated[str, typer.Option("--problems", "-p", help="comma-separated problems (default: all)")] = "",
          configs: Annotated[str, typer.Option("--configs", "-c", help="comma-separated configurations (default: all)")] = "",
          runs: Annotated[int, typer.Option("--runs", "-n", help="runs of each problem")] = 1,
          listed: Annotated[bool, typer.Option("--list", help="list problems and configurations and exit")] = False,
          label: Annotated[str, typer.Option(help="a name for this benchmark, added to its folder and to each run")] = "",
          model: ModelOpt = None, env: EnvOpt = None, no_stream: StreamOpt = False, votes: VotesOpt = VOTES,
          workers: WorkersOpt = None):
    """The agent on the benchmark problems; results in results/bench/<time>-<label>/."""
    import bench as benchmark
    benchmark.start(benchmark.Choice(problems, configs, runs, label, options(model, env, no_stream, votes, workers)), listed)


@app.command()
def chat(path: Annotated[Optional[Path], typer.Argument(help="the folder to start in (default: where it is launched)")] = None,
         model: ModelOpt = None, env: EnvOpt = None, no_stream: StreamOpt = False, votes: VotesOpt = VOTES,
         workers: WorkersOpt = None):
    """The console in the terminal: folders, the agent's commands in the background, what it does now."""
    import chat as console_app
    console_app.start(path, options(model, env, no_stream, votes, workers))


@app.command()
def debugger(host: Annotated[str, typer.Option(help="bind address")] = "0.0.0.0",
             port: Annotated[int, typer.Option(help="port")] = 8502):
    """The web page: every folder of the agent as a graph of what it did (login with WEB_TOKEN)."""
    import debugger as page
    page.serve(host, port)


# ---------------------------------------------------------------- looking and checking, without the agent


@app.command()
def ping(model: ModelOpt = None, env: EnvOpt = None, workers: WorkersOpt = None):
    """Check the LLM settings: every server answers and has its model, with what context and thinking; the embedder."""
    from core.llm import LLM
    from run import missing
    from support import workers as workers_of
    settings(env)
    llm = LLM.from_env()
    llm.model = model or llm.model
    found = workers_of.load(workers, llm)
    adaptive = os.environ.get("ADAPTIVE", "off") == "on"
    for one in found.llms:
        loaded, thinks = server_facts(one)
        context = f"{one.num_ctx} (NUM_CTX)" + (f", loaded with {loaded}" if loaded else ", not loaded now")
        console.print(f"[bold]{one.model}[/bold] on {one.base_url} ({one.provider}): think {one.think or 'unset'}"
                      f"{' (the model can think)' if thinks else ''}, ADAPTIVE {'on' if adaptive else 'off'}, temperature "
                      f"{one.temperature}, top_p {one.top_p}, top_k {one.top_k}, seed {one.seed}, context {context}, answer at "
                      f"most {one.max_tokens or 'unlimited'} tokens{' (not with ADAPTIVE)' if adaptive and one.max_tokens else ''}, "
                      f"timeout {one.timeout:g} s", soft_wrap=True)
    problems = missing(found)
    for p in problems:
        console.print(f"[red]{p}[/red]", soft_wrap=True)
    if problems:
        raise typer.Exit(2)
    console.print(f"[green]ok[/green]: {len(found.llms)} server(s) ({found.strategy}), the models and the embedder are there")


def server_facts(llm) -> tuple[int, bool]:
    """Of an Ollama server: the context the model is loaded with (0: not loaded), whether the model can think."""
    if llm.provider != "ollama":
        return 0, False
    url, headers = llm._url("", "").rstrip("/"), llm._headers()
    try:
        loaded = httpx.get(f"{url}/api/ps", headers=headers, timeout=10).json().get("models", [])
        shown = httpx.post(f"{url}/api/show", json={"model": llm.model}, headers=headers, timeout=10).json()
    except (httpx.HTTPError, ValueError):
        return 0, False
    context = next((m.get("context_length", 0) for m in loaded if m.get("name") in (llm.model, f"{llm.model}:latest")), 0)
    return context, "thinking" in (shown.get("capabilities") or [])


def library(path: Path | None):
    """The templates of the library, and the hidden ones (HIDE_TEMPLATES, the folder's .hide_templates)."""
    from agent import LIBRARY, SUPPLEMENTARY
    from core.library import hidden_patterns, is_hidden, load_libraries
    patterns = hidden_patterns(path)
    found = load_libraries(LIBRARY, SUPPLEMENTARY)
    return [t for t in found if not is_hidden(t.call, patterns)], [t for t in found if is_hidden(t.call, patterns)]


@app.command()
def templates(search: Annotated[str, typer.Option(help="the best matches for these keywords, as the agent's search_templates")] = "",
              path: Annotated[Optional[Path], typer.Option("--folder", help="a problem folder: also its hidden templates")] = None,
              env: EnvOpt = None):
    """The templates the agent may apply: dumbo-asp's (@dumbo/) and the supplementary ones (@lib/); not the hidden ones."""
    settings(env)
    shown, hidden = library(path)
    if search:
        from core.llm import LLM
        from core.template_search import Search
        try:
            shown = Search(shown, LLM.from_env()).closest(search)
        except httpx.HTTPError as e:
            console.print(f"[red]the embedder does not answer ({e}): check EMBED_URL and EMBED_MODEL[/red]")
            raise typer.Exit(2)
    table = Table("template", "description", box=None, show_header=False, pad_edge=False)
    for t in shown:
        table.add_row(f"[bold]{t.call}[/bold]", " ".join(t.description.split()))
    console.print(table)
    console.print(f"[dim]{len(shown)} shown" + (f"; hidden: {', '.join(t.call for t in hidden)}" if hidden else "") + "[/dim]",
                  soft_wrap=True)


@app.command()
def template(name: Annotated[str, typer.Argument(help='its name as applied: "@dumbo/..." or "@lib/..."')]):
    """A template of the library: what it does, the predicates it reads and defines, its tests, its code."""
    from core.template_search import catalogue
    shown, hidden = library(None)
    found = next((t for t in shown + hidden if name in (t.call, t.name)), None)
    if found is None:
        console.print(f"[red]there is no template {name} (tiger templates lists them)[/red]")
        raise typer.Exit(1)
    console.print(Panel(catalogue([found]).removeprefix("- "), title=found.call, title_align="left"))
    if found.source:
        console.print(f"[dim]from: {found.source}[/dim]")
    console.print(f"[dim]{len(found.tests)} tests; applied as __apply_template__(\"{found.call}\", (its_predicate, yours), ...).[/dim]")
    console.print(Syntax(found.code.rstrip(), "prolog", theme="ansi_dark", line_numbers=True))


def encoding_of(folder, k: int | None) -> int:
    """Encoding k of the folder, by default the one kept (else the last); exits when there is none."""
    found = folder.encodings()
    k = k or folder.kept()
    if k is None or k not in found:
        console.print(f"[red]there is no encoding {k or ''} in {folder.path}" + (f" (encodings 1..{found[-1]})" if found else "") + "[/red]")
        raise typer.Exit(1)
    return k


@app.command()
def expand(path: FolderArg, encoding_n: EncodingOpt = None,
           output: Annotated[Optional[Path], typer.Option("--output", "-o", help="write it to this file")] = None):
    """An encoding with its templates expanded: plain ASP that clingo reads (default: the encoding kept)."""
    from core.templater import expand as expanded
    folder = folder_at(path)
    k = encoding_of(folder, encoding_n)
    program, error, _ = expanded(folder.encoding(k), folder.templates())
    if error:
        console.print(f"[red]{error}[/red]")
        raise typer.Exit(1)
    if output:
        output.write_text(program, encoding="utf-8")
        console.print(f"encoding {k} expanded in {output}")
    else:
        print(program, end="")


STYLE = {"correct": "green", "wrong": "red", "error": "yellow", "none": "dim"}


@app.command()
def status(path: FolderArg = Path(".")):
    """A folder at a glance: the command running, every encoding and how it ran, the decomposition."""
    from core.templater import applied_templates
    folder = folder_at(path)
    running = folder.read("running.json")
    kept = folder.kept()
    console.print(f"[bold]{folder.path}[/bold]  {len(folder.instances())} instances"
                  + (f", [cyan]running: {running['command']}[/cyan]" if running else ""))
    table = Table("k", "phase", "step", "outcome", "right", "templates", "strategy")
    for k in folder.encodings():
        info, ran = folder.encoding_info(k), folder.run(k) or {}
        outcome = ran.get("status", "none")
        right = sum(not i.get("errors") for i in ran.get("instances", {}).values())
        table.add_row(f"{k}{' *' if k == kept else ''}", info.get("phase", ""), info.get("state", ""),
                      f"[{STYLE.get(outcome, '')}]{outcome}[/]", f"{right}/{len(ran.get('instances', {}))}" if ran.get("instances") else "-",
                      ", ".join(applied_templates(folder.encoding(k))), " ".join((info.get("strategy") or "").split())[:80])
    console.print(table if folder.encodings() else "[dim]no encoding yet[/dim]")
    found = folder.decomposition()
    if found:
        chosen = folder.read("subtasks/chosen.json") or []
        skipped = folder.read("subtasks/skipped.json") or {}
        subtasks = Table("subtask", "goal", "template", box=None)
        for s in found.subtasks:
            made = "yes" if s.id in folder.templates() else ("skipped: " + skipped[s.id] if s.id in skipped else
                                                             "chosen" if s.id in chosen else "-")
            subtasks.add_row(s.id, " ".join(s.goal.split())[:70], made)
        console.print("[bold]decomposition[/bold]", subtasks)
    console.print(f"[dim]* the encoding kept; {len(folder.failures())} failed attempts, "
                  f"{len(list((folder.path / 'votes').glob('vote_*.json')))} votes[/dim]")


@app.command()
def show(path: FolderArg = Path("."), encoding_n: EncodingOpt = None):
    """A folder in full: the problem, the instances, an encoding (default: the one kept) and how it ran."""
    from support import runner
    folder = folder_at(path)
    console.print(Panel(Markdown(folder.problem()), title="problem.md", title_align="left"))
    table = Table("instance", "facts", "expected", box=None)
    for name, facts in folder.instances().items():
        expected = folder.expected(name)
        table.add_row(name, str(len(facts.splitlines())) + " lines",
                      "checker" if callable(expected) else " ".join(str(expected).split())[:60] or "any answer set")
    console.print(table)
    if not folder.encodings():
        return console.print("[dim]no encoding yet[/dim]")
    k = encoding_of(folder, encoding_n)
    console.print(Panel(Syntax(folder.encoding(k).rstrip(), "prolog", theme="ansi_dark", line_numbers=True),
                        title=f"encodings/encoding_{k}.lp", title_align="left"))
    ran = folder.run(k)
    console.print(runner.report(ran) if ran else "[dim]not run[/dim]", soft_wrap=True)


if __name__ == "__main__":
    app()
