"""A review of the whole tree by fresh eyes: when the root passes its examples, one call of the model, with no tools,
sees every node (its text, interface, program and report) and proposes a few small inputs of the root where it
suspects that the parts do not fit (an interface that loses information, an output nobody reads, a reading that an
example invented), each with what the text says of it: an answer set or none.

tiger runs each on the root's solution, with no LLM; only those the solution disagrees with reach the session, as a
refusal of done (once), for it to decide by the text. The reviewer is not trusted: its cases are checked, and the
session may still decide that the reviewer misread the text.
"""

import json
import re
from dataclasses import dataclass

from tiger import asp, templates
from tiger.node import REPORT, Node
from tiger import state

CASES = 6  # inputs the reviewer may propose
TIMEOUT = 10.0  # seconds for the solution on each
NODE_CHARS = 2500  # of a node's text, and of its program, in the reviewer's view

SYSTEM = """You review an answer set program (ASP, clingo) written by an agent, part by part: each part is a node
with its own text, interface and program, and a part applies its subproblems as templates (`__apply_template__`,
with the mapping of their predicates). The program passes the examples it was tested on. Find where it is wrong
anyway, by the text of the whole problem: look at where the parts meet.
- An interface that loses information the text needs (an order, an index, a count), a subproblem's output that no
  part reads, an input a subproblem never receives, a condition of the text that no part says, a case of the text
  that no example has (an input predicate with no facts, a single item, a tie).
- For each suspicion, an input of the whole problem, as small as it can be (a few facts of the root's input
  predicates only), and whether the text gives it an answer set (sat true) or none (sat false), with the words of
  the text that decide it.
- Work out what the text says, not what the program does: tiger runs the program on your inputs.
Answer with a JSON list in a ```json fence, at most 6 items, nothing else:
[{"input": "facts.", "sat": true, "why": "the words of the text that decide it; the part you suspect"}]
An empty list if you suspect nothing."""


@dataclass
class Case:
    input: str
    sat: bool
    why: str

    def text(self, found: str) -> str:
        expected = "an answer set" if self.sat else "no answer set"
        return f"- on `{self.input}`: the text gives {expected}, the solution {found}\n  why: {self.why}"


def view(root: Node) -> str:
    """The whole tree as the reviewer sees it: each node in use, the root first."""
    parts, todo = [], [root]
    while todo:
        node = todo.pop(0)
        todo += [c for c in node.children if not state.unused(c)]
        report = node.path / REPORT
        parts.append("\n".join(x for x in (
            f"# {node.template_name}" + (" (the whole problem)" if node.parent is None else ""),
            f"interface: input {', '.join(node.inputs) or '(none)'}; output {', '.join(node.outputs) or '(none: a check)'}",
            "## Text", _cut(node.description, NODE_CHARS if node.parent else 3 * NODE_CHARS),
            "## Program", "```\n" + _cut(node.solution or "(none)", NODE_CHARS) + "\n```",
            ("## Its report\n" + _cut(report.read_text(), 800)) if report.is_file() else "") if x))
    return "\n\n".join(parts)


def _cut(text: str, chars: int) -> str:
    text = str(text or "").strip()
    return text if len(text) <= chars else text[:chars] + "\n... (cut)"


FENCED = re.compile(r"```(?:json)?\s*(\[.*?\])\s*```", re.S)


def cases(answer: str) -> list[Case]:
    """The cases of the reviewer's answer; what is not well formed is left out."""
    found = FENCED.search(answer or "")
    text = found.group(1) if found else (answer or "").strip()
    try:
        items = json.loads(text)
    except ValueError:
        start, end = text.find("["), text.rfind("]")
        try:
            items = json.loads(text[start:end + 1]) if 0 <= start < end else []
        except ValueError:
            return []
    result = []
    for item in items if isinstance(items, list) else []:
        if isinstance(item, dict) and isinstance(item.get("sat"), bool) and str(item.get("input", "")).strip():
            result.append(Case(str(item["input"]).strip(), item["sat"], str(item.get("why", "")).strip()))
    return result[:CASES]


def disagreements(root: Node, found: list[Case]) -> list[str]:
    """The cases the root's solution disagrees with, said for the session; a case with facts of predicates that
    are not inputs, or one that does not run in time, is left out."""
    try:
        program = templates.expand(root)
    except ValueError:
        return []
    inputs = {f"{n}/{a}" for n, a in map(asp.signature, root.inputs)}
    said = []
    for case in found:
        try:
            atoms = asp.parse_atoms(case.input)
        except Exception:
            continue
        if not atoms or any("{}/{}".format(*asp.signature_of_atom(a)) not in inputs for a in atoms):
            continue
        result = asp.solve(program + "\n" + case.input + "\n", 1, TIMEOUT)
        if result.status not in ("SAT", "UNSAT") or (result.status == "SAT") == case.sat:
            continue
        said.append(case.text("an answer set" if result.status == "SAT" else "none"))
    return said
