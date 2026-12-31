"""The attempts of a command on a folder (tiger solve FOLDER --minutes X --n-step Y): each is a session, a process of its
own that is killed, with the clingo it runs, once its minutes are up. A session has no memory of the ones before: what they
left is in the folder, and it starts by reading it (agent.py, ANALYZE). After each one, what it wrote last is run on the
instances, the best encoding is kept, and strategies/strategy_N.md says what it did."""

import atexit
import copy
import logging
import multiprocessing
import os
import signal
import threading
import time
from functools import partial

from agent import Agent, notes_of
from core import llm as llm_layer
from core.folder import Folder
from core.llm import LLM, env
from run import execute
from support import progress, runner

MINUTES = 60.0  # of an attempt, when neither --minutes nor TIME_LIMIT says it
LOOK_EVERY = 0.5  # seconds between two looks at the clock, while nothing comes from the session


def minutes_of(given: float | None) -> float:
    """The minutes of an attempt: those asked, else TIME_LIMIT; 0: no limit."""
    return float(env("TIME_LIMIT", str(MINUTES))) if given is None else given


def attempts(folder: Folder, command: str, llm: LLM, minutes: float | None = None, n: int = 1, heard=list) -> dict:
    """Up to n attempts of a command (solve, code), until one is right: the encoding kept, its run, the attempts made and the
    file of the strategy of the last one. heard: the notes of the user, asked before every turn (Agent.heard)."""
    minutes, made, file = minutes_of(minutes), 0, ""
    while made < n:
        made += 1
        folder.event("attempt", f"attempt {made} of {n}" + (f", {minutes:g} minutes" if minutes else ", no time limit"))
        first, start = max(folder.encodings(), default=0) + 1, time.time()
        trials = session(folder, command, llm, minutes, heard)
        seconds = time.time() - start
        if trials is not None:
            folder.event("decision", f"{minutes:g} minutes are up: the session is killed")
            Agent(folder, llm).close(trials)
        file = folder.add_strategy(strategy_text(folder, first, start, seconds, trials is not None))
        folder.event("step", f"the strategy of the attempt is written in {file}")
        if (folder.run(folder.kept() or 0) or {}).get("status") == "correct":
            break
    k = folder.kept()
    run = folder.run(k) if k else None
    return {"encoding": k, "status": run["status"] if run else "none", "attempts": made, "strategy": file,
            "report": runner.report(run) if run else "no encoding"}


# ---------------------------------------------------------------- the session, seen from outside


def session(folder: Folder, command: str, llm: LLM, minutes: float, heard=list) -> dict | None:
    """One session, in a process of its own. None when it ended by itself; when it was killed, its minutes up, the programs it
    had run with clingo (Agent.trials). Its events, log and usage come here as they are made."""
    context = multiprocessing.get_context("spawn")  # not fork: the caller has threads
    here, there = context.Pipe()
    mine = copy.copy(llm)
    mine.usage = []  # only what it adds comes back
    child = context.Process(target=_work, args=(str(folder.path), command, mine, there, llm_layer.STREAM_EVERY))
    child.start()
    there.close()  # or its end would not be seen
    at_exit = atexit.register(partial(kill, child))  # its own: a benchmark has many sessions at once
    until, trials, ended = time.time() + minutes * 60 if minutes else float("inf"), {}, False

    def take(message: tuple) -> None:
        nonlocal trials, ended
        kind, *found = message
        if kind == "event":
            text, step, lane, whole = found
            progress.again(text, step, lane, whole)
        elif kind == "log":
            name, level, text = found
            logging.getLogger(name).log(level, "%s", text)
        elif kind == "usage":
            record, llm.calls, llm.tokens = found
            llm.usage.append(record)
        elif kind == "trials":
            trials = found[0]
        elif kind == "ended":
            ended = True
        elif kind == "failed":
            raise RuntimeError(found[0])

    try:
        while not ended:
            left = until - time.time()
            if left <= 0:
                kill(child)
                _rest(here, take)
                return None if ended else trials
            if not here.poll(min(LOOK_EVERY, left)):
                continue
            try:
                message = here.recv()
            except (EOFError, OSError):
                raise RuntimeError("the session ended without a word (killed from outside?)") from None
            if message[0] == "heard":
                here.send(heard())  # it may raise, to stop
            else:
                take(message)
        return None
    finally:
        kill(child)
        atexit.unregister(at_exit)
        here.close()
        if not ended:  # it could not say so itself
            (folder.path / "running.json").unlink(missing_ok=True)
            folder.event("end", f"{command} stopped: {llm.calls} LLM calls, {llm.tokens} tokens")


def _rest(here, take) -> None:
    """What a killed session had sent and was not read yet."""
    try:
        while here.poll(0):
            message = here.recv()
            if message[0] != "heard":
                take(message)
    except (EOFError, OSError):
        pass


def kill(child) -> None:
    """Kill a session and the clingo it runs (they are one group of processes)."""
    if child.pid and child.exitcode is None:
        try:
            os.killpg(child.pid, signal.SIGKILL)
        except ProcessLookupError:  # its group is not made yet
            pass
        child.kill()
    child.join()


# ---------------------------------------------------------------- the session, from inside


class _Sent(list):
    """The usage of the LLM, each record sent as it is added."""

    def __init__(self, llm: LLM, send):
        super().__init__()
        self.llm, self.send = llm, send

    def append(self, record: dict) -> None:
        super().append(record)
        self.send("usage", record, self.llm.calls, self.llm.tokens)


class _Sender(logging.Handler):
    """The events and the log, sent to the process that shows them."""

    def __init__(self, send):
        super().__init__()
        self.send = send

    def emit(self, record: logging.LogRecord) -> None:
        if hasattr(record, "step"):
            self.send("event", record.getMessage(), record.step, record.lane, record.whole)
        else:
            self.send("log", record.name, record.levelno, record.getMessage())


def _work(path: str, command: str, llm: LLM, there, stream_every: float) -> None:
    """The process of a session: the command on the folder."""
    os.setsid()  # a group of its own: killed whole, with its clingo
    threading.Thread(target=_with_parent, daemon=True).start()
    guard = threading.Lock()

    def send(*message) -> None:
        with guard:
            there.send(message)

    def heard() -> list[str]:
        send("heard")
        return there.recv()

    llm_layer.STREAM_EVERY = stream_every
    llm.usage = _Sent(llm, send)
    sender = _Sender(send)
    progress.log.addHandler(sender)
    logging.basicConfig(level=logging.INFO, handlers=[sender])
    logging.getLogger("httpx").setLevel(logging.WARNING)
    try:
        execute(Folder(path), command, llm, heard=heard, trying=partial(send, "trials"))
        send("ended")
    except Exception as e:  # noqa: BLE001 - raised again by session()
        logging.getLogger("tigerasp").exception("the session failed")
        send("failed", repr(e))


def _with_parent() -> None:
    """A session does not outlive the process that started it, even when that one is killed."""
    multiprocessing.parent_process().join()
    os.killpg(0, signal.SIGKILL)


# ---------------------------------------------------------------- the strategy of an attempt


def strategy_text(folder: Folder, first: int, start: float, seconds: float, killed: bool) -> str:
    """What an attempt did, from what it left in the folder: first, its first encoding; start, when it began."""
    k, mine = folder.kept(), [i for i in folder.encodings() if i >= first]
    run = folder.run(k) if k else None
    right = (run or {}).get("status") == "correct"
    end = "right on the instances of the folder" if right else "its time was up" if killed else "it ended without a right encoding"
    lines = [f"- end: {end}, after {seconds / 60:.1f} minutes",
             f"- encoding kept: encodings/encoding_{k}.lp{'' if k in mine else ', of an earlier attempt'} ({runner.summary(run) if run else 'not run'})"
             if k else "- encoding kept: none, none was written",
             "", "## Strategy", (folder.encoding_info(k).get("strategy") if k else "") or "(none said)", "", "## What was tried"]
    found = [e for e in folder.history() if e["time"] >= start and e["kind"] == "step" and e["text"].startswith("diagnosis of encoding")]
    for i in mine:
        tried = folder.run(i)
        lines.append(f"- encoding {i}: {folder.encoding_info(i).get('strategy') or '-'} -> {runner.summary(tried) if tried else 'not run'}")
        lines += [f"  - {e['text']}" for e in found if e.get("encoding") == i]
    lines += [f"- {e['text']}" for e in found if e.get("encoding") not in mine] + ([] if mine else ["- no encoding was written"])
    plan = folder.path / notes_of("direct")
    fresh = plan.exists() and plan.stat().st_mtime >= start
    return "\n".join(lines + ["", "## Plan" + ("" if fresh else " (of an earlier attempt)"), plan.read_text(encoding="utf-8").strip()] if plan.exists()
                     else lines + ["", "## Plan", "none was written"]) + "\n"
