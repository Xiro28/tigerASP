"""The folder of a problem: the only state of the agent. At every step the agent reads it again; every artifact is
saved in it.

    problem.md                  the problem
    instances/<name>.lp         the instances (facts); instances/<name>.expected: what one must give (UNSAT: none), if known
    .checker                    (bench) the benchmark folder whose checker judges the instances (any accepted answer set)
    analysis.json               the first choice: {"decompose": true/false, "why": ...}
    encodings/encoding_K.lp     the encodings, numbered from 1; encoding_K.json: its step, phase, state, strategy,
                                conversation
    runs/encoding_K.json        how encoding K ran on the instances (support/runner.py)
    failures.json               the attempts that ran with wrong results: [{"id": "F1", "encoding", "phase", "subtask", "text"}]
    votes/vote_K.json           the decisions by vote (core/vote.py)
    subtasks/decomposition.json the decomposition (output, reviews); subtasks/S1.json one per subtask; chosen.json
    notes/                      the agent's notes; notes/<where>.md the analysis (ANALYZE) of the direct encoding, the
                                final encoding or a subtask (S1.md)
    templates/S1.lp             the template of an implemented subtask; S1.tests.yaml its tests; S1.json its tests' results
                                and measurements
    conversations/NNN_step.json every conversation with the LLM, in order
    history.jsonl               the commands and actions, one json per line (the debugger shows them live)
    live.jsonl                  the progress events of the LLM (support/progress.py) while a command runs
    running.json                the command running now (pid, command, start); terminal.log its output
"""

import json
import threading
import time
from dataclasses import asdict
from pathlib import Path

import yaml

from support import progress
from core.decomposer import Decomposition, Subtask

INTERNAL = {"history.jsonl", "live.jsonl", "running.json", "terminal.log", "conversations"}  # not shown to the agent
INPUTS = {"problem.md", "instances"}  # the inputs: the agent never writes them
FRAMEWORK = {"encodings", "runs", "subtasks", "templates", "votes", "failures.json", "analysis.json"}  # written only by the framework
_lock = threading.Lock()


class Folder:
    """A problem folder."""

    def __init__(self, path: Path):
        self.path = Path(path).resolve()

    # ------------------------------------------------------------ inputs

    def problem(self) -> str:
        """The text of the problem."""
        return (self.path / "problem.md").read_text(encoding="utf-8")

    def instances(self) -> dict[str, str]:
        """The instances: name -> facts."""
        return {f.stem: f.read_text(encoding="utf-8") for f in sorted((self.path / "instances").glob("*.lp"))}

    def expected(self, name: str):
        """What instance name must give: the checker of the benchmark (a function of an answer set, .checker), its
        .expected text (UNSAT, or the atoms of the solution), else "" (any answer set)."""
        checker = self.path / ".checker"
        benchmark = Path(checker.read_text(encoding="utf-8").strip()) if checker.exists() else None
        if benchmark and (benchmark / "instances" / f"{name}.in").exists():
            from bench import Judge  # the checker of the contest, as the benchmark scores it
            return Judge(str(benchmark), name)
        file = self.path / "instances" / f"{name}.expected"
        return file.read_text(encoding="utf-8") if file.exists() else ""

    # ------------------------------------------------------------ encodings and runs

    def encodings(self) -> list[int]:
        """The numbers of the encodings written so far, in order."""
        return sorted(int(f.stem.split("_")[1]) for f in (self.path / "encodings").glob("encoding_*.lp"))

    def encoding(self, k: int) -> str:
        """The code of encoding k."""
        return (self.path / "encodings" / f"encoding_{k}.lp").read_text(encoding="utf-8")

    def encoding_info(self, k: int) -> dict:
        """What encoding k tried: its step, strategy, phase, conversation."""
        return self.read(f"encodings/encoding_{k}.json") or {}

    def add_encoding(self, code: str, info: dict) -> int:
        """Save a new encoding (the next number) with its info; its number."""
        with _lock:
            k = max(self.encodings(), default=0) + 1
            (self.path / "kept.json").unlink(missing_ok=True)  # a new encoding: the round ends with it, unless kept again
            self.write(f"encodings/encoding_{k}.lp", code.strip() + "\n")
            self.write_json(f"encodings/encoding_{k}.json", info | {"encoding": k, "time": round(time.time())})
        return k

    def run(self, k: int) -> dict | None:
        """How encoding k ran (None when it was never run)."""
        return self.read(f"runs/encoding_{k}.json")

    def save_run(self, k: int, result: dict, program: str = "") -> None:
        """Save how encoding k ran, and the program that ran (its templates expanded as they were then)."""
        self.write_json(f"runs/encoding_{k}.json", result)
        if program:
            self.write(f"runs/encoding_{k}.lp", program)

    def program(self, k: int) -> str | None:
        """The program encoding k ran as, its templates expanded (None when it never ran or did not expand)."""
        file = self.path / "runs" / f"encoding_{k}.lp"
        return file.read_text(encoding="utf-8") if file.exists() else None

    def keep(self, k: int) -> None:
        """Encoding k is the one the round ends with (kept.json)."""
        self.write_json("kept.json", {"encoding": k})

    def kept(self) -> int | None:
        """The encoding the round ends with: the one kept, else the last one (None when there is none)."""
        found = self.encodings()
        return (self.read("kept.json") or {}).get("encoding") or (found[-1] if found else None)

    # ------------------------------------------------------------ attempts, failures, votes

    def failures(self, phase: str | None = None, subtask: str | None = None) -> list[dict]:
        """The failures (attempts that ran with wrong results), of one phase and subtask when given."""
        found = self.read("failures.json") or []
        return [f for f in found if (phase is None or f["phase"] == phase) and (subtask is None or f.get("subtask") == subtask)]

    def add_failure(self, text: str, phase: str, encoding: int | None = None, subtask: str | None = None) -> dict:
        """Record a failed attempt: F<n>, with what it tried and what went wrong."""
        with _lock:
            found = self.read("failures.json") or []
            failure = {"id": f"F{len(found) + 1}", "phase": phase, "encoding": encoding, "subtask": subtask, "text": text}
            self.write_json("failures.json", found + [failure])
        self.event("failure", f"{failure['id']}{f' ({subtask})' if subtask else ''}: {text}", phase=phase, subtask=subtask)
        return failure

    def attempts_text(self, phase: str, subtask: str | None = None, since: int = 0) -> str:
        """The attempts done and the strategies that failed, as every new attempt is told: those after the first
        since ones (the failures since the last plan of the agent)."""
        found = self.failures(phase, subtask)
        if not found[since:]:
            return f"Attempts done: {len(found)}."
        lines = [f"- {f['id']}{' (' + f['subtask'] + ')' if f.get('subtask') and not subtask else ''}: {f['text']}" for f in found[since:]]
        return f"Attempts done: {len(found)}. List of failures{' since your last plan' if since else ''}:\n" + "\n".join(lines)

    def add_vote(self, vote: dict) -> int:
        """Save a decision by vote; its number."""
        with _lock:
            k = len(list((self.path / "votes").glob("vote_*.json"))) + 1
            self.write_json(f"votes/vote_{k}.json", vote | {"vote": k, "time": round(time.time())})
        return k

    # ------------------------------------------------------------ decomposition and templates

    def decomposition(self) -> Decomposition | None:
        """The decomposition (None when the problem was never decomposed)."""
        found = self.read("subtasks/decomposition.json")
        if found is None:
            return None
        subtasks = [Subtask(**self.read(f"subtasks/{sid}.json")) for sid in found["subtasks"]]
        return Decomposition(subtasks, found["output"], reviews=found.get("reviews", []), issues=found.get("issues", []))

    def save_decomposition(self, decomposition: Decomposition) -> None:
        """Save the decomposition: one json per subtask, and the list with the output predicates."""
        for s in decomposition.subtasks:
            self.save_subtask(s)
        self.write_json("subtasks/decomposition.json", {"output": decomposition.output, "reviews": decomposition.reviews,
                                                        "issues": decomposition.issues, "subtasks": [s.id for s in decomposition.subtasks]})

    def save_subtask(self, subtask: Subtask) -> None:
        """Save a subtask (its decomposer fields; its code goes into its template)."""
        fields = {k: v for k, v in asdict(subtask).items() if k not in ("code", "applied", "tests")}
        self.write_json(f"subtasks/{subtask.id}.json", fields | {"code": "", "applied": "", "tests": []})

    def templates(self) -> dict[str, str]:
        """The templates of the folder by name (tiger/S1 -> its text)."""
        return {f"tiger/{f.stem}": f.read_text(encoding="utf-8") for f in sorted((self.path / "templates").glob("S*.lp"))}

    def save_template(self, subtask: Subtask, text: str, report: dict) -> None:
        """Save the template of a subtask, with the results of its tests and its measurements."""
        self.write(f"templates/{subtask.id}.lp", text)
        self.write_json(f"templates/{subtask.id}.json", report)

    def save_tests(self, subtask: Subtask) -> None:
        """Save the tests of a subtask (templates/S1.tests.yaml)."""
        self.write(f"templates/{subtask.id}.tests.yaml", yaml.safe_dump(subtask.tests, sort_keys=False, allow_unicode=True))

    def tests(self, sid: str) -> list[dict] | None:
        """The tests of a subtask (None when it has none yet)."""
        file = self.path / "templates" / f"{sid}.tests.yaml"
        return yaml.safe_load(file.read_text(encoding="utf-8")) or [] if file.exists() else None

    # ------------------------------------------------------------ conversations and history

    def save_conversation(self, step: str, messages: list[dict]) -> str:
        """Save a conversation (conversations/NNN_step.json); its path in the folder."""
        with _lock:
            k = len(list((self.path / "conversations").glob("*.json"))) + 1
            path = f"conversations/{k:03d}_{step}.json"
            self.write_json(path, [{k: v for k, v in m.items()} for m in messages])
        return path

    def event(self, kind: str, text: str, echo: bool = True, **fields) -> None:
        """An action of the agent or of the framework, appended to history.jsonl, and sent as a progress event unless
        echo is false (the tool calls, which core/conversation.py sends already)."""
        fields = {k: v for k, v in fields.items() if v is not None}
        record = {"time": round(time.time(), 2), "kind": kind, "text": " ".join(str(text).split())[:2000]} | fields
        with _lock, (self.path / "history.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, default=str) + "\n")
        if echo:
            progress.step(kind, text, **fields)

    def listing(self) -> str:
        """The files of the folder as the agent sees them (internal files left out), with their size."""
        files = [f for f in sorted(self.path.rglob("*")) if f.is_file() and self.visible(f)]
        return "\n".join(f"{f.relative_to(self.path)} ({f.stat().st_size} bytes)" for f in files) or "(empty)"

    def visible(self, file: Path) -> bool:
        """Whether the agent sees a file: not hidden (.name), not internal."""
        parts = file.relative_to(self.path).parts
        return not any(p.startswith(".") for p in parts) and parts[0] not in INTERNAL

    # ------------------------------------------------------------ files

    def inside(self, relative: str) -> Path:
        """The path of a file of the folder (ValueError outside it)."""
        path = (self.path / relative).resolve()
        if not path.is_relative_to(self.path):
            raise ValueError(f"{relative} is outside the folder")
        return path

    def read(self, relative: str):
        """A json file of the folder (None when missing)."""
        path = self.path / relative
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None

    def write(self, relative: str, text: str) -> None:
        """Write a file of the folder (its folders made)."""
        path = self.inside(relative)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def write_json(self, relative: str, value) -> None:
        """Write a json file of the folder."""
        self.write(relative, json.dumps(value, indent=1, ensure_ascii=False, default=str))
