"""python run.py FOLDER COMMAND: a command of the agent of tigerASP v4 on the folder of a problem (core/folder.py).

    python run.py FOLDER solve                 a whole round, up to a final encoding (also wrong)
    python run.py FOLDER decompose             only the decomposition
    python run.py FOLDER code                  the final encoding: from the decomposition if any, else direct
    python run.py FOLDER run [--encoding-n=K]  the instances on encoding K (default the last one)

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
    if not args.workers and not os.environ.get("PROVIDER_BASE_URL"):
        local_server(llm)
    found = workers_of.load(args.workers, llm)
    return found.llms[0], found


def local_server(llm: LLM) -> None:
    """With no server named (PROVIDER_BASE_URL), the local Ollama, when it answers; else the command stops and says
    how to name one."""
    try:
        httpx.get(llm._url("/api/tags", "/models"), timeout=3).raise_for_status()
    except httpx.HTTPError:
        sys.exit(f"no LLM server: PROVIDER_BASE_URL is not set and no Ollama answers at {llm.base_url}. Set it in "
                 f"tigerASP/.env (see .env.example), or start the local one (ollama serve).")
    logging.getLogger("tigerasp").info("no PROVIDER_BASE_URL: the local Ollama at %s", llm.base_url)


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


def execute(folder: Folder, command: str, llm: LLM, workers: workers_of.Workers, votes: int = VOTES, k: int | None = None) -> dict:
    """Run a command on a folder; what it gave: the final encoding and its run, the decomposition or the run."""
    agent = Agent(folder, llm, workers, votes)
    with running(folder, command + (f" --encoding-n={k}" if k else "")):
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
                folder.event("command", "code")
            k = agent.solve() if command == "solve" else agent.code()
        except Exception as e:
            folder.event("error", f"{command} stopped: {e!r}")
            raise
        finally:
            folder.event("end", f"{command} ended: {llm.calls} LLM calls, {llm.tokens} tokens, {llm.cached} from the cache")
    run = folder.run(k) if k else None
    return {"encoding": k, "status": run["status"] if run else "none", "report": runner.report(run) if run else "no encoding"}


def main() -> None:
    """Entry point."""
    args = parser_with(__doc__, OPTIONS).parse_args()
    setup_logging(threads=False)
    llm, workers = setup(args)
    folder = Folder(args.folder)
    if not (folder.path / "problem.md").exists():
        raise SystemExit(f"{folder.path} has no problem.md")
    logging.info("%s on %s: model %s, %d workers (%s), %d votes", args.command, folder.path, llm.model, len(workers.llms), workers.strategy, args.votes)
    found = execute(folder, args.command, llm, workers, args.votes, args.encoding_n)
    print(json.dumps({k: v for k, v in found.items() if k != "report"}), found.get("report", ""), sep="\n", flush=True)


if __name__ == "__main__":
    main()
