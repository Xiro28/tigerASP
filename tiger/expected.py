"""An answer set against what an example expects (examples/NAME.expect.yaml): the differences, one per line, as the
MCP server's compare tool says them. No agent code: the expectations are those of tiger/checks.py."""

from tiger import asp, checks
from tiger.node import Example, Node

SHOWN = 20  # atoms said of each difference, at most
ANSWERS = 3  # answer sets of the solution compared, at most


def example_named(node: Node, name: str) -> Example | None:
    name = str(name).strip().strip('"')
    return next((e for e in node.examples if e.name == name), None)


def _atoms(atoms) -> str:
    atoms = sorted(atoms)
    return checks.facts_text(atoms[:SHOWN]) + (f" ... ({len(atoms)} atoms)" if len(atoms) > SHOWN else "")


def output_of(node: Node, atoms: list[str]) -> tuple[list[str], int]:
    """atoms projected on node's output predicates (all of them when node declares none), and how many were left
    out."""
    if not node.outputs:
        return sorted(set(atoms)), 0
    kept = asp.project(sorted(set(atoms)), node.outputs)
    return kept, len(set(atoms)) - len(kept)


def differences(node: Node, example: Example, output: list[str]) -> list[str]:
    """How output (the output atoms of one answer set) stands against each expectation of example that one answer
    set can be held against; ValueError when the example's expectations are not well formed."""
    spec = checks.spec_of(example)
    found, lines = set(output), []
    if spec.sat is False:
        lines.append("the example expects no answer set at all (sat: false)")
    listed = [("contains", set(o)) for o in spec.contains] + [("all", set(o)) for o in spec.all or []]
    if listed:
        same = [key for key, o in listed if o == found]
        if same:
            lines.append(f"it is an answer set the example lists ({same[0]})")
        else:
            key, closest = min(listed, key=lambda item: len(item[1] ^ found))
            missing, extra = closest - found, found - closest
            whole = ("it is none of the answer sets the example lists, and the example lists every answer set (all)"
                     if spec.all is not None else
                     "it is none of the answer sets the example lists (contains: other answer sets may be right too)")
            lines.append(f"{whole}; against the closest ({key}): missing {_atoms(missing) if missing else 'nothing'}; "
                         f"not expected {_atoms(extra) if extra else 'nothing'}")
    if any(set(o) == found for o in spec.rejects):
        lines.append("it is an answer set the example rejects (rejects)")
    if missing := [a for a in spec.cautious if a not in found]:
        lines.append(f"it lacks atoms that every answer set has (cautious): {_atoms(missing)}")
    if present := [a for a in spec.never if a in found]:
        lines.append(f"it has atoms that no answer set has (never): {_atoms(present)}")
    if absent := [a for a in spec.brave if a not in found]:
        lines.append(f"it lacks atoms that some answer set has (brave; another answer set may have them): "
                     f"{_atoms(absent)}")
    if spec.judge is not None:
        verdict = checks.judge_output(spec.judge, node.root.path, sorted(found))
        lines.append("the judge did not finish" if verdict is None else
                     "the judge accepts it" if verdict[0] else f"the judge rejects it: {verdict[1]}")
    if spec.optimum is not None:
        lines.append(f"the example expects the optimum cost {spec.optimum} (not compared on an answer set alone)")
    if spec.models is not None and not listed:
        low, high = spec.models
        lines.append(f"the example expects {low if low == high else f'{low} to {high if high is not None else 'any'}'} "
                     f"answer sets (not compared on an answer set alone)")
    return lines


def compared(node: Node, example: Example, atoms: list[str]) -> str:
    """An answer set (its atoms, as given) against example: the output compared and its differences."""
    output, left = output_of(node, atoms)
    try:
        lines = differences(node, example, output)
    except ValueError as e:
        return f"The example {example.name} is not well formed: {e}"
    others = f"{left} other atom{'s' if left > 1 else ''}"
    head = f"The answer set against {example.name}" + (
        f" (on the output predicates {', '.join(node.outputs)}: {others} left out)" if left else "") + ":"
    return "\n".join([head] + [f"- {line}" for line in lines or ["no expectation of the example tells it wrong"]])


def compared_solution(node: Node, example: Example) -> str:
    """The solution's outcome on example, and its first answer sets (up to ANSWERS), each against the example."""
    if node.solution is None or not node.solution.strip():
        return "solution.lp is empty: give an answer set, or write solution.lp first."
    outcome = checks.check(node, example)
    lines = ["solution.lp on " + outcome.text()]
    if outcome.status in (checks.ERROR, checks.TIMEOUT, checks.SKIP):
        return "\n".join(lines)
    outputs = checks.outputs(node, example.input.read_text(), ANSWERS)
    if not outputs:
        lines.append("solution.lp has no answer set on it.")
    for i, output in enumerate(outputs, 1):
        try:
            said = differences(node, example, output)
        except ValueError as e:
            return f"The example {example.name} is not well formed: {e}"
        lines.append(f"Answer set {i}: {_atoms(output) if output else '(empty)'}")
        lines += [f"- {line}" for line in said or ["no expectation of the example tells it wrong"]]
    return "\n".join(lines)
