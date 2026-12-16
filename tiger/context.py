"""What the agent sees of a node: the text of the prompts, from the folder as it is now."""

import os
from string import Template as Text
from pathlib import Path

import yaml
from dumbo_asp.primitives.templates import Template

from tiger import attempts, blame, checks, library, lint, mutants, state, templates
from tiger.node import Node

PROMPTS = Path(__file__).parent / "prompts"
EXAMPLE_CHARS = 1500  # an input or an expectation longer than this is cut
HISTORY = 6  # entries of attempts.md shown


PROMPTS_ENV = "TIGER_PROMPTS"  # a folder of prompts that replace tiger's, file by file (an ablation, a variant)


def prompt_file(name: str) -> Path:
    """The file of a prompt: in TIGER_PROMPTS when it has one, else tiger's own."""
    if (folder := os.environ.get(PROMPTS_ENV, "").strip()) and (Path(folder) / f"{name}.md").exists():
        return Path(folder) / f"{name}.md"
    return PROMPTS / f"{name}.md"


def prompt(name: str, **fill: str) -> str:
    return Text(prompt_file(name).read_text()).safe_substitute(**fill).strip() + "\n"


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
        siblings = [c for c in parent.children if c.path != node.path]
        if siblings:  # their parts are done there: not again here
            parts.append("## The other subproblems of the parent (their parts are not this node's)\n\n"
                         + "\n".join(f"- {c.template_name}: {c.title}" for c in siblings))
    parts.append("## Examples\n\n" + (_examples(node) or "(none yet)"))
    if node.children:
        parts.append("## Subproblems\n\n" + _children(node))
    current = checks.check_all(node) if node.solution is not None and results else None  # run once, used twice
    if node.solution is not None:
        parts.append(_solution(node, current))
    where = blame_text(node, current)
    if where:
        parts.append(where)
    stuck = stuck_text(node)
    if stuck:
        parts.append(stuck)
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
        now = ""
        if current is not None:
            now = (f"\n\nNow, after all of it: the current solution passes {sum(o.ok for o in current)} of "
                   f"{len(current)} examples" + (" (the subproblems it applies may have been solved since the "
                                                   "last entry)" if node.children else "") + ".")
        parts.append(f"## History{more}\n\nEach entry as it was then: its results may be out of date (see the "
                     f"current results above).\n\n" + "\n\n".join(e.replace("## ", "### ", 1) for e in shown) + now)
    return "\n\n".join(parts) + "\n"


def findings(node: Node, current: list | None = None) -> list[blame.Finding]:
    """Where the failures of a node that applies solved subproblems are (tiger/blame.py); [] otherwise."""
    if not node.children or node.solution is None:
        return []
    outcomes = checks.check_all(node) if current is None else current
    if not any(o.status == checks.FAIL for o in outcomes):
        return []
    return blame.blame_cached(node)


def blame_text(node: Node, current: list | None = None) -> str:
    found = findings(node, current)
    if not found:
        return ""
    text = ("## Where the failure is (found by tiger)\n\nEach application of a subproblem was replaced in turn by a "
            "free choice of its outputs, to see which part cannot give the expected answer set. A subproblem is "
            "tested only on its own examples, which the model wrote: it may be wrong.\n\n"
            + "\n".join(f"- {f.line()}" for f in found))
    if any(f.counterexample for f in found):
        text += ("\n\nThe step `counterexample` writes what the node needs into the blamed subproblem, as an example "
                 "in its own predicates: the subproblem is then fixed first, tested alone.")
    return text


def only_disputed_fail(node: Node, outcomes: list | None = None) -> bool:
    """The solution fails only examples the model wrote and kept against it, and passes every example of the human
    (there is at least one): the solution is not what is in doubt, the examples are."""
    if node.solution is None or not state.human(node):
        return False
    outcomes = checks.check_all(node) if outcomes is None else outcomes
    failing = {o.example for o in outcomes if not o.ok and o.status != checks.SKIP}
    return bool(failing) and failing <= set(state.load(node).disputed) & state.model_written(node)


STUCK = 2  # attempts in a row with no more examples passed than the best before them


def stuck(node: Node) -> tuple[int, list[str]]:
    """How many attempts in a row passed no more examples than the best before them (0 when the last one improved,
    or the node is solved), and the examples that failed in every one of them since that best."""
    tried = [a for a in attempts.all_of(node) if a.total]
    if not tried or checks.status(node) in ("solved", "decomposed") or only_disputed_fail(node):
        return 0, []
    best, at = -1, 0
    for i, a in enumerate(tried):
        if a.passed > best:
            best, at = a.passed, i
    since = tried[at:]
    failing = None
    for a in since:
        names = {o.example for o in a.outcomes if not o.ok}
        failing = names if failing is None else failing & names
    return len(tried) - 1 - at, sorted(failing or [])


def stuck_text(node: Node) -> str:
    count, failing = stuck(node)
    if count < STUCK:
        return ""
    return (f"## Stuck\n\nThe last {count} attempts passed no more examples than the best one before them"
            + (f"; failing in all of them: {', '.join(failing)}" if failing else "") + ". Another change to the whole "
            "program is unlikely to find what is wrong. Isolate it: read the diagnosis under the failing examples "
            "(the constraint that rejects an expected answer set, or what the other rules force), or split the "
            "program into its parts (decompose), each tested alone on small examples: the part that fails its own "
            "examples is the wrong one.")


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


MODEL_WRITTEN = "## Examples written by the model: "  # an entry of attempts.md, with the names of the examples it wrote


def model_written(node: Node) -> set[str]:
    """The examples the model wrote (state.model_written)."""
    return state.model_written(node)


def _meaning(expect: str, by_model: bool = False) -> str:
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
    if data.get("judge"):
        said.append("every answer set (up to 2) must be accepted by the problem's own checker, which tiger runs")
    if by_model:  # the model wrote it: it may be wrong, and it may be corrected
        return f" ({'; '.join(said) + ': ' if said else ''}written by the model, may be wrong: if it contradicts the " \
               f"text, correct it with an examples step, same name)"
    return f" ({'; '.join(said)}: a fact, checked by tiger)" if said else ""


def _examples(node: Node) -> str:
    found, by_model = [], model_written(node)
    for e in node.examples:
        expect = e.expect.read_text() if e.expect else "(no expectations)"
        meaning = _meaning(expect, e.name in by_model) if e.expect else ""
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


def _solution(node: Node, current: list | None) -> str:
    now = attempts.current(node)
    title = "## Current solution" + (f" (attempt {now.number})" if now else "")
    text = f"{title}\n\n{fenced(node.solution, 'asp')}"
    try:
        rules, calls, names = lint.size(node.solution)
        text += f"\n\nSize: {rules} rules, {calls} template calls, {names} predicates."
    except ValueError:
        pass
    if current is not None:
        text += "\n\nResults on the examples (run now: these are the current ones):\n" + outcome_lines(current)
    best = attempts.best(node)
    if now and best and best.number != now.number:
        text += f"\n\nThe best attempt so far is {best.number} ({best.passed}/{best.total}):\n{fenced(best.code, 'asp')}"
    return text


CATALOGUE_CHARS = 2500  # the dumbo-asp templates shown, at most (the best matches for the problem first)


def catalogue(node: Node) -> str:
    """The templates a solution of node may apply: dumbo-asp's that best match the problem's text, with interface
    and an example call, then those of the tree (library, subproblems); hidden ones left out."""
    shown, length = [], 0
    for entry in Template.search_entries(f"{node.title} {node.description}", limit=20):
        if all(templates.is_hidden(node, name) for name in entry.templates or (entry.name,)):
            continue
        text = Template.format_entry(entry)
        if shown and length + len(text) > CATALOGUE_CHARS:
            break
        shown.append(text)
        length += len(text)
    own = [f"- \"{name}\": {' '.join(doc.split())}" for name, doc in templates.available(node, shared=False)
           if not name.startswith("@dumbo/")]
    tree = {name for name, _ in templates.available(node, shared=False)}
    shared = [f"- \"{e.template_name}\": {e.summary()}" for e in library.search(f"{node.title} {node.description}")
              if e.template_name not in tree and not templates.is_hidden(node, e.template_name)]
    text = ("## Templates you can apply\n\nA template is tested: applying one is safer than writing its logic "
            "again. Map its predicates to yours; tuples make cells and pairs one term (`node((R,C))`).\n\n"
            "From dumbo-asp, the best matches for this problem (more exist):\n\n" + "\n".join(shown))
    if own:
        text += "\n\nOf this tree:\n" + "\n".join(own)
    if shared:
        text += ("\n\nFrom the shared library (solved and tested in other problems; the best matches):\n"
                 + "\n".join(shared))
    return text


def hint_text(hint: str) -> str:
    return f"\nHint from the user: {hint}\n" if hint else ""

