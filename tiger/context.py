"""What a result says of a node, and the search of the templates."""

from pathlib import Path

from tiger import checks, library, semantic, templates
from tiger.node import Node
from tiger.lazy import Lazy

Template = Lazy("dumbo_asp.primitives.templates", "Template")  # imported when first used

PROMPTS = Path(__file__).parent / "prompts"
PROMPTS_ENV = "TIGER_PROMPTS"  # a folder of prompts that replace tiger's, file by file (a variant)
EXAMPLE_CHARS = 1500  # an input or an expectation longer than this is cut


def reminder(text: str) -> str:
    """tiger's own finding, set apart from a tool's result."""
    return f"<system-reminder>\n{text.strip()}\n</system-reminder>"


def cut(text: str, limit: int = EXAMPLE_CHARS) -> str:
    text = text.strip()
    return text if len(text) <= limit else text[:limit] + f"\n... ({len(text) - limit} more characters)"


def fenced(text: str, kind: str = "") -> str:
    return f"```{kind}\n{text.strip()}\n```"


def interface(n: Node) -> str:
    return f"input {', '.join(n.inputs) or '(none)'}; output {', '.join(n.outputs) or '(none: a check)'}"


def outcome_lines(outcomes: list[checks.Outcome]) -> str:
    return "\n".join(f"- {o.text()}" for o in outcomes) or "- (no examples)"


INDEX_LEFT_OUT = ("utilities",)  # dumbo-asp's topics not in the index: never a part of a solution
FOUND = 6  # templates find_templates gives, at most (by words: from each source)
WORDS_TOO = 2  # the best by words that the semantic search ranked lower, added by find_templates


def _line(name: str, summary: str) -> str:
    return f"- {name}: {' '.join(summary.split())}"


# A step in plain words, for templates whose documentation is abstract ("a total function"): embedded with it, for
# find_templates; never shown. Generic wording only: no problem's name, story or predicates.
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


def seed_search(node: Node, cache: Path) -> None:
    """What the search of templates needs, in the empty cache of a run (semantic.seed)."""
    semantic.seed(cache, [text for _, _, text in _candidates(node, None)])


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
