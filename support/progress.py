"""Progress events for the page and the console: step(kind, text, **fields) logs to "tigerasp.progress"; with
to_file() they go to a jsonl file, one json per line (time, who, kind, text, fields). An event never stops a run.

Kinds: component (a role starts or ends), activity (what a role does), llm (waiting, streaming, answered), tool (a
tool called), result (what it gave), score (an instance scored)."""

import contextvars
import json
import logging
import threading
import time
from pathlib import Path

log = logging.getLogger("tigerasp.progress")
log.propagate = False  # never in bench.log or log.txt
log.setLevel(logging.INFO)
TEXT = 400  # characters of the text of an event
_lane = contextvars.ContextVar("lane", default="")  # the run an event belongs to, also in a worker thread (bind())


def step(kind: str, text: str, **fields) -> None:
    """Send an event (dropped when no file listens)."""
    if log.handlers:
        lane = _lane.get() or threading.current_thread().name
        log.info(" ".join(str(text).split())[:TEXT], extra={"step": {"kind": kind, **fields}, "lane": lane})


def bind() -> None:
    """The events of the code run from here on, also in the threads of asyncio.to_thread (which copy the context),
    belong to the run of this thread."""
    _lane.set(_lane.get() or threading.current_thread().name)


class _Writer(logging.Handler):
    """Appends the events to a jsonl file (those of one lane only, when given)."""

    def __init__(self, file: Path, lane: str = ""):
        super().__init__()
        self.file, self.guard, self.lane = file, threading.Lock(), lane

    def emit(self, record: logging.LogRecord) -> None:
        if self.lane and getattr(record, "lane", "") != self.lane:
            return
        try:
            event = {"time": round(record.created, 2), "who": getattr(record, "lane", record.threadName), "text": record.getMessage()} | getattr(record, "step", {})
            with self.guard, self.file.open("a", encoding="utf-8") as f:
                f.write(json.dumps(event, default=str) + "\n")
        except Exception:  # noqa: BLE001 - an event never stops a run
            pass


def to_file(file: Path, lane: str = "") -> logging.Handler:
    """Write every event from now on to file (progress.jsonl; with lane, only the events of that run: the live.jsonl of a
    problem folder); the handler, to stop with stop()."""
    handler = _Writer(file, lane)
    log.addHandler(handler)
    return handler


def stop(handler: logging.Handler) -> None:
    """Stop writing the events of a handler of to_file()."""
    log.removeHandler(handler)


def since(start: float) -> float:
    """Seconds from start, rounded."""
    return round(time.time() - start, 1)
