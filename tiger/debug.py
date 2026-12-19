"""Debug messages: dumbo-asp's `__debug__` atoms, assertions that do not kill an answer set.

A rule with a `__debug__("text", term, ...)` head says that something unexpected holds; dumbo-asp's debugging
templates (`@dumbo/debug expected some instances (arity N)`, ...) and the guaranteed variants of its closures derive
them, and a program may write its own. Template expansion keeps the name `__debug__` (every other local predicate
gets a prefix), so an assertion written in a subproblem fires in the parent that applies it: feedback across levels.

tiger reads them in every check (each example's messages, shown with its outcome), in run, and on an example with no
answer set in the answer set of the rules without their constraints (with the expected output when there is one).
At check time only, tiger adds its own (TIGER_MARK): an input of a template call that has no facts on the example.
"""

import clingo

from tiger import templates
from tiger.node import Node

PREFIX = "__debug__("
TIGER_MARK = "tiger: "  # tiger's own messages, from call_checks: shown with failing examples only
SHOWN = 3  # messages shown per example


def message(atom: str) -> str:
    """The text of a __debug__ atom: its arguments joined, strings as they are."""
    try:
        symbol = clingo.parse_term(atom)
    except RuntimeError:
        return atom
    return "".join(a.string if a.type == clingo.SymbolType.String else str(a) for a in symbol.arguments).strip()


def messages(atoms: list[str]) -> list[str]:
    """The debug messages of an answer set, each once, in order."""
    found: list[str] = []
    for a in atoms:
        if a.startswith(PREFIX) and (m := message(a)) not in found:
            found.append(m)
    return found


def shown(found: list[str], failing: bool) -> list[str]:
    """The messages worth showing with an outcome: the program's own always, tiger's own on a failing example."""
    kept = [m for m in found if failing or not m.startswith(TIGER_MARK)]
    lines = [f"debug: {m}" for m in kept[:SHOWN]]
    return lines + ([f"debug: ... and {len(kept) - SHOWN} more"] if len(kept) > SHOWN else [])


def _arity(signature: str) -> int | None:
    name = signature.split(":")[0].strip()
    _, _, arity = name.partition("/")
    return int(arity) if arity.isdigit() else None


def call_checks(node: Node, code: str) -> str:
    """Rules added at check time (never to the solution): for each input of a template call in code mapped to a
    predicate of the program, a debug message when that predicate has no facts on the example (in nono, a line
    template fed nothing because the columns were derived under another name)."""
    try:
        calls = templates.calls(code)
    except ValueError:
        return ""
    if not calls:
        return ""
    known = {}
    for i in templates.catalogue(node, hidden=True):  # once: it reads the whole tree
        for n_ in (*i.names, i.guaranteed):
            if n_:
                known[n_] = i
    rules, n = [], 0
    for name, pairs in calls:
        info = known.get(name) if name else None
        if info is None or info.topic == "debugging":
            continue
        inputs = {s.split("/")[0].strip(): _arity(s) for s in info.inputs}
        for theirs, mine in pairs:
            arity = inputs.get(theirs or "")
            if not mine or arity is None or mine.startswith("__"):
                continue
            n += 1
            args = "(" + ",".join("_" for _ in range(arity)) + ")" if arity else ""
            rules.append(f"__tiger_some_{n} :- {mine}{args}.")
            rules.append(f'__debug__("{TIGER_MARK}{name} reads its {theirs}/{arity} from {mine}/{arity}, which has '
                         f'no atom on this input") :- not __tiger_some_{n}.')
    return "\n".join(rules) + ("\n" if rules else "")
