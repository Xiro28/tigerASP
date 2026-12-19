"""A block of a node's draft handed to a subagent (the delegate tool), while the node's session goes on with the block
in place.

- The block is rules of the draft, as they are written there. Its interface is inferred, not written: the predicates
  it defines that the rest of the draft reads (or that the node outputs) are its output; those it reads and does not
  define are its input; the others stay private (a template call renames them).
- The subproblem starts from the block's rules (its first attempt) and from regression examples: on each example the
  draft passes, the block's input and output in an answer set of the draft. Those pass by construction: what the
  block gets wrong comes from the parent's failures, given in the subproblem's text, and from the examples its
  session writes.
- The block is replaced with the call of the subproblem's template only when the draft with the call passes at
  least as many examples as the draft with the block (swap)."""

import re
from dataclasses import dataclass, field

from tiger import asp, checks, lint, templates
from tiger.examples import _signature
from tiger.node import Node

MAX_INTERFACE = 8  # predicates in a block's input and output together: more, and the block is tangled with the rest
REGRESSIONS = 6  # regression examples, at most
REGRESSION_TIMEOUT = 20.0  # seconds to find an answer set of the draft on an example
NAME = re.compile(r"^[a-z][a-z0-9_]*$")


@dataclass
class Block:
    code: str
    inputs: list[str] = field(default_factory=list)  # name/arity
    outputs: list[str] = field(default_factory=list)
    private: list[str] = field(default_factory=list)
    rejects: bool = False  # it has constraints (a block with no output is a check)


def _signatures(predicates: set) -> set[str]:
    return {f"{name}/{arity}" for name, arity in predicates if not name.startswith("__")}


def _analysed(node: Node, code: str) -> tuple[set[str], set[str]]:
    """The predicates code defines and those it reads, its template calls expanded."""
    try:
        expanded = templates.expand(node, code)
    except Exception:
        expanded = code
    defined, used = lint.defined_and_used(expanded)
    return _signatures(defined), _signatures(used)


def interface(node: Node, draft: str, code: str) -> tuple[Block | None, list[str]]:
    """The block of draft whose rules are code, with its interface; or what keeps it from being delegated."""
    code = code.strip()
    if not code:
        return None, ["no block: give its rules, copied from the draft as they are there"]
    if draft.count(code) != 1:
        return None, [("the block is not in the draft as given: copy its rules exactly (whole lines)" if
                       code not in draft else "the block occurs more than once in the draft: give more of it")]
    rest = draft.replace(code, "")
    if not re.sub(r"%.*", "", rest).strip():
        return None, ["the block is the whole draft: a subproblem that is the whole node helps nothing; delegate one "
                      "part of it"]
    defined, used = _analysed(node, code)
    rest_defined, rest_used = _analysed(node, rest)
    if both := sorted(defined & rest_defined):
        return None, [f"{', '.join(both)} {'is' if len(both) == 1 else 'are'} defined both in the block and in the rest "
                      f"of the draft: put all of {'its' if len(both) == 1 else 'their'} rules in the block, or none"]
    outputs = sorted(defined & (rest_used | set(node.outputs)))
    inputs = sorted(used - defined)
    rejects = bool(re.search(r"(^|\n)\s*:-", code))
    if not outputs and not rejects:
        return None, ["the block defines nothing the rest of the draft reads (nor an output of this node), and has "
                      "no constraint: as a subproblem it would do nothing"]
    derived = sorted((set(inputs) & rest_defined) - set(node.inputs) - set(node.outputs))  # the draft's helpers
    if not outputs and derived:  # in nono, check_cell: constraints on row_matches_clues, which the draft got wrong
        return None, [f"the block only checks {', '.join(derived)}, which other rules of the draft derive: when its "
                      f"constraints reject an expected answer set, those rules may be what is wrong, and a "
                      f"subproblem could not change them. Delegate the rules that derive "
                      f"{'it' if len(derived) == 1 else 'them'} together with the constraints (one block), or "
                      f"decompose"]
    if len(inputs) + len(outputs) > MAX_INTERFACE:
        return None, [f"the block shares {len(inputs) + len(outputs)} predicates with the rest of the draft (input "
                      f"{', '.join(inputs)}; output {', '.join(outputs) or '-'}): it is tangled with it, and splitting "
                      f"it there would move the problem, not solve it. Choose a block with fewer predicates in common"]
    return Block(code, inputs, outputs, sorted(defined - set(outputs)), rejects), []


def regressions(node: Node, draft: str, block: Block, outcomes: list[checks.Outcome]) -> list[dict]:
    """Examples for the block, from the examples the draft passes: the block's input and output in an answer set
    of the draft on each (an optimal one, when the draft optimizes)."""
    try:
        expanded = templates.expand(node, draft)
    except Exception:
        return []
    by_name = {e.name: e for e in node.examples}
    found = []
    for o in outcomes:
        if not o.ok or o.example not in by_name or len(found) >= REGRESSIONS:
            continue
        result = asp.solve(expanded + "\n" + by_name[o.example].input.read_text() + "\n", 1, REGRESSION_TIMEOUT)
        if result.status != "SAT":
            continue
        model = (result.optimal or result.models)[-1]
        given = [a for a in model.atoms if _signature(a) in block.inputs]
        out = [a for a in model.atoms if _signature(a) in block.outputs]
        found.append({"name": f"parent_{o.example}"[:40], "input": " ".join(f"{a}." for a in given),
                      "expect": {"contains": [" ".join(f"{a}." for a in out)]} if block.outputs else {"sat": True}})
    return found


def call(name: str, node: Node) -> str:
    """The template call that stands for the block in the draft (its predicates keep their names)."""
    return f'__apply_template__("{node.template_name}/{name}").'


def text(description: str, block: Block, parent: Node, failing: list[checks.Outcome], why: str) -> str:
    """The subproblem's text: what the block must do, its rules now, and the parent's failures."""
    lines = [description.strip(), "",
             f"## Where it comes from\n\nA block of the program of {parent.template_name}, delegated to this "
             f"subproblem{': ' + why.strip() if why.strip() else ''}. Its rules now (the first attempt here):",
             "", "```", block.code.strip(), "```", "",
             f"Input (computed by the rest of the parent's program, or given): {', '.join(block.inputs) or '-'}. "
             f"Output (read by the rest of the parent's program): {', '.join(block.outputs) or '-'}"
             + (". Its constraints reject what the parent must not give." if block.rejects else ".")]
    if failing:
        lines += ["", "## What fails in the parent with these rules", "",
                  "The examples named parent_* are the cases the parent already gets right: keep them passing. "
                  "These examples of the parent fail; find what this block gets wrong in them, write examples of "
                  "that, and fix the rules:", ""]
        lines += [f"- {' '.join(o.text().split())[:600]}" for o in failing[:4]]
    return "\n".join(lines) + "\n"


def swap(node: Node, draft: str, block: Block, name: str) -> tuple[str | None, int, int]:
    """The draft with the block replaced by the subproblem's call, when it passes at least as many examples as the
    draft with the block (else None), and how many each passes."""
    if draft.count(block.code) != 1:
        return None, -1, -1
    candidate = draft.replace(block.code, call(name, node))
    before = sum(o.ok for o in checks.check_all(node, code=draft))
    after = sum(o.ok for o in checks.check_all(node, code=candidate))
    return (candidate if after >= before else None), before, after


def sections(draft: str) -> list[str]:
    """The paragraphs of draft (separated by blank lines), as they are written there: its commented sections."""
    return [p for p in re.split(r"\n[ \t]*\n", draft) if re.sub(r"%.*", "", p).strip()]


def pointed(node: Node, draft: str, outcomes: list[checks.Outcome]) -> tuple[str, Block, int] | None:
    """The section of draft that the failures point at: the one with the constraints that reject the expected
    answer sets (why, in the outcomes) of the most failing examples, if it can be delegated; with its block and
    that number of examples."""
    reasons = [{d.strip() for d in o.details} for o in outcomes if not o.ok]
    best = None
    for text in sections(draft):
        try:
            constraints = set(checks._constraints(text)[1])
        except RuntimeError:
            continue
        count = sum(bool(constraints & r) for r in reasons)
        if count and (best is None or count > best[2]):
            block, problems = interface(node, draft, text)
            if block is not None:
                best = (text, block, count)
    return best


def name_for(node: Node, block: Block) -> str:
    """A name for the subproblem of a block: after its first output, or its first input for a check."""
    base = (block.outputs or block.inputs or ["part/0"])[0].split("/")[0].lstrip("_").lower() or "part"
    base = re.sub(r"[^a-z0-9_]", "_", base if base[0].isalpha() else f"p_{base}")
    base = f"{base}_part" if block.outputs else f"check_{base}"
    name, n = base, 2
    while (node.path / "sub" / name).exists():
        name, n = f"{base}{n}", n + 1
    return name


def description_of(block: Block) -> str:
    """The text of a block's subproblem, from its comments: what its rules do, as its author said."""
    said = [line.strip().lstrip("%").strip(" -") for line in block.code.splitlines() if line.strip().startswith("%")]
    said = [s for s in said if s]
    what = ("It computes " + ", ".join(block.outputs) if block.outputs else "It rejects what breaks its constraints")
    return ((" ".join(said) + "\n\n") if said else "") + f"{what}, from {', '.join(block.inputs) or 'nothing'}."
