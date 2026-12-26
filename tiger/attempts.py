"""The attempts of a node: every piece of code that was tried on it, with its results.

    attempts/NNN/solution.lp        the code, exactly as it ran
    attempts/NNN/result.json        the outcome of every example (status, reason, atoms found and expected)
    attempts/NNN/info.md            front matter: action, model, conversation, time, passed, total; body: the
                                    reason given for it
    attempts.md                     one entry per attempt, written here: what it was, how it went

Every action that writes code records an attempt; so does a solution.lp edited by hand (action "manual"), the next
time a command looks at the node. solution.lp is the best attempt: a new attempt replaces it when it passes at least as
many examples as every earlier one (a solution written by hand stays, even when worse). `tiger attempts --restore` puts any attempt back as the
solution.
"""

import json
import os
from dataclasses import asdict, dataclass, fields
from datetime import datetime
from functools import cached_property
from pathlib import Path

import yaml

from tiger import checks, state
from tiger.node import ATTEMPT_FOLDER, Node

FOLDER = ATTEMPT_FOLDER


@dataclass
class Attempt:
    path: Path

    @property
    def number(self) -> int:
        return int(self.path.name)

    @cached_property
    def code(self) -> str:
        return (self.path / "solution.lp").read_text()

    @cached_property
    def info(self) -> dict:
        text = (self.path / "info.md").read_text()
        _, front, _ = text.split("---", 2)
        return yaml.safe_load(front) or {}

    @property
    def reason(self) -> str:
        return (self.path / "info.md").read_text().split("---", 2)[2].strip()

    @property
    def outcomes(self) -> list[checks.Outcome]:
        known = {f.name for f in fields(checks.Outcome)}
        return [checks.Outcome(**{k: v for k, v in o.items() if k in known}) for o in _read_result(self.path) or []]

    @property
    def passed(self) -> int:
        return int(self.info.get("passed", 0))

    @property
    def total(self) -> int:
        return int(self.info.get("total", 0))


def same(a: str, b: str) -> bool:
    """The same code, but for trailing spaces and blank lines."""
    def norm(text: str) -> list[str]:
        return [line.rstrip() for line in text.strip().splitlines()]
    return norm(a) == norm(b)


def all_of(node: Node) -> list[Attempt]:
    folder = node.path / FOLDER
    if not folder.is_dir():
        return []
    return [Attempt(d) for d in sorted(folder.iterdir()) if d.is_dir() and d.name.isdigit()]


def get(node: Node, number: int) -> Attempt:
    for a in all_of(node):
        if a.number == number:
            return a
    raise KeyError(f"{node.template_name} has no attempt {number}")


def score_of(node: Node, outcomes: list[checks.Outcome]) -> tuple[int, int]:
    """How good outcomes are: the human's examples passed first, then all the examples passed. An example the model
    wrote may be wrong, so it never outweighs one of the human's."""
    human = state.human(node)
    return sum(o.ok for o in outcomes if o.example in human), sum(o.ok for o in outcomes)


def score(node: Node, attempt: Attempt) -> tuple[int, int]:
    return score_of(node, attempt.outcomes)


def best(node: Node) -> Attempt | None:
    """The attempt with the best score (score_of: the human's examples first); the latest among equals."""
    return max(reversed(all_of(node)), key=lambda a: score(node, a), default=None)


def current(node: Node) -> Attempt | None:
    """The attempt whose code is solution.lp (the latest, when more than one), if any."""
    code = node.solution
    if code is None:
        return None
    return next((a for a in reversed(all_of(node)) if same(a.code, code)), None)


def record(node: Node, code: str, action: str, outcomes: list[checks.Outcome] | None = None, *, reason: str = "",
           model: str = "", conversation: str = "", replace: bool = False) -> Attempt:
    """A new attempt with code: checked (unless outcomes are given), saved, logged in attempts.md; it becomes the
    solution when no earlier attempt has a better score (the human's examples first, score_of), or always with
    replace (a decomposition: a new way to solve the node, which passes nothing until its subproblems are solved)."""
    if outcomes is None:
        outcomes = checks.check_all(node, code=code)
    earlier = best(node)
    folder = node.path / FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    number = max((a.number for a in all_of(node)), default=0) + 1
    while True:  # another tiger may be recording on the same node: the folder that is made first wins its number
        path = folder / f"{number:03d}"
        try:
            path.mkdir()
            break
        except FileExistsError:
            number += 1
    (path / "solution.lp").write_text(code if code.endswith("\n") else code + "\n")
    _write_result(path, outcomes)
    passed = sum(o.ok for o in outcomes)
    info = {"action": action, "model": model or None,
            "conversation": conversation or None,
            "time": datetime.now().isoformat(timespec="seconds"), "passed": passed, "total": len(outcomes)}
    info = {k: v for k, v in info.items() if v is not None}
    (path / "info.md").write_text(f"---\n{yaml.safe_dump(info, sort_keys=False)}---\n{reason.strip()}\n")
    attempt = Attempt(path)
    already = node.solution is not None and same(node.solution, code)  # a hand-written one: kept as it is
    replaces = replace or already or earlier is None or score_of(node, outcomes) >= score(node, earlier)
    if replaces:
        node.write_solution(code)
    node.log(_summary(attempt, outcomes, replaces))
    return attempt


def _write_result(path: Path, outcomes: list[checks.Outcome]) -> None:
    """Written aside, then renamed: a write cut short (Ctrl-C, two checks at once) never leaves a broken file."""
    aside = path / f".result.json.{os.getpid()}"
    aside.write_text(json.dumps([asdict(o) for o in outcomes], indent=1))
    os.replace(aside, path / "result.json")


def _read_result(path: Path) -> list | None:
    """The outcomes recorded, as JSON; None when there are none, or the file is broken (written again then)."""
    try:
        return json.loads((path / "result.json").read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return None


def _summary(attempt: Attempt, outcomes: list[checks.Outcome], solution: bool) -> str:
    info = attempt.info
    head = f"## Attempt {attempt.number}: {info['action']}"
    head += f", {info['passed']}/{info['total']} passed, {info['time'].replace('T', ' ')}"
    lines = [head + ("" if solution else ", not kept as the solution")]
    if attempt.reason:
        lines.append(attempt.reason)
    lines += [f"- {o.example}: {o.status}" + (f" ({o.reason})" if o.reason else "") for o in outcomes if not o.ok]
    return "\n".join(lines)


def sync(node: Node, outcomes: list[checks.Outcome] | None = None, action: str = "manual",
         reason: str = "solution.lp written outside tiger", model: str = "", conversation: str = "") -> Attempt | None:
    """Keep the attempts in step with solution.lp: a solution no attempt has is recorded (as a manual one, unless
    action says what wrote it: an MCP tool, with the client as model); the result of the current attempt is refreshed
    (the examples may have changed). Returns the current attempt."""
    code = node.solution
    if code is None:
        return None
    attempt = current(node)
    if attempt is None:
        return record(node, code, action, outcomes, reason=reason, model=model, conversation=conversation)
    outcomes = checks.check_all(node) if outcomes is None else outcomes
    if _read_result(attempt.path) != [asdict(o) for o in outcomes]:
        _write_result(attempt.path, outcomes)
        info = attempt.info | {"passed": sum(o.ok for o in outcomes), "total": len(outcomes)}
        (attempt.path / "info.md").write_text(f"---\n{yaml.safe_dump(info, sort_keys=False)}---\n{attempt.reason}\n")
        attempt = Attempt(attempt.path)
    return attempt


def restore(node: Node, number: int) -> Attempt:
    """Put attempt number back as solution.lp (a hand-written solution is first kept as an attempt)."""
    attempt = get(node, number)
    sync(node)
    node.write_solution(attempt.code)
    node.log(f"## Restored attempt {number} as the solution, {datetime.now().isoformat(timespec='seconds').replace('T', ' ')}")
    return attempt


def timeouts_only(node: Node) -> list[checks.Outcome]:
    """The failing examples of the best attempt, when it fails only by timeouts (else [])."""
    top = best(node)
    failing = [o for o in top.outcomes if not o.ok and o.status != checks.SKIP] if top is not None else []
    return failing if failing and all(o.status == checks.TIMEOUT for o in failing) else []


def summary(node: Node, at_most: int = 6) -> str:
    """The attempts on node, the latest at_most, one line each, and which is the best (the solution)."""
    found = all_of(node)
    if not found:
        return ""
    now = current(node)
    lines = []
    for a in found[-at_most:]:
        reason = " ".join(a.reason.split())[:160]
        lines.append(f"- attempt {a.number} ({a.info.get('action', '?')}): {a.passed} of {a.total} pass"
                     + (" (the solution, the best so far)" if now is not None and a.number == now.number else "")
                     + (f"; {reason}" if reason else ""))
    return (f"Attempts so far ({len(found)}" + (f", the latest {at_most}" if len(found) > at_most else "") + "):\n"
            + "\n".join(lines))
