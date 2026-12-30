"""A node: the folder of a problem:

    problem.md          the text of the problem; front matter with its interface:
                            ---
                            input: [node/1, edge/2]
                            output: [cycle/2]
                            ---
    examples/NAME.in.lp         input facts
    examples/NAME.expect.yaml   what the solution must do on them (tiger/checks.py): sat, models, contains,
                                rejects, all, optimum, brave, cautious, never, timeout
    holdout/                the same, never shown to the agent: checked by `tiger check` and tiger bench, to see
                            whether a solution generalizes beyond the examples it was written for
    solution.lp         the current candidate encoding (optional); it may apply dumbo-asp's templates,
                        __apply_template__("@dumbo/...", ...)
    _tiger/             what tiger writes, apart from the solution:
        .trace/         tiger's working files:
            attempts/NNN/   every version of solution.lp, with its results (tiger/attempts.py)
            attempts.md     the log: one entry per attempt
            conversations/  the calls to tiger's tools and their answers (not in git)
"""

from dataclasses import dataclass
from functools import cached_property
from pathlib import Path

import yaml

PROBLEM = "problem.md"
TIGER = "_tiger"  # what tiger writes in a node's folder, apart from solution.lp
TRACE = f"{TIGER}/.trace"  # tiger's working files
SOLUTION = "solution.lp"
ATTEMPTS = f"{TRACE}/attempts.md"
ATTEMPT_FOLDER = f"{TRACE}/attempts"  # attempts/NNN/ (attempts.py)
CONVERSATIONS = f"{TRACE}/conversations"  # the calls to tiger's tools (out of git)
ACCEPTED = f"{TRACE}/accepted"  # NAME.lp: the output of an answer set the judge accepted for example NAME (checks.py)
EXAMPLES = "examples"
HOLDOUT = "holdout"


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
        return file.read_text() if file.exists() else None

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

def init(path: Path, title: str, inputs: list[str], outputs: list[str], text: str = "") -> Node:
    """A new node with a problem.md skeleton and an empty examples folder."""
    path.mkdir(parents=True, exist_ok=True)
    (path / EXAMPLES).mkdir(exist_ok=True)
    front = yaml.safe_dump({"input": inputs, "output": outputs}, default_flow_style=None, sort_keys=False)
    body = text or "Describe the problem here: what is given (input facts) and what must be computed (output atoms)."
    (path / PROBLEM).write_text(f"---\n{front}---\n# {title}\n\n{body.strip()}\n")
    return Node(path)
