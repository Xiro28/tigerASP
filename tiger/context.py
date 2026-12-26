"""What the agent sees of a node: the text of the prompts, from the folder as it is now."""

import os
from string import Template as Text
from pathlib import Path

import yaml

from tiger import attempts, blame, checks, library, lint, semantic, spec, state, templates
from tiger.node import ANSWERS, BRIEF, REPORT, Node
from tiger.lazy import Lazy

Template = Lazy("dumbo_asp.primitives.templates", "Template")  # imported when first used

PROMPTS = Path(__file__).parent / "prompts"
EXAMPLE_CHARS = 1500  # an input or an expectation longer than this is cut
PROMPTS_ENV = "TIGER_PROMPTS"  # a folder of prompts that replace tiger's, file by file (an ablation, a variant)


def reminder(text: str) -> str:
    """tiger's own finding, set apart from a tool's result, as Claude Code's system reminders are."""
    return f"<system-reminder>\n{text.strip()}\n</system-reminder>"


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


def describe(node: Node) -> str:
    """The node: problem, interface, parent, examples, subproblems, solution and its results, issues. tiger's
    findings (blame, stuck, untested constraints) come apart, as reminders (Workbench.notes)."""
    name = node.template_name if node.parent is not None else f"{node.path.name} (the root of the tree)"
    parts = [f"# Node {name}\n\nStatus now: {status_line(node)}\n\nInterface: {interface(node)}\n\n"
             f"{node.description.strip()}"]
    if spec.exists(node):
        parts.append("## The specification you wrote (spec.md)\n\n" + spec.text(node).split("\n", 1)[1].strip())
    if node.parent is not None and (node.path / BRIEF).exists():
        parts.append("## The brief of the parent's session (what it knows and the text does not say)\n\n"
                     + cut((node.path / BRIEF).read_text(), 2500))
    if (node.path / ANSWERS).exists():
        parts.append("## Answers to questions of this node (act on them: they decide over your reading "
                     "and over an example)\n\n" + cut((node.path / ANSWERS).read_text().split("\n", 1)[1], 3000))
    if node.parent is not None:  # isolated, as a subagent: not the parent's text, nor its other parts
        parts.append("## Scope\n\nThis node is a part of a larger problem, which you are not shown and do not "
                     "need. Solve exactly what its text and requirements say, in its own predicates, for any input "
                     "of its interface: whoever applies it maps its predicates onto theirs. Its requirements are in the words "
                     "of the larger problem: they hold of this node's own predicates (the larger problem's days may "
                     "be its items), and a predicate they name is no input of this node. Nothing else of the "
                     "larger problem is this node's work.")
    parts.append("## Examples\n\n" + (_examples(node) or "(none yet)"))
    if node.children:
        parts.append("## Subproblems\n\n" + _children(node))
    if node.solution is not None:
        parts.append(_solution(node, checks.check_all(node)))
    issues = lint.lint(node)
    if issues:
        parts.append("## Issues found in the node\n\n" + "\n".join(f"- {i.line()}" for i in issues))
    return "\n\n".join(parts) + "\n"


def findings(node: Node) -> list[blame.Finding]:
    """Where the failures of a node that applies solved subproblems are (tiger/blame.py); [] otherwise."""
    if not node.children or node.solution is None:
        return []
    if not any(o.status == checks.FAIL for o in checks.check_all(node)):
        return []
    return blame.blame_cached(node)


def blame_text(node: Node) -> str:
    found = findings(node)
    if not found:
        return ""
    text = ("Where the failure is: each application of a subproblem was replaced in turn by a "
            "free choice of its outputs, to see which part cannot give the expected answer set. A subproblem is "
            "tested only on its own examples, which the model wrote: it may be wrong.\n\n"
            + "\n".join(f"- {f.line()}" for f in found))
    if any(f.counterexample for f in found):
        text += ("\n\nThe tool `subproblem` writes what the node needs into the blamed subproblem, as an example in "
                 "its own predicates, and works on it: it is fixed there, tested alone.")
    return text


def failing_only_own(node: Node) -> set[str]:
    """The examples the solution fails, when they are all examples the model wrote and it passes every example of the
    human (there is at least one): the solution is not what is in doubt, the examples are. Empty otherwise."""
    if node.solution is None or not state.human(node):
        return set()
    failing = {o.example for o in checks.check_all(node) if not o.ok and o.status != checks.SKIP}
    return failing if failing <= state.model_written(node) else set()


def only_disputed_fail(node: Node) -> bool:
    """The solution fails only examples the model wrote and kept against it (disputed, by done), and passes every
    example of the human."""
    failing = failing_only_own(node)
    return bool(failing) and failing <= set(state.load(node).disputed)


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
    return (f"The last {count} attempts passed no more examples than the best one before them"
            + (f"; failing in all of them: {', '.join(failing)}" if failing else "") + ". Another change to the whole "
            "program is unlikely to find what is wrong. Isolate it: read the diagnosis under the failing examples "
            "(the constraint that rejects an expected answer set, or what the other rules force), or split the "
            "program into its parts (decompose), each tested alone on small examples: the part that fails its own "
            "examples is the wrong one.")


def status_line(node: Node) -> str:
    """Where the node is now, in one line."""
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
    if used := [c for c in node.children if not state.unused(c)]:
        solved = sum(checks.status(c) == "solved" for c in used)
        text += f"; {solved} of {len(used)} subproblems solved"
    if aside := len(node.children) - len(used):
        text += f" ({aside} set aside, not applied)"
    tried = len(attempts.all_of(node))
    return text + f"; {examples} examples; {tried} attempts so far"


def _meaning(expect: str, by_model: bool = False, derived: bool = False) -> str:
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
               f"text, correct it with add_examples, same name)"
    if derived:  # taken from the parent's examples by tiger
        return (f" ({'; '.join(said) + ': ' if said else ''}taken by tiger from the parent's examples (what the "
                f"parent gives this part there, and needs back): it counts first. Write small examples of your own "
                f"for the cases it does not show)")
    return f" ({'; '.join(said)}: a fact, checked by tiger)" if said else ""


def _examples(node: Node) -> str:
    found, by_model, derived = [], state.model_written(node), set(state.load(node).derived)
    for e in node.examples:
        expect = e.expect.read_text() if e.expect else "(no expectations)"
        meaning = _meaning(expect, e.name in by_model, e.name in derived) if e.expect else ""
        found.append(f"### {e.name}\n\nInput:\n{fenced(cut(e.input.read_text()), 'asp')}\n\n"
                     f"Expected{meaning}:\n{fenced(cut(expect), 'yaml')}")
    return "\n\n".join(found)


def _children(node: Node) -> str:
    found = []
    for c in node.children:
        if state.unused(c):
            found.append(f"### {c.path.name} (set aside: no program applies it)\n\nTemplate: \"{c.template_name}\"; "
                         f"not solved further, not offered as a template.")
            continue
        first = c.description.strip().split("\n\n")
        text = "\n\n".join(p for p in first[:3] if not p.startswith("#"))
        found.append(f"### {c.path.name} ({checks.status(c)})\n\nTemplate: \"{c.template_name}\"; {interface(c)}\n\n{cut(text, 800)}"
                     + (f"\n\nIts report: {cut((c.path / REPORT).read_text(), 1200)}" if (c.path / REPORT).exists()
                        else ""))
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


INDEX_LEFT_OUT = ("utilities",)  # dumbo-asp's topics not in the index: never a part of a solution
LIBRARY_LISTED = 5  # the shared library is listed whole up to this many templates; beyond, find_templates searches it
INDEX_CHARS = 180  # a template's first sentence in the index: whole but for a few (it names the predicates)
FOUND = 6  # templates find_templates gives, at most (by words: from each source)
WORDS_TOO = 2  # the best by words that the semantic search ranked lower, added by find_templates
SIMILAR_PLAN = 0.6  # with semantic search, a template this similar to a part of a plan is suggested for it


def _line(name: str, summary: str) -> str:
    return f"- {name}: {' '.join(summary.split())}"


def catalogue(node: Node) -> str:
    """The templates a solution of node may apply, as an index (as Claude Code lists its skills): every dumbo-asp
    template by topic, name and summary (the template tool gives the rest); the subproblems of the tree; the shared
    library, whole while it is small. Hidden ones left out. find_templates searches all of them."""
    topics: dict[str, list[str]] = {}
    for entry in Template.catalogue_entries():
        if entry.topic in INDEX_LEFT_OUT or all(templates.is_hidden(node, n) for n in entry.templates or (entry.name,)):
            continue
        topics.setdefault(entry.topic, []).append(_line(entry.name, entry.short_summary(INDEX_CHARS)))
    text = ("## Templates\n\nTested pieces of ASP that a program may apply, each for one step, with rules of its own around it (the data shaped before the call, the output read back and constrained after). `template` gives one's interface and an "
            "example call; `find_templates` searches them all, and the shared library, with your own words.\n\n"
            + "\n\n".join(f"dumbo-asp, {topic}:\n" + "\n".join(lines) for topic, lines in topics.items()))
    own = [_line(f'"{name}"', doc) for name, doc in templates.available(node, shared=False)
           if not name.startswith("@dumbo/")]
    if own:
        text += "\n\nSolved subproblems of this tree:\n" + "\n".join(own)
    shared = [e for e in library.entries() if not templates.is_hidden(node, e.template_name)]
    if 0 < len(shared) <= LIBRARY_LISTED:
        text += ("\n\nThe shared library (solved in other problems):\n"
                 + "\n".join(_line(f'"{e.template_name}"', e.summary()) for e in shared))
    elif shared:
        text += f"\n\nThe shared library has {len(shared)} templates solved in other problems: `find_templates`."
    return text


# A step in plain words, for templates whose documentation is abstract ("a total function"): embedded with it, for
# find_templates and the plan's suggestions; never shown. Generic wording only: no problem's name, story or predicates.
PLAIN_WORDS = {
    "guess total function": "each item gets exactly one value; assign one of the options to every item; every x "
                            "belongs to one y",
    "exactly one per group": "choose exactly one candidate for each item",
    "exactly k per group": "every group has precisely two, or a given number, of the chosen things",
    "at most k per group": "no group has more than a given number of the chosen things; an upper limit on how many",
    "inertia": "what no action changes stays as it was; a condition remains true or false until something changes it",
    "inertia of multi-valued fluents": "where each thing is at each step; the position or content of a thing stays "
                                       "the same until an action changes it",
    "multi-valued action effects": "an action gives a thing a new position, place or value, replacing the old one",
    "transitive closure": "all direct and indirect predecessors or successors; pairs linked through a chain",
    "resource usage over time": "how much of a limited resource the tasks active at the same time use together; "
                                "never more than the capacity",
}


def _candidates(node: Node, topics: tuple[str, ...] = ()) -> list[tuple[str, str, str]]:
    """The templates a search may find, as (name, summary, text embedded): dumbo-asp's catalogue (but the topics
    left out of the index and the hidden ones), the shared library, the solved subproblems of the tree. topics:
    only dumbo-asp's templates of these topics."""
    found = [(e.name, e.short_summary(200),
              f"{e.name.removeprefix('@dumbo/')} ({e.topic}): {e.description} "
              + "; ".join(f"{p.name}: {p.description}" for p in e.interface)
              + (f" In plain words: {plain}." if (plain := PLAIN_WORDS.get(e.name.removeprefix('@dumbo/'))) else ""))
             for e in Template.catalogue_entries() if e.topic not in INDEX_LEFT_OUT
             and not all(templates.is_hidden(node, n) for n in e.templates or (e.name,))
             and (not topics or e.topic in topics)]
    if topics:
        return found
    found += [(f'"{e.template_name}"', e.summary(), f"{e.template_name}: {e.summary()}") for e in library.entries()
              if not templates.is_hidden(node, e.template_name)]
    found += [(f'"{name}"', doc, f"{name}: {doc}") for name, doc in templates.available(node, shared=False)
              if not name.startswith("@dumbo/")]
    return found


def _by_words(node: Node, query: str, limit: int) -> list[tuple[str, str]]:
    """dumbo-asp's search (words in name, topic, description), the shared library's, the tree's (shared words)."""
    words = library.words(query)
    found = [(e.name, e.short_summary(200)) for e in Template.search_entries(query, limit=30)
             if e.topic not in INDEX_LEFT_OUT
             and not all(templates.is_hidden(node, n) for n in e.templates or (e.name,))][:limit]
    found += [(f'"{e.template_name}"', e.summary()) for e in library.search(query, limit)
              if not templates.is_hidden(node, e.template_name)]
    found += [(f'"{name}"', doc) for name, doc in templates.available(node, shared=False)
              if not name.startswith("@dumbo/") and words & library.words(f"{name} {doc}")][:limit]
    return found


def matching(node: Node, query: str, limit: int = FOUND, similar: float | None = None,
             topics: tuple[str, ...] = ()) -> list[tuple[str, str]]:
    """The templates that best match query, as (name, summary), best first: by meaning (tiger/semantic.py: at most
    limit, those at least similar when it is given), else, with no semantic search, by words (at most limit from
    each source). topics: only dumbo-asp's templates of these topics."""
    if not library.words(query):
        return []
    found = _candidates(node, topics)
    scores = semantic.rank(query, [text for _, _, text in found])
    if scores is None:
        words = _by_words(node, query, limit * 4)
        if topics:
            names = {name for name, _, _ in found}
            return [(n, s) for n, s in words if n in names][:limit]
        return words
    ranked = sorted(zip(scores, range(len(found))), reverse=True)
    return [found[i][:2] for score, i in ranked if similar is None or score >= similar][:limit]


def topic_templates(node: Node, topics: tuple[str, ...]) -> list[tuple[str, str]]:
    """dumbo-asp's templates of these topics (but the hidden ones), as (name, summary), in the catalogue's order."""
    return [(e.name, e.short_summary(INDEX_CHARS)) for e in Template.catalogue_entries() if e.topic in topics
            and not all(templates.is_hidden(node, n) for n in e.templates or (e.name,))]


def find_templates(node: Node, query: str) -> str:
    """The templates that best match query (find_templates): by meaning, and the best by words that meaning
    missed; by words alone without semantic search."""
    if not library.words(query):
        return "Give some words: what the part computes or checks (e.g. nodes reachable from a start)."
    found = matching(node, query)
    names = {name for name, _ in found}
    if semantic.model_from_env():  # a template named by the words of the query, which meaning ranked low
        found += [(n, summary) for n, summary in _by_words(node, query, WORDS_TOO) if n not in names][:WORDS_TOO]
    if not found:
        return "No template matches these words: try others (what the part computes or checks), or write the rules."
    return "The best matches, first:\n" + "\n".join(_line(name, summary) for name, summary in found)


def hint_text(hint: str, by: str = "the user") -> str:
    """A hint, said with where it comes from: the user (tiger solve --hint), or the session on the parent."""
    lines = [line.strip() for line in hint.splitlines() if line.strip()]
    return f"\nHint from {by}: " + " ".join(lines) + "\n" if lines else ""


def template_doc(node: Node, name: str) -> str:
    """The documentation of a template (the template tool): what it does, the shape of each predicate, an example
    call; for a subproblem, its text and interface. Never its rules: a template is used by what it reads and gives."""
    import difflib
    if not name:
        return "Give the name of a template."
    if templates.is_hidden(node, name):
        return str(templates.hidden_error(name))
    known = templates.info(node, name)
    where = "" if known is None else (f"\n\nTopic: {known.topic}" + (
        f". Applied by {', '.join(known.applied_by)}." if known.applied_by else "."))
    for entry in Template.catalogue_entries() if name.startswith("@dumbo/") else ():
        if name == entry.name or name in entry.templates:
            text = Template.format_entry(entry, with_descriptions=True, max_summary_length=10_000)
            if entry.description and " ".join(entry.description.split()) not in " ".join(text.split()):
                text += "\n\n" + entry.description.strip()
            return text + where
    docs = dict(templates.available(node))
    if name in docs:
        sub = next((d for d in node.root.descendants() if d.template_name == name), None)
        if sub is not None:
            return f"{name}: {sub.title}\n\nInterface: {interface(sub)}\n\n{cut(sub.description, 2500)}" + (
                f"\n\nApplied by {', '.join(known.applied_by)}." if known and known.applied_by else "")
        return f"{name}: {docs[name]}" + where
    close = difflib.get_close_matches(name, list(docs), 5, 0.5)
    return f"There is no template {name!r}." + (f" Close names: {', '.join(close)}." if close else "")
