"""A node: the folder of a problem or of a subproblem. Every node has the same layout:

    problem.md          the text of the problem; front matter with its interface:
                            ---
                            input: [node/1, edge/2]
                            output: [cycle/2]
                            ---
    examples/NAME.in.lp         input facts
    examples/NAME.expect.yaml   what the solution must do on them (tiger/checks.py): sat, models, contains,
                                rejects, all, optimum, brave, cautious, never, timeout
    holdout/                the same, never shown to the agent: checked by `tiger check` and `tiger test`, to see
                            whether a solution generalizes beyond the examples it was written for
    solution.lp         the current candidate encoding (optional); it may apply the templates of its subproblems,
                        __apply_template__("@tiger/<name>", ...), the ones of dumbo-asp ("@dumbo/...") and of the library
    sub/<name>/         a subproblem, with the same layout (its own sub/ for its subproblems)
    _tiger/             what tiger writes, apart from the solution:
        question.md     a question of the agent for a human: the node waits until it is answered (tiger/tree.py)
        answer.md       the human's answers to the node's questions, read by its later sessions
        spec.md         the model's specification of the problem (tiger/spec.py)
        memory.md       at the root only: notes read by every session of the tree (tiger/memory.py)
        .trace/         tiger's working files:
            attempts/NNN/   every code tried, with its results (tiger/attempts.py); solution.lp is the best one
            attempts.md     the log: one entry per attempt, decomposition, new examples
            state.json      what tiger remembers about the node (tiger/state.py)
            conversations/  the LLM exchanges of the agent, the draft and the to-do list (not in git)
            oracle/         the independent encoding and the generator of compare (tiger/compare.py)
            brief.md        what the parent's session told the session that solves the node
            report.md       what the node's last session reported back to whoever applies it
    `tiger migrate PATH` moves the files of a tree written before _tiger/ into it.

The root of a tree is the node that is not inside the sub/ folder of another node. A node's template is named after
the names of the subproblems from the root: @tiger/<name>/<name>.
"""

import re
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path

import yaml

PROBLEM = "problem.md"
TIGER = "_tiger"  # what tiger writes in a node's folder, apart from solution.lp
TRACE = f"{TIGER}/.trace"  # tiger's working files
QUESTION = f"{TIGER}/question.md"  # what the agent asks a human; the node waits until it is answered (tree.py)
ANSWERS = f"{TIGER}/answer.md"  # the human's answers to the node's questions, read by its later sessions (tree.py)
SPEC = f"{TIGER}/spec.md"  # the model's specification of the problem (spec.py)
BRIEF = f"{TRACE}/brief.md"  # what the parent's session told the session that solves the node (decompose: brief)
REPORT = f"{TRACE}/report.md"  # what the node's last session reported back to whoever applies it (done: report)
SOLUTION = "solution.lp"
ATTEMPTS = f"{TRACE}/attempts.md"
ATTEMPT_FOLDER = f"{TRACE}/attempts"  # attempts/NNN/ (attempts.py)
STATE = f"{TRACE}/state.json"  # state.py
CONVERSATIONS = f"{TRACE}/conversations"  # the conversations, the draft and the to-do list (out of git)
ORACLE = f"{TRACE}/oracle"  # compare's encoding and generator (compare.py)
ACCEPTED = f"{TRACE}/accepted"  # NAME.lp: the output of an answer set the judge accepted for example NAME (checks.py)
MEMORY = f"{TIGER}/memory.md"  # at the root: notes for every session, the user's and the model's (memory.py)
OLD_LAYOUT = {"question.md": QUESTION, "answers.md": ANSWERS, "spec.md": SPEC, "brief.md": BRIEF,
              "report.md": REPORT, "attempts.md": ATTEMPTS, "attempts": ATTEMPT_FOLDER, "state.json": STATE,
              "conversations": CONVERSATIONS, "oracle": ORACLE, "memory.md": MEMORY}  # tiger migrate: old -> new
EXAMPLES = "examples"
HOLDOUT = "holdout"
SUB = "sub"  # subproblems: sub/<name>/, each one a node


@dataclass(frozen=True)
class Example:
    name: str
    input: Path  # NAME.in.lp
    expect: Path | None  # NAME.expect.yaml


class Node:
    def __init__(self, path: Path | str):
        self.path = Path(path).resolve()
        if not (self.path / PROBLEM).exists():
            raise FileNotFoundError(f"{self.path} has no {PROBLEM}")

    def __repr__(self) -> str:
        return f"Node({self.path})"

    def __eq__(self, other) -> bool:
        return isinstance(other, Node) and other.path == self.path

    def __hash__(self) -> int:
        return hash(self.path)

    # ---------------------------------------------------------------- problem.md
    @cached_property
    def _front(self) -> tuple[dict, str]:
        text = (self.path / PROBLEM).read_text()
        if text.startswith("---"):
            _, front, body = text.split("---", 2)
            return yaml.safe_load(front) or {}, body.lstrip()
        return {}, text

    @property
    def meta(self) -> dict:
        return self._front[0]

    @property
    def description(self) -> str:
        return self._front[1]

    @property
    def title(self) -> str:
        for line in self.description.splitlines():
            if line.startswith("#"):
                return line.lstrip("#").strip()
        return self.path.name

    @property
    def inputs(self) -> list[str]:
        return list(self.meta.get("input") or [])

    @property
    def outputs(self) -> list[str]:
        return list(self.meta.get("output") or [])

    # ---------------------------------------------------------------- files
    @property
    def solution(self) -> str | None:
        file = self.path / SOLUTION
        return current_names(file.read_text()) if file.exists() else None

    def place(self, relative: str) -> Path:
        """The path of one of tiger's files in the node (relative), its folder made: for writing."""
        path = self.path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        return path

    def write_solution(self, code: str) -> None:
        (self.path / SOLUTION).write_text(code if code.endswith("\n") else code + "\n")

    @property
    def attempts(self) -> str:
        file = self.path / ATTEMPTS
        return file.read_text() if file.exists() else ""

    def log(self, text: str) -> None:
        with self.place(ATTEMPTS).open("a") as f:
            f.write(text.rstrip() + "\n\n")

    @property
    def examples(self) -> list[Example]:
        return self._examples_in(EXAMPLES)

    @property
    def holdout(self) -> list[Example]:
        return self._examples_in(HOLDOUT)

    def _examples_in(self, name: str) -> list[Example]:
        folder = self.path / name
        found = []
        for file in sorted(folder.glob("*.in.lp")):
            name = file.name.removesuffix(".in.lp")
            expect = folder / f"{name}.expect.yaml"
            found.append(Example(name, file, expect if expect.exists() else None))
        return found

    # ---------------------------------------------------------------- the tree
    @property
    def parent(self) -> "Node | None":
        """The node whose sub/ folder holds this one."""
        if self.path.parent.name != SUB:
            return None
        up = self.path.parent.parent
        return Node(up) if (up / PROBLEM).exists() else None

    @property
    def root(self) -> "Node":
        node = self
        while (up := node.parent) is not None:
            node = up
        return node

    @property
    def children(self) -> list["Node"]:
        folder = self.path / SUB
        if not folder.is_dir():
            return []
        return [Node(d) for d in sorted(folder.iterdir()) if d.is_dir() and (d / PROBLEM).exists()]

    def descendants(self) -> list["Node"]:
        """Every node below this one, deepest first (the order their templates must be defined in)."""
        found = []
        for child in self.children:
            found += child.descendants() + [child]
        return found

    @property
    def template_name(self) -> str:
        """@tiger/<name>/<name>/...: the names of the subproblems from the root (sub/ left out); the root is @tiger.
        Every template name starts with @ (@dumbo/..., @tiger/...), so that none is written without it."""
        names = []
        node = self
        while (up := node.parent) is not None:
            names.append(node.path.name)
            node = up
        return "/".join([ROOT_TEMPLATE, *reversed(names)])


ROOT_TEMPLATE = "@tiger"  # the template name of a root; a subproblem's is @tiger/<name>/...
OLD_NAMES = re.compile(r'(__(?:apply_)?template__\(\s*")tiger(?=[/"])')  # "tiger/...": the names before @tiger


def node_of_conversation(file: Path) -> "Node":
    """The node a saved conversation (NODE/_tiger/.trace/conversations/NNN-....yaml) is of."""
    return Node(Path(file).resolve().parents[len(Path(CONVERSATIONS).parts)])


def migrate(path: Path, dry_run: bool = False) -> tuple[list[str], list[str]]:
    """Move the files tiger wrote at the top of each node under path (the layout before _tiger/) into _tiger/, as
    OLD_LAYOUT says: (what was moved, as "old -> new" relative to path; what was left, already there in both)."""
    path = Path(path)
    moved, left = [], []
    nodes = sorted(p.parent for p in path.rglob(PROBLEM) if TIGER not in p.relative_to(path).parts)
    for folder in nodes:
        for old, new in OLD_LAYOUT.items():
            source, target = folder / old, folder / new
            if not source.exists() or source.is_symlink() and not source.resolve().exists():
                continue
            if target.exists():
                left.append(str(source.relative_to(path)))
                continue
            moved.append(f"{source.relative_to(path)} -> {target.relative_to(path)}")
            if not dry_run:
                target.parent.mkdir(parents=True, exist_ok=True)
                source.rename(target)
    return moved, left


def current_names(code: str) -> str:
    """code with the template names of a tree written before they started with @ ("tiger/x") as they are now
    ("@tiger/x")."""
    return OLD_NAMES.sub(r"\1@tiger", code)


def init(path: Path, title: str, inputs: list[str], outputs: list[str], text: str = "") -> Node:
    """A new node with a problem.md skeleton and an empty examples folder."""
    path.mkdir(parents=True, exist_ok=True)
    (path / EXAMPLES).mkdir(exist_ok=True)
    front = yaml.safe_dump({"input": inputs, "output": outputs}, default_flow_style=None, sort_keys=False)
    body = text or "Describe the problem here: what is given (input facts) and what must be computed (output atoms)."
    (path / PROBLEM).write_text(f"---\n{front}---\n# {title}\n\n{body.strip()}\n")
    return Node(path)


def set_interface(node: Node, inputs: list[str], outputs: list[str]) -> None:
    """node's problem.md with this interface: its front matter rewritten (its other keys kept), its text as it is."""
    meta = dict(node.meta, input=list(inputs), output=list(outputs))
    front = yaml.safe_dump(meta, default_flow_style=None, sort_keys=False)
    (node.path / PROBLEM).write_text(f"---\n{front}---\n{node.description}")
