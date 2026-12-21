"""What tiger remembers about a node: state.json in the node's folder, written only by tiger.

    {
      "reviewed": [3, 5],                 attempts whose untested constraints the model saw before calling done
      "model_written": ["loop", "big"],   examples the model wrote at the root (a subproblem's are all the model's)
      "disputed": ["loop"],               examples kept against a solution that passed all the others
      "counterexamples": {"deg": ["from_parent_1"]}   examples a parent's failure gave to its subproblems
      "derived": ["parent_example"]      a subproblem's examples taken from its parent's examples (no LLM): they
                                          count first, as the human's do at the root
      "contested": ["two_loops"]         examples the model wrote that the program passes and the independent
                                          encoding fails: they may be written again (the program may fit a wrong one)
      "shared": {"name": "lib/deg", "attempt": 3}    the attempt put in the shared library (TIGER_LIBRARY)
      "accepted": 2,                      the attempt chosen as done although it fails only examples the model wrote
                                          and kept against it (it passes every example of the human)
      "splits_checked": {"8": "..."}      a split that did not replace the solution, compared with it again once its
                                          subproblems were solved (the key: their solutions then)
      "twice": ["a line reads as its clue"]   the logic needed more than once, as the node's plan said it
      "plan": {"parts": [...], "twice": [...], "reason": "...", "split": false, "stepwise": true, "step": 1,
               "session": "001-session.yaml", "kind": "planning", "kind_refused": true, "set_aside": ""}
                                          the node's plan as it was accepted: its parts (Workbench steps), the step
                                          open now (len(parts): all written), the kind of problem it was planned
                                          for; set_aside says why a later round no longer follows it. A later session
                                          goes on from the step reached; the screen shows it (the plan panel)
      "unused": ["empty_line_check"]      subproblems set aside: when the node was done, neither its solution nor a
                                          split kept aside applied them (tiger/tree.py: set_aside)
    }

attempts.md stays the log for a human: tiger writes there what it did, but never reads its own decisions back from it.
A node with no state.json has the empty state. Keys that tiger no longer uses are ignored.
"""

import json
from dataclasses import asdict, dataclass, field

from tiger.node import STATE, Node

FILE = STATE


@dataclass
class State:
    reviewed: list[int] = field(default_factory=list)
    model_written: list[str] = field(default_factory=list)
    disputed: list[str] = field(default_factory=list)
    counterexamples: dict[str, list[str]] = field(default_factory=dict)
    shared: dict = field(default_factory=dict)  # {"name": "lib/...", "attempt": N}: in the shared library
    accepted: int | None = None  # the attempt accepted (done) although it fails examples kept against it
    splits_checked: dict[str, str] = field(default_factory=dict)  # split attempt -> its subproblems, when compared
    unused: list[str] = field(default_factory=list)  # subproblems set aside at done: not applied (tree.set_aside)
    twice: list[str] = field(default_factory=list)  # the logic needed more than once, as the node's plan said it
    derived: list[str] = field(default_factory=list)  # a subproblem's examples taken from its parent's (trusted)
    contested: list[str] = field(default_factory=list)  # the model's examples the independent encoding fails
    plan: dict = field(default_factory=dict)  # the node's plan, the step reached, or why it was set aside


def load(node: Node) -> State:
    file = node.path / FILE
    if file.exists():
        data = json.loads(file.read_text())
        known = State.__dataclass_fields__
        return State(**{k: v for k, v in data.items() if k in known})
    return State()


def save(node: Node, state: State) -> None:
    node.place(FILE).write_text(json.dumps(asdict(state), indent=1) + "\n")


def update(node: Node, change) -> State:
    """Load, change (a function of the state, in place), save."""
    state = load(node)
    change(state)
    save(node, state)
    return state


def model_written(node: Node) -> set[str]:
    """The examples the model wrote: those of a subproblem not taken from its parent's examples (derived), and those
    it added at the root. They may be wrong; the others are the human's (at the root) or derived (in a subproblem)."""
    if node.parent is not None:
        return {e.name for e in node.examples} - set(load(node).derived)
    return set(load(node).model_written)


def human(node: Node) -> set[str]:
    """The examples that count first: at the root, those a human gave; in a subproblem, those taken from its
    parent's examples by tiger (derived, no LLM)."""
    return {e.name for e in node.examples} - model_written(node)


def trusted_words(node: Node) -> str:
    """How the examples of human() are said to the model, after "example" ("every example of the human")."""
    return "of the human" if node.parent is None else "taken from the parent's examples"


def unused(node: Node) -> bool:
    """Whether node is a subproblem set aside: its parent's done found it not applied, and the parent's solution does
    not apply it now (an attempt restored that applies it takes it back)."""
    parent = node.parent
    if parent is None or node.path.name not in load(parent).unused:
        return False
    from tiger.templates import CALLED
    return node.template_name not in CALLED.findall(parent.solution or "")


def aside(node: Node) -> bool:
    """Whether node, or a subproblem it is inside, is set aside."""
    while node.parent is not None:
        if unused(node):
            return True
        node = node.parent
    return False
