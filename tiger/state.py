"""What tiger remembers about a node to choose its next step: state.json in the node's folder, written only by tiger.

    {
      "text_reviewed": true,              the examples were checked against the text, once, when it first passed all
      "reviewed": [3, 5],                 attempts whose untested constraints were looked at (done or examples)
      "declined_at": 4,                   decompose found no split worth making when the node had 4 attempts: not
                                          offered again until another attempt is made
      "extract_declined_at": 6,           the same, for extract
      "model_written": ["loop", "big"],   examples the model wrote at the root (a subproblem's are all the model's)
      "disputed": ["loop"],               examples kept against a solution that passed all the others
      "counterexamples": {"deg": ["from_parent_1"]}   examples a parent's failure gave to its subproblems
      "shared": {"name": "lib/deg", "attempt": 3}    the attempt put in the shared library (TIGER_LIBRARY)
      "accepted": 2,                      the attempt chosen as done although it fails only examples the model wrote
                                          and kept against it (it passes every example of the human)
      "splits_checked": {"8": "..."}      a split that did not replace the solution, compared with it again once its
                                          subproblems were solved (the key: their solutions then)
    }

attempts.md stays the log for a human: tiger writes there what it did, but never reads its own decisions back from it.
A node of an older tiger has no state.json: its state is read once from the headings of attempts.md (load).
"""

import json
import re
from dataclasses import asdict, dataclass, field

from tiger.node import Node

FILE = "state.json"

# the headings of attempts.md that older tigers read back as state: read once, when a node has no state.json
LEGACY_TEXT_REVIEWED = "## Examples checked against the text"
LEGACY_REVIEWED = re.compile(r"^## Reviewed attempt (\d+)", re.M)
LEGACY_DECLINED = "## Decomposition declined"
LEGACY_MODEL_WRITTEN = "## Examples written by the model: "
LEGACY_DISPUTED = re.compile(r"^## Example (\S+) kept against the solution", re.M)


@dataclass
class State:
    text_reviewed: bool = False
    reviewed: list[int] = field(default_factory=list)
    declined_at: int | None = None
    extract_declined_at: int | None = None  # the same, for extract
    model_written: list[str] = field(default_factory=list)
    disputed: list[str] = field(default_factory=list)
    counterexamples: dict[str, list[str]] = field(default_factory=dict)
    shared: dict = field(default_factory=dict)  # {"name": "lib/...", "attempt": N}: in the shared library
    accepted: int | None = None  # the attempt accepted (done) although it fails examples kept against it
    splits_checked: dict[str, str] = field(default_factory=dict)  # split attempt -> its subproblems, when compared


def load(node: Node) -> State:
    file = node.path / FILE
    if file.exists():
        data = json.loads(file.read_text())
        known = State.__dataclass_fields__
        return State(**{k: v for k, v in data.items() if k in known})
    return _legacy(node)


def save(node: Node, state: State) -> None:
    (node.path / FILE).write_text(json.dumps(asdict(state), indent=1) + "\n")


def update(node: Node, change) -> State:
    """Load, change (a function of the state, in place), save."""
    state = load(node)
    change(state)
    save(node, state)
    return state


def model_written(node: Node) -> set[str]:
    """The examples the model wrote: all of a subproblem's (its decomposition wrote them), and those it added at the
    root. They may be wrong; the others are the human's."""
    if node.parent is not None:
        return {e.name for e in node.examples}
    return set(load(node).model_written)


def human(node: Node) -> set[str]:
    """The examples a human gave (none in a subproblem): they count first."""
    return {e.name for e in node.examples} - model_written(node)


def _legacy(node: Node) -> State:
    """The state an older tiger kept in the headings of attempts.md."""
    from tiger import attempts  # attempts imports checks, which imports node: imported here, when needed

    log = node.attempts or ""
    state = State(text_reviewed=LEGACY_TEXT_REVIEWED in log,
                  reviewed=sorted({int(n) for n in LEGACY_REVIEWED.findall(log)}),
                  disputed=sorted(set(LEGACY_DISPUTED.findall(log))))
    at = log.rfind(LEGACY_DECLINED)
    if at >= 0 and log.find("## Attempt", at) < 0:  # no attempt after the decline
        state.declined_at = len(attempts.all_of(node))
    state.model_written = sorted({n.strip() for line in log.splitlines() if line.startswith(LEGACY_MODEL_WRITTEN)
                                  for n in line[len(LEGACY_MODEL_WRITTEN):].split(",") if n.strip()})
    return state
