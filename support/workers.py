"""Workers: which LLM servers (GPU) to use and how to share the work, from a JSON file:

    {"strategy": "multi-problem",
     "workers": [{"url": "laia-1", "token": "$LAIA_API_KEY"}, {"url": "laia-3:0"}, {"url": "laia-3:1"}, {"url": "laia-3:2"}]}

strategy:
- multi-problem: as many problems at the same time as there are workers, each problem on one worker (bench.py);
- subtasks: one problem at a time; when it is decomposed, the templates of its subtasks are made on all the workers
  at the same time (core/decomposition.py implement).
url: an Ollama server (native API), as a URL or by its name in SERVERS; token: its key ("$NAME": the environment
variable NAME), none for a server without one. Without a file there is one worker: the LLM of the .env.
"""

import json
import os
import queue
import threading
from dataclasses import dataclass, field, replace
from pathlib import Path

from core.llm import LLM

STRATEGIES = ("multi-problem", "subtasks")
SERVERS = {"laia-1": "https://laia-1.alviano.net:11444/gpu-0",  # laia-1 gpu-0, the native Ollama API behind its proxy
           "laia-3:0": "http://127.0.0.1:11430", "laia-3:1": "http://127.0.0.1:11431", "laia-3:2": "http://127.0.0.1:11432"}


@dataclass
class Workers:
    """The LLM of each worker and the strategy."""

    llms: list[LLM] = field(default_factory=list)
    strategy: str = "multi-problem"

    def map(self, items: list, fn) -> list:
        """fn(item, llm) on every item, the workers taking them in turn (one item at a time each); the results in the
        order of the items (an item that fails gives its exception)."""
        pending: queue.Queue = queue.Queue()
        for pair in enumerate(items):
            pending.put(pair)
        results = [None] * len(items)
        threads = [threading.Thread(target=work, args=(llm, pending, fn, results), name=threading.current_thread().name)
                   for llm in self.llms[:max(1, len(items))]]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        return results


def work(llm: LLM, pending: queue.Queue, fn, results: list) -> None:
    """Take items until none is left, running fn(item, llm) on each."""
    while True:
        try:
            index, item = pending.get_nowait()
        except queue.Empty:
            return
        try:
            results[index] = fn(item, llm)
        except Exception as e:  # noqa: BLE001 - one failed item must not stop its worker
            results[index] = e


def load(file: Path | None, base: LLM) -> Workers:
    """The workers of a JSON file, each with the settings of base (model, reasoning, ...) on its own server; without a
    file, one worker with base."""
    if not file:
        return Workers([base])
    config = json.loads(Path(file).read_text(encoding="utf-8"))
    if config.get("strategy", "multi-problem") not in STRATEGIES:
        raise ValueError(f"strategy must be one of {', '.join(STRATEGIES)}, not {config.get('strategy')}")
    return Workers([llm_of(w, base) for w in config["workers"]], config.get("strategy", "multi-problem"))


def llm_of(worker: dict, base: LLM) -> LLM:
    """The LLM of one worker: base on the worker's Ollama server, with its token."""
    token = str(worker.get("token") or "")
    token = os.getenv(token[1:], "") if token.startswith("$") else token
    return replace(base, provider="ollama", base_url=SERVERS.get(worker["url"], worker["url"]), api_key=token or "ollama",
                   tokens=0, calls=0, cached=0)
