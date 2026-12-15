"""python run.py FOLDER COMMAND: a command of the agent of tigerASP v4 on the folder of a problem (core/folder.py).

    python run.py FOLDER solve                 a whole round, up to a final encoding (also wrong)
    python run.py FOLDER decompose             only the decomposition
    python run.py FOLDER code                  the final encoding: from the decomposition if any, else direct
    python run.py FOLDER run [--encoding-n=K]  the instances on encoding K (default the last one)

    --use 1,4,5        solve, code: from the decomposition, with these subtasks (numbers from 1 or ids) as templates,
                       no choice; the others are written in the final encoding (solve: no direct encoding first)

    --votes N          the votes on the plans (default 3)
    --workers FILE     the LLM servers and the strategy (workers.example.json); default: the LLM of the .env

The console (chat.py) runs these commands in the background."""

import argparse
import json
import logging
import os
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path

import httpx
from dotenv import load_dotenv

from support import progress, runner
from agent import Agent
from core import decomposition
from core.folder import Folder
from core.llm import LLM, ROOT
from core.vote import VOTES
from support import workers as workers_of

COMMANDS = ("solve", "decompose", "code", "run")
COMMON_OPTIONS = [  # shared with bench.py
    (("--model",), {"help": "model name, overrides MODEL_NAME"}),
    (("--env",), {"type": Path, "help": "settings file (default: tigerASP/.env, else agentic-asp-solver/.env)"}),
    (("--no-stream",), {"action": "store_true", "help": "Ollama answers in one piece (no progress events while it comes; LLM_STREAM=0)"}),
    (("--votes",), {"type": int, "default": VOTES, "help": f"how many times a decision by vote is asked (default {VOTES})"}),
    (("--workers",), {"type": Path, "help": "JSON file of the workers (LLM servers) and of the strategy (workers.example.json)"}),
]
OPTIONS = [
    (("folder",), {"type": Path, "help": "the folder of the problem (problem.md and the instances, instances/*.lp)"}),
    (("command",), {"choices": COMMANDS, "help": "what to do"}),
    (("--encoding-n",), {"type": int, "help": "run: the number of the encoding (default: the last one)"}),
    (("--use",), {"help": "solve, code: the subtasks of the decomposition to use, numbers from 1 or ids (1,4,5)"}),
] + COMMON_OPTIONS


def env_file() -> Path | None:
    """tigerASP/.env, else the .env of agentic-asp-solver (same LLM settings)."""
    return next((p for p in (ROOT / ".env", ROOT.parent / "agentic-asp-solver" / ".env") if p.exists()), None)


def parser_with(doc: str, options: list[tuple]) -> argparse.ArgumentParser:
    """A command-line parser with the script's docstring and options [(flags, settings)]."""
    parser = argparse.ArgumentParser(description=doc, formatter_class=argparse.RawDescriptionHelpFormatter)
    for flags, kwargs in options:
        parser.add_argument(*flags, **kwargs)
    return parser


def setup_logging(file: Path | None = None, threads: bool = True) -> None:
    """Log to the terminal (and to file, when given)."""
    where = " %(threadName)s" if threads else ""
    handlers = [logging.StreamHandler()] + ([logging.FileHandler(file, encoding="utf-8")] if file else [])
    logging.basicConfig(level=logging.INFO, format=f"%(asctime)s{where} %(levelname)s %(message)s", datefmt="%H:%M:%S", handlers=handlers)
    logging.getLogger("httpx").setLevel(logging.WARNING)


def setup(args: argparse.Namespace) -> tuple[LLM, workers_of.Workers]:
    """The settings of the command line: the .env, the LLM and the workers (the agent uses the first one)."""
    load_dotenv(args.env or env_file())
    if args.no_stream:
        os.environ["LLM_STREAM"] = "0"
    llm = LLM.from_env()
    llm.model = args.model or llm.model
    found = workers_of.load(args.workers, llm)
    ready(found)
    return found.llms[0], found


def ready(workers: workers_of.Workers) -> None:
    """Before a command: every LLM server answers and has its model, and the server of the template search has the
    embedder; else the command does not start and says what is missing. With no server named (PROVIDER_BASE_URL),
    the LLM is the local Ollama."""
    if not os.environ.get("PROVIDER_BASE_URL"):
        logging.getLogger("tigerasp").info("no PROVIDER_BASE_URL: the local Ollama at %s", workers.llms[0].base_url)
    problems = missing(workers)
    if problems:
        sys.exit("tigerASP cannot start:\n" + "\n".join(f"- {p}" for p in problems) +
                 "\nSet them in tigerASP/.env (see .env.example), or start the local Ollama (ollama serve) and pull the models.")


def missing(workers: workers_of.Workers) -> list[str]:
    """What the servers lack: a server that does not answer, a model it does not have (each server asked once)."""
    from core.template_search import Search
    problems, models = [], {}

    def has(url: str, headers: dict, model: str, what: str, variable: str, ollama: bool = True) -> None:
        if url not in models:
            models[url] = served(url, headers, ollama)
        if isinstance(models[url], str):
            problems.append(f"{what}: no server answers at {url} ({models[url]}); check {variable}")
        elif model not in models[url] and f"{model}:latest" not in models[url]:
            problems.append(f"{what}: the server at {url} has no model {model or '(none)'}; check {variable}")

    for llm in workers.llms:
        has(llm._url("", ""), llm._headers(), llm.model, "the LLM", "PROVIDER_BASE_URL, PROVIDER and MODEL_NAME", llm.provider == "ollama")
        search = Search([], llm)
        has(search.url, search.headers, search.model, "the embedder of the template search", "EMBED_URL and EMBED_MODEL")
    return list(dict.fromkeys(problems))


def served(url: str, headers: dict, ollama: bool) -> set[str] | str:
    """The models of a server (Ollama: /api/tags; OpenAI-compatible: /models), or why it does not answer."""
    try:
        response = httpx.get(url + ("/api/tags" if ollama else "/models"), headers=headers, timeout=10)
        response.raise_for_status()
        found = response.json()
    except (httpx.HTTPError, ValueError) as e:
        return str(e).splitlines()[0][:120] or type(e).__name__
    return {m.get("name") or m.get("model") for m in found.get("models", [])} if ollama else {m.get("id") for m in found.get("data", [])}


@contextmanager
def running(folder: Folder, command: str):
    """While a command runs: running.json says so (pid, command, start), the progress events of its lane go to
    live.jsonl, the thread is named after the folder (its lane)."""
    threading.current_thread().name = str(folder.path)
    folder.write_json("running.json", {"pid": os.getpid(), "command": command, "start": time.time()})
    handler = progress.to_file(folder.path / "live.jsonl", lane=str(folder.path))
    try:
        yield
    finally:
        progress.stop(handler)
        (folder.path / "running.json").unlink(missing_ok=True)


def execute(folder: Folder, command: str, llm: LLM, workers: workers_of.Workers, votes: int = VOTES, k: int | None = None,
            use: str | None = None) -> dict:
    """Run a command on a folder; what it gave: the final encoding and its run, the decomposition or the run.
    use: the subtasks given to solve and code (--use)."""
    agent = Agent(folder, llm, workers, votes, use=used(folder, command, use))
    with running(folder, command + (f" --encoding-n={k}" if k else "") + (f" --use={use}" if use is not None else "")):
        try:
            if command == "run":
                folder.event("command", f"run --encoding-n={k}" if k else "run")
                result = agent.run(k)
                return {"encoding": result["encoding"], "status": result["status"], "report": runner.report(result)}
            if command == "decompose":
                folder.event("command", "decompose")
                found = agent.decompose()
                return {"subtasks": [s.id for s in found.subtasks]}
            if command == "code":
                folder.event("command", "code" if agent.use is None else f"code --use={','.join(agent.use)}")
            k = agent.solve() if command == "solve" else agent.code()
        except Exception as e:
            folder.event("error", f"{command} stopped: {e!r}")
            raise
        finally:
            folder.event("end", f"{command} ended: {llm.calls} LLM calls, {llm.tokens} tokens, {llm.cached} from the cache")
    run = folder.run(k) if k else None
    return {"encoding": k, "status": run["status"] if run else "none", "report": runner.report(run) if run else "no encoding"}


def used(folder: Folder, command: str, use: str | None) -> list[str] | None:
    """The ids of the subtasks given by --use (None without it); it needs solve or code and a decomposition."""
    if use is None:
        return None
    if command not in ("solve", "code"):
        raise SystemExit(f"--use is for solve and code, not {command}")
    found = folder.decomposition()
    if found is None:
        raise SystemExit("--use: the problem has no decomposition yet (decompose first)")
    try:
        return decomposition.used(found, use)
    except ValueError as e:
        raise SystemExit(str(e)) from None


def main() -> None:
    """Entry point."""
    args = parser_with(__doc__, OPTIONS).parse_args()
    setup_logging(threads=False)
    llm, workers = setup(args)
    folder = Folder(args.folder)
    if not (folder.path / "problem.md").exists():
        raise SystemExit(f"{folder.path} has no problem.md")
    logging.info("%s on %s: model %s, %d workers (%s), %d votes", args.command, folder.path, llm.model, len(workers.llms), workers.strategy, args.votes)
    found = execute(folder, args.command, llm, workers, args.votes, args.encoding_n, args.use)
    print(json.dumps({k: v for k, v in found.items() if k != "report"}), found.get("report", ""), sep="\n", flush=True)


if __name__ == "__main__":
    main()
