"""Where a tree stands, for the agent and the user: solved, accepted, waiting for a human, what comes first; and
what tiger does by itself between sessions (sharing solved subproblems, reconsidering a split)."""

from tiger import attempts, checks, context, library, lint, mutants, state, templates
from tiger.node import EXAMPLES, Node

QUESTION = "question.md"  # in a node's folder: what the agent asks a human; the node waits until it is answered


def solved(node: Node) -> bool:
    return checks.status(node) == "solved" and not [i for i in lint.lint(node) if i.level == lint.ERROR]


def to_review(node: Node) -> list[str]:
    """The constraints no example tests, of a solved node whose current attempt was not reviewed yet."""
    now = attempts.sync(node)  # a hand-written solution becomes an attempt first
    if now is None or now.number in state.load(node).reviewed:
        return []
    return mutants.untested_cached(node)


def passes_human(node: Node) -> bool:
    """The solution passes every example of the human (there is at least one)."""
    human = state.human(node)
    if node.solution is None or not human:
        return False
    return all(o.ok for o in checks.check_all(node) if o.example in human)


def accepted(node: Node) -> bool:
    """Done was chosen on the current attempt, which fails only examples the model kept against it."""
    now = attempts.current(node)
    return (now is not None and state.load(node).accepted == now.number and context.only_disputed_fail(node))


def settled(node: Node) -> bool:
    return solved(node) or accepted(node)


def waiting(node: Node) -> bool:
    """Whether node waits for a human: it has a question, and its text and examples have not changed since (a
    change answers it)."""
    q = node.path / QUESTION
    if not q.exists():
        return False
    asked = q.stat().st_mtime
    files = [node.path / "problem.md", *(node.path / EXAMPLES).glob("*")]
    if any(f.stat().st_mtime > asked for f in files if f.exists()):
        answered(node, "the text or the examples were changed")
        return False
    return True


def answered(node: Node, how: str) -> None:
    q = node.path / QUESTION
    node.log(f"## Question answered: {how}\n{q.read_text().strip()}")
    q.unlink()


def waiting_in(node: Node) -> Node | None:
    """The node of the tree that waits for a human, if any (subproblems first)."""
    for child in node.children:
        if found := waiting_in(child):
            return found
    return node if waiting(node) else None


def share(node: Node) -> list[str]:
    """Puts the subproblems of node that are solved and reviewed in the shared library (TIGER_LIBRARY), each
    attempt once; those that apply a template of their own tree stay. Returns what was shared."""
    if library.folder() is None:
        return []
    lines = []
    for child in node.children:
        now = attempts.sync(child)  # a hand-written solution becomes an attempt first
        if now is None or not solved(child) or to_review(child) or library.shareable(child):
            continue
        if state.load(child).shared.get("attempt") == now.number:
            continue
        entry = library.add(child)
        state.update(child, lambda s: setattr(s, "shared", {"name": entry.template_name, "attempt": now.number}))
        child.log(f"## Shared as {entry.template_name} (attempt {now.number})")
        lines.append(f"shared {child.template_name} as {entry.template_name}")
    return lines


def reconsider(node: Node) -> list[str]:
    """The latest split that did not replace the solution (it passed every example of the human), compared with
    it again once the subproblems it applies are settled: it becomes the solution when it does as well. Once per
    state of those subproblems."""
    now = attempts.current(node)
    for a in reversed(attempts.all_of(node)):
        if a.info.get("action") not in ("decompose", "extract"):
            continue
        if now is not None and a.number == now.number:
            return []
        applied = [c for c in node.children if c.template_name in templates.CALLED.findall(a.code)]
        if not applied or not all(settled(c) for c in applied):
            return []
        key = "\n".join(f"{c.template_name}:{c.solution}" for c in applied)
        if state.load(node).splits_checked.get(str(a.number)) == key:
            return []
        state.update(node, lambda s: s.splits_checked.__setitem__(str(a.number), key))
        split = attempts.score_of(node, checks.check_all(node, code=a.code))
        kept = attempts.score(node, now) if now else (-1, -1)
        if split >= kept:
            attempts.restore(node, a.number)
            attempts.sync(node)
            return [f"the split (attempt {a.number}) does as well as the solution now: it is the solution"]
        return [f"the split (attempt {a.number}) does worse than the solution: the solution stays"]
    return []
