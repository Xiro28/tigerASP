"""What the agent sees of a node: the text of the prompts, from the folder as it is now."""

from string import Template as Text
from pathlib import Path

import yaml

from tiger import attempts, checks, lint, mutants, templates
from tiger.node import Node

PROMPTS = Path(__file__).parent / "prompts"
EXAMPLE_CHARS = 1500  # an input or an expectation longer than this is cut
HISTORY = 6  # entries of attempts.md shown
NOISE = ("debug", "exact copy", "collect argument ", "fail if")  # dumbo-asp templates not worth listing


def prompt(name: str, **fill: str) -> str:
    return Text((PROMPTS / f"{name}.md").read_text()).safe_substitute(**fill).strip() + "\n"


def cut(text: str, limit: int = EXAMPLE_CHARS) -> str:
    text = text.strip()
    return text if len(text) <= limit else text[:limit] + f"\n... ({len(text) - limit} more characters)"


def fenced(text: str, kind: str = "") -> str:
    return f"```{kind}\n{text.strip()}\n```"


def interface(n: Node) -> str:
    return f"input {', '.join(n.inputs) or '(none)'}; output {', '.join(n.outputs) or '(none: a check)'}"


def outcome_lines(outcomes: list[checks.Outcome]) -> str:
    return "\n".join(f"- {o.text()}" for o in outcomes) or "- (no examples)"


def describe(node: Node, *, results: bool = True) -> str:
    """The node: problem, interface, parent, examples, subproblems, solution and its results, issues, history."""
    parts = [f"# Node {node.template_name}\n\nStatus now: {status_line(node)}\n\nInterface: {interface(node)}\n\n"
             f"{node.description.strip()}"]
    if node.parent is not None:
        parent = node.parent
        parts.append(f"## It is a subproblem of {parent.template_name}\n\nInterface of the parent: {interface(parent)}\n\n"
                     f"{cut(parent.description, 2500)}")
    parts.append("## Examples\n\n" + (_examples(node) or "(none yet)"))
    if node.children:
        parts.append("## Subproblems\n\n" + _children(node))
    if node.solution is not None:
        parts.append(_solution(node, results))
    untested = mutants.untested_cached(node) if node.solution is not None and checks.status(node) == "solved" else []
    if untested:
        parts.append("## Constraints no example tests\n\nThe solution passes all the examples also without any one of "
                     "these constraints: either it is not needed, or the examples are too weak to notice a solution "
                     "without it. An example that fails without it (an input it must reject, or an output it must "
                     "exclude) would test it.\n\n" + "\n".join(f"- `{c}`" for c in untested))
    issues = lint.lint(node)
    if issues:
        parts.append("## Issues found in the node\n\n" + "\n".join(f"- {i.line()}" for i in issues))
    if node.attempts.strip():
        entries = ["## " + e if not e.startswith("## ") else e for e in node.attempts.strip().split("\n## ")]
        shown = entries[-HISTORY:]
        more = f" (the last {len(shown)} of {len(entries)})" if len(shown) < len(entries) else ""
        parts.append(f"## History{more}\n\n" + "\n\n".join(e.replace("## ", "### ", 1) for e in shown))
    return "\n\n".join(parts) + "\n"


def status_line(node: Node) -> str:
    """Where the node is now, in one line: the history below is about the past."""
    examples = len(node.examples)
    waiting = [c.template_name for c in node.children if node.solution is not None
               and c.template_name in templates.CALLED.findall(node.solution) and checks.status(c) != "solved"]
    if node.solution is None:
        text = "no solution yet"
    elif waiting:
        now = attempts.current(node)
        text = (f"the solution{f' (attempt {now.number})' if now else ''} applies subproblems not solved yet "
                f"({', '.join(waiting)}): it cannot run until they are")
    else:
        outcomes = checks.check_all(node)
        passed = sum(o.ok for o in outcomes)
        now = attempts.current(node)
        text = (f"the solution{f' (attempt {now.number})' if now else ''} passes {passed} of {len(outcomes)} examples"
                + (" (solved)" if outcomes and passed == len(outcomes) else ""))
    if node.children:
        solved = sum(checks.status(c) == "solved" for c in node.children)
        text += f"; {solved} of {len(node.children)} subproblems solved"
    tried = len(attempts.all_of(node))
    return text + f"; {examples} examples; {tried} attempts so far"


def _meaning(expect: str) -> str:
    """The count an expectation fixes, said in words: the model then has no reason to work it out by hand."""
    try:
        data = yaml.safe_load(expect) or {}
    except yaml.YAMLError:
        return ""
    if not isinstance(data, dict):
        return ""
    said = []
    if data.get("sat") is False:
        said.append("no answer set")
    if isinstance(data.get("all"), list):
        n = len(data["all"])
        said.append(f"exactly these {n} answer set{'s' if n != 1 else ''}")
    elif isinstance(data.get("models"), int):
        n = data["models"]
        said.append(f"exactly {n} answer set{'s' if n != 1 else ''}")
    return f" ({'; '.join(said)}: a fact, checked by tiger)" if said else ""


def _examples(node: Node) -> str:
    found = []
    for e in node.examples:
        expect = e.expect.read_text() if e.expect else "(no expectations)"
        meaning = _meaning(expect) if e.expect else ""
        found.append(f"### {e.name}\n\nInput:\n{fenced(cut(e.input.read_text()), 'asp')}\n\n"
                     f"Expected{meaning}:\n{fenced(cut(expect), 'yaml')}")
    return "\n\n".join(found)


def _children(node: Node) -> str:
    found = []
    for c in node.children:
        state = checks.status(c)
        first = c.description.strip().split("\n\n")
        text = "\n\n".join(p for p in first[:3] if not p.startswith("#"))
        found.append(f"### {c.path.name} ({state})\n\nTemplate: \"{c.template_name}\"; {interface(c)}\n\n{cut(text, 800)}")
    return "\n\n".join(found)


def _solution(node: Node, results: bool) -> str:
    now = attempts.current(node)
    title = "## Current solution" + (f" (attempt {now.number})" if now else "")
    text = f"{title}\n\n{fenced(node.solution, 'asp')}"
    try:
        rules, calls, names = lint.size(node.solution)
        text += f"\n\nSize: {rules} rules, {calls} template calls, {names} predicates."
    except ValueError:
        pass
    if results:
        text += "\n\nResults on the examples:\n" + outcome_lines(checks.check_all(node))
    best = attempts.best(node)
    if now and best and best.number != now.number:
        text += f"\n\nThe best attempt so far is {best.number} ({best.passed}/{best.total}):\n{fenced(best.code, 'asp')}"
    return text


def catalogue(node: Node) -> str:
    """The templates a solution of node may apply, one per line."""
    lines = []
    for name, doc in templates.available(node):
        if name.startswith("@dumbo/") and any(word in name for word in NOISE):
            continue
        lines.append(f"- \"{name}\": {' '.join(doc.split())}")
    return "## Templates you can apply\n\n" + "\n".join(lines)


def hint_text(hint: str) -> str:
    return f"\nHint from the user: {hint}\n" if hint else ""

