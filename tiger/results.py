"""What an agent is told after each change of solution.lp, and its guide."""

from pathlib import Path

from tiger import attempts, checks, context, mistakes, mutants, skills, texts
from tiger.context import reminder
from tiger.mistakes import run_errors
from tiger.node import Node

SOLUTION = "solution.lp"
GUIDE = Path(__file__).parent / "prompts" / "guide.md"


def guide() -> str:
    """AGENTS.md for a problem folder."""
    return texts.shown(GUIDE.read_text())


def results(node: Node, pushed: set[str], **made) -> str:
    """solution.lp on every example: which pass, and what is wrong with the others; pushed: the skills said already;
    made: what wrote solution.lp, for its attempt (attempts.sync)."""
    code = node.solution or ""
    if not code.strip():
        return "solution.lp is empty."
    if not node.examples:
        return "No examples: nothing tests solution.lp."
    outcomes = checks.check_all(node)
    attempts.sync(node, outcomes, **made)
    if errors := run_errors(node, code, outcomes):
        return "tiger ran solution.lp on the examples. It does not run:\n" + "\n".join(f"- {e}" for e in errors)
    passed = sum(o.ok for o in outcomes)
    head = (f"tiger ran solution.lp: all {passed} examples pass." if passed == len(outcomes)
            else f"tiger ran solution.lp: {passed} of {len(outcomes)} examples pass.")
    notes = mistakes.notes(node, code)
    untested, cuts = mutants._split(node) if passed == len(outcomes) else ([], {})
    if cuts:
        notes.append("The examples pass also without these constraints, but each cuts the search (implied by the "
                     "other rules on the examples): keep them, no example is needed:\n"
                     + "\n".join(f"- `{c}` ({how})" for c, how in cuts.items()))
    if untested:
        notes.append("The examples pass also without any one of these constraints: either the other rules imply "
                     "it, or no example tests it. If the text requires it, try an input of your own where only it "
                     "decides:\n" + "\n".join(f"- `{c}`" for c in untested))
    elif passed < len(outcomes):
        notes += skills.pushed(skills.symptoms(node) | skills.symptoms(node, outcomes), pushed)
    said = head + "\n" + context.outcome_lines(outcomes)
    return said + ("\n" + reminder("\n\n".join(notes)) if notes else "")
