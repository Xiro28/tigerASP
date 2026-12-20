"""Where a tree stands, for the agent and the user: solved, accepted, waiting for a human, what comes first; and
what tiger does by itself between sessions (sharing solved subproblems, reconsidering a split)."""

from tiger import attempts, checks, context, library, lint, mutants, spec, state, templates
from tiger.node import ANSWERS, EXAMPLES, QUESTION, Node



def solved(node: Node) -> bool:
    if known_failing(node):  # its attempt failed, and nothing it was checked on changed: no need to check again
        return False
    return checks.status(node) == "solved" and not [i for i in lint.lint(node) if i.level == lint.ERROR]


def known_failing(node: Node) -> bool:
    """The solution's attempt recorded a failure (a timeout too) and no file of the node changed since it was checked
    (its text, examples, judge, subproblems): not solved, with no example run again (one that times out costs its
    whole timeout at each start)."""
    try:
        attempt = attempts.current(node)
        if attempt is None or not (result := attempt.path / "result.json").exists():
            return False
        recorded = attempts._read_result(attempt.path) or []
        if not recorded or all(o.get("status") == checks.PASS for o in recorded):
            return False
        when = result.stat().st_mtime
        for f in node.path.rglob("*"):
            if "_tiger" in f.parts[len(node.path.parts):] or not f.is_file() or f == node.path / "solution.lp":
                continue  # the solution: its code is the attempt's (attempts.current), whenever it was written
            if f.stat().st_mtime > when:
                return False
        return True
    except (OSError, ValueError):
        return False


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


def answered(node: Node, how: str, answer: str = "", by: str = "the human") -> None:
    """The question of node is answered (how: by whom, for the log), and removed. A human's answer (answer) is kept
    with its question in _tiger/answer.md, which every later session on the node reads."""
    q = node.path / QUESTION
    asked = q.read_text().strip()
    node.log(f"## Question answered: {how}\n{asked}")
    q.unlink()
    if str(answer).strip():
        question = asked.split("## Evidence")[0].split("\n", 1)[-1].strip()
        head = "" if (node.path / ANSWERS).exists() else "# The answers to this node's questions\n\n"
        with node.place(ANSWERS).open("a") as f:
            f.write(f"{head}## Asked\n\n{question}\n\n## Answer (by {by})\n\n{str(answer).strip()}\n\n")


def all_waiting(node: Node) -> list[Node]:
    """The nodes of the tree under node (node included) that wait for a human, subproblems first (those set aside
    left out: their questions matter to nothing applied)."""
    return [n for c in in_use(node) for n in all_waiting(c)] + ([node] if waiting(node) else [])


def waiting_in(node: Node) -> Node | None:
    """The node of the tree that waits for a human, if any (subproblems first, those set aside left out)."""
    for child in in_use(node):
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


def in_use(node: Node) -> list[Node]:
    """The subproblems of node that are not set aside."""
    return [c for c in node.children if not state.unused(c)]


def split_aside(node: Node) -> attempts.Attempt | None:
    """The latest split that did not replace the solution, while it may still (reconsider): None when the latest
    split is the solution, or there is none."""
    now = attempts.current(node)
    for a in reversed(attempts.all_of(node)):
        if a.info.get("action") in ("decompose", "extract"):
            return None if now is not None and a.number == now.number else a
    return None


def set_aside(node: Node) -> list[str]:
    """When node is done: its subproblems that neither its solution nor a split kept aside applies are set aside
    (state.json's unused, and the log), and those applied again are taken back. A subproblem set aside stays in
    its folder (an attempt restored may apply it again), is not solved, is not offered as a template, and goes to
    the shared library only as any solved subproblem does (solved and reviewed). Returns the names newly set aside."""
    used = {c.template_name for c in spec.applied(node)}
    if (kept := split_aside(node)) is not None:
        used |= {c.template_name for c in spec.applied(node, kept.code)}
    unused = [c.path.name for c in node.children if c.template_name not in used]
    before = state.load(node).unused
    state.update(node, lambda s: setattr(s, "unused", unused))
    new = [n for n in unused if n not in before]
    if new:
        node.log(f"## Set aside (not applied): {', '.join(new)}\nThey stay in sub/, are not solved and not offered "
                 f"as templates; an attempt restored that applies one takes it back.")
    return new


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
