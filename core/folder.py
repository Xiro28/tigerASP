"""The folder of a problem: the only state of the agent.

    problem.md                  the problem
    instances/<name>.lp         the instances; <name>.expected: what one must give (UNSAT: none), if known;
                                <name>.possible: one valid output among many, if known
    .checker                    (bench) the folder whose checker judges the instances
    encodings/encoding_K.lp     the encodings, from 1; encoding_K.json: step, phase, state, strategy, conversation
    runs/encoding_K.json        how encoding K ran (support/runner.py)
    kept.json                   the best encoding so far: the one the round ends with
    failures.json               the failed attempts: [{"id": "F1", "encoding", "phase", "text"}]
    strategies/strategy_N.md    what attempt N did: how it ended, the strategy of its encoding, what it tried, its plan (session.py)
    portions/P<n>.json          the rules of an encoding that ground most, when its grounding took too long (core/portions.py)
    notes/                      the notes of the agent, which it writes and never reads again
    notes/direct.md             the plan of the encoding
    conversations/NNN_step.json every conversation with the LLM
    history.jsonl               the commands and actions
    live.jsonl                  the progress events of the LLM while a command runs
    running.json                the command running now; terminal.log its output"""

import json
import os
import threading
import time
from pathlib import Path

from support import progress

INTERNAL = {"history.jsonl", "live.jsonl", "running.json", "terminal.log", "conversations"}  # not shown to the agent
NOTES = {"notes", "notes.md"}  # the notes and the plan: the agent writes there and never reads them again
INPUTS = {"problem.md", "instances"}  # the inputs: the agent never writes them
FRAMEWORK = {"encodings", "runs", "portions", "strategies", "failures.json", "subtasks", "templates", "votes", "analysis.json"}  # written only
# by the framework (the last four: of older versions)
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
        """What an instance must give: the benchmark's checker (an instance with many answers), its .expected text
        (the one answer, or UNSAT), else "" (any answer set)."""
        checker = self.path / ".checker"
        benchmark = Path(checker.read_text(encoding="utf-8").strip()) if checker.exists() else None
        if benchmark:
            from bench import Judge  # the benchmark's checker, as the benchmark scores it
            if Judge.judges(benchmark, name):
                return Judge(str(benchmark), name)
        file = self.path / "instances" / f"{name}.expected"
        return file.read_text(encoding="utf-8") if file.exists() else ""

    def possible(self, name: str) -> str:
        """One valid output of an instance that has many, not always the best ("" when none is known)."""
        file = self.path / "instances" / f"{name}.possible"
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

    # ------------------------------------------------------------ attempts, failures, portions

    def failures(self, phase: str | None = None) -> list[dict]:
        """The failed attempts, of one phase when given."""
        found = self.read("failures.json") or []
        return [f for f in found if phase is None or f["phase"] == phase]

    def add_failure(self, text: str, phase: str, encoding: int | None = None) -> dict:
        """Record a failed attempt: F<n>, with what it tried and what went wrong."""
        with _lock:
            found = self.read("failures.json") or []
            failure = {"id": f"F{len(found) + 1}", "phase": phase, "encoding": encoding, "text": text}
            self.write_json("failures.json", found + [failure])
        self.event("failure", f"{failure['id']}: {text}", phase=phase)
        return failure

    def attempts_text(self, phase: str, since: int = 0) -> str:
        """The failed attempts and their strategies, as every new attempt is told: those after since ("" for none)."""
        found = self.failures(phase)
        if not found[since:]:
            return ""
        lines = [f"- {f['id']}: {f['text']}" for f in found[since:]]
        return f"Failed attempts{' since your last plan' if since else ''}:\n" + "\n".join(lines) + "\n"

    def portions(self) -> list[dict]:
        """The rules that ground most of the encodings too slow to ground, in order."""
        files = sorted((self.path / "portions").glob("P*.json"), key=lambda f: int(f.stem[1:]))
        return [json.loads(f.read_text(encoding="utf-8")) for f in files]

    def add_portion(self, portion: dict) -> None:
        """Save a portion (portions/<id>.json)."""
        self.write_json(f"portions/{portion['id']}.json", portion)

    def strategies(self) -> int:
        """The attempts that ended on this folder: each left its strategy."""
        return len(list((self.path / "strategies").glob("strategy_*.md")))

    def add_strategy(self, text: str) -> str:
        """Save what an attempt did (strategies/strategy_N.md); its path in the folder."""
        n = self.strategies() + 1
        self.write(path := f"strategies/strategy_{n}.md", f"# Attempt {n}\n\n{text}")
        return path

    # ------------------------------------------------------------ conversations and history

    def history(self) -> list[dict]:
        """The actions so far (history.jsonl)."""
        file = self.path / "history.jsonl"
        return [json.loads(line) for line in file.read_text(encoding="utf-8").splitlines() if line.strip()] if file.exists() else []

    def save_conversation(self, step: str, messages: list[dict]) -> str:
        """Save a conversation (conversations/NNN_step.json); its path in the folder."""
        with _lock:
            k = len(list((self.path / "conversations").glob("*.json"))) + 1
            path = f"conversations/{k:03d}_{step}.json"
            self.write_json(path, [{k: v for k, v in m.items()} for m in messages])
        return path

    def event(self, kind: str, text: str, echo: bool = True, **fields) -> None:
        """An action, appended to history.jsonl and sent as a progress event unless echo is false."""
        fields = {k: v for k, v in fields.items() if v is not None}
        record = {"time": round(time.time(), 2), "kind": kind, "text": " ".join(str(text).split())[:2000]} | fields
        with _lock, (self.path / "history.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, default=str) + "\n")
        if echo:
            progress.step(kind, text, **fields)

    def listing(self, described: dict[str, str] | None = None) -> str:
        """The files of the folder as the agent sees them now (internal files left out), with their size; described:
        what a file or a folder at the top holds, said once before its files (only for those there are)."""
        files = [f for f in sorted(self.path.rglob("*")) if f.is_file() and self.visible(f)]
        lines, said = [], set()
        for f in files:
            top, name = f.relative_to(self.path).parts[0], str(f.relative_to(self.path))
            if top != name and top in (described or {}) and top not in said:
                lines.append(f"{top}/: {described[top]}")
                said.add(top)
            about = f": {described[name]}" if name in (described or {}) else ""
            lines.append(f"{'  ' if top in said else ''}{name} ({f.stat().st_size} bytes){about}")
        return "\n".join(lines) or "(empty)"

    def visible(self, file: Path) -> bool:
        """Whether the agent sees a file: not hidden (.name), not internal, nor its notes (their text is in the
        conversation up to the plan, and the code steps have the plan in their first message)."""
        parts = file.relative_to(self.path).parts
        return not any(p.startswith(".") for p in parts) and parts[0] not in INTERNAL | NOTES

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
        """Write a file of the folder (its folders made), whole or not at all: a session may be killed at any moment."""
        path = self.inside(relative)
        path.parent.mkdir(parents=True, exist_ok=True)
        part = path.with_name(f".{path.name}.part")
        part.write_text(text, encoding="utf-8")
        os.replace(part, path)

    def write_json(self, relative: str, value) -> None:
        """Write a json file of the folder."""
        self.write(relative, json.dumps(value, indent=1, ensure_ascii=False, default=str))
