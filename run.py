"""The commands of the agent on the folder of a problem (core/folder.py): solve, code, run. The command line
(cli.py: tiger solve FOLDER, ...) calls execute()."""

import logging
import os
import sys
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import httpx
from dotenv import load_dotenv

from support import progress, runner
from agent import Agent
from core.folder import Folder
from core.llm import LLM, ROOT
from support import workers as workers_of

@dataclass
class Options:
    """The settings every command shares (tiger COMMAND --help)."""
    model: str | None = None  # overrides MODEL_NAME
    env: Path | None = None  # the settings file (default: env_file())
    no_stream: bool = False  # the server answers in one piece (LLM_STREAM=0)
    workers: Path | None = None  # JSON file of the workers (LLM servers) and the strategy (workers.example.json)


def env_file() -> Path | None:
    """tigerASP/.env, else the .env of agentic-asp-solver (same LLM settings)."""
    return next((p for p in (ROOT / ".env", ROOT.parent / "agentic-asp-solver" / ".env") if p.exists()), None)


def load_settings(env: Path | None = None) -> None:
    """Load the settings file (env, else env_file()), without overriding the environment. The .env of agentic-asp-solver gives
    no MODEL_NAME and no TEMPERATURE: its own are not tigerASP's, which keeps its default model and the sampling of the model's family
    (core/llm.py) unless its .env or the environment says them."""
    file = env or env_file()
    not_shared = [k for k in ("MODEL_NAME", "TEMPERATURE") if k not in os.environ]
    load_dotenv(file)
    if not env and file and file.parent != ROOT:
        for name in not_shared:
            os.environ.pop(name, None)


def setup_logging(file: Path | None = None, threads: bool = True, terminal: bool = True) -> None:
    """Log to the terminal (unless the screen has it) and to file, when given."""
    where = " %(threadName)s" if threads else ""
    handlers = ([logging.StreamHandler()] if terminal else []) + ([logging.FileHandler(file, encoding="utf-8")] if file else [])
    logging.basicConfig(level=logging.INFO, format=f"%(asctime)s{where} %(levelname)s %(message)s", datefmt="%H:%M:%S", handlers=handlers)
    logging.getLogger("httpx").setLevel(logging.WARNING)


def setup(options: Options) -> tuple[LLM, workers_of.Workers]:
    """The settings of the command line: the .env, the LLM and the workers (the agent uses the first one)."""
    load_settings(options.env)
    if options.no_stream:
        os.environ["LLM_STREAM"] = "0"
    llm = LLM.from_env()
    llm.model = options.model or llm.model
    found = workers_of.load(options.workers, llm)
    ready(found)
    for one in found.llms:
        one.find_reasoning()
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


def execute(folder: Folder, command: str, llm: LLM, k: int | None = None, heard=None, trying=None) -> dict:
    """Run a command on a folder; what it gave: the encoding and its run. heard: the notes of the user, asked before every
    turn (Agent.heard); trying: told the programs run with clingo (Agent.trying). solve and code run in a session with its time
    (session.py)."""
    agent = Agent(folder, llm)
    agent.heard, agent.trying = heard or agent.heard, trying or agent.trying
    with running(folder, command + (f" --encoding-n={k}" if k else "")):
        try:
            if command == "run":
                folder.event("command", f"run --encoding-n={k}" if k else "run")
                result = agent.run(k)
                return {"encoding": result["encoding"], "status": result["status"], "report": runner.report(result)}
            if command == "code":
                folder.event("command", "code")
            k = agent.solve() if command == "solve" else agent.code()
        except Exception as e:
            folder.event("error", f"{command} stopped: {e!r}")
            raise
        finally:
            folder.event("end", f"{command} ended: {llm.calls} LLM calls, {llm.tokens} tokens")
    run = folder.run(k) if k else None
    return {"encoding": k, "status": run["status"] if run else "none", "report": runner.report(run) if run else "no encoding"}
