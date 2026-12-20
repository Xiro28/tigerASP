"""Which constraints of a solution its examples test: each integrity constraint and weak constraint of the
solution is removed in turn, and the examples are run again. When they all still pass, no example tests that
constraint: the other rules imply it, or the examples are too weak to notice a solution without it (one that accepts
too much, or optimizes something else). An implied constraint may still be worth keeping: it cuts the search. Each
untested constraint is then compared by the size of the search (clingo's conflicts and choices, every answer set) on
each example, with it and without it: one whose removal makes some search PRUNES times larger cuts the search, and
is no longer untested.

Only the solution's own statements are removed, not the rules of the templates it applies.
"""

import hashlib
import json

from clingo import ast

from tiger import asp, attempts, checks, templates
from tiger.node import Node


def removable(statement) -> bool:
    """An integrity constraint (`:- body.`) or a weak constraint / #minimize element."""
    if statement.ast_type == ast.ASTType.Minimize:
        return True
    if statement.ast_type != ast.ASTType.Rule:
        return False
    head = statement.head
    return head.ast_type == ast.ASTType.Literal and head.atom.ast_type == ast.ASTType.BooleanConstant \
        and not head.atom.value


PRUNES = 2.0  # a constraint cuts the search when some example's search is this many times larger without it
LEAST_EFFORT = 50  # ... and larger than this (conflicts and choices): tiny searches tell nothing


def untested(node: Node) -> list[str]:
    """The constraints of node's solution whose removal no example notices, and that do not cut the search; [] when
    the solution does not pass all its examples (there is nothing to compare with)."""
    return _split(node)[0]


def _pruning(node: Node, code: str, statements, constraints: list[str]) -> dict[str, str]:
    """Of constraints (untested), those that cut the search of some example: each with how much, as text."""
    if not constraints:
        return {}
    inputs = [(e.name, e.input.read_text()) for e in node.examples if e.input is not None and e.input.exists()]
    try:
        whole = templates.expand(node, code)
    except ValueError:
        return {}
    efforts = {name: asp.effort(whole + "\n" + facts + "\n", options=checks.OPTN) for name, facts in inputs}
    found = {}
    for constraint in constraints:
        if ":~" in constraint or constraint.startswith("#minimize"):  # a preference: no part of the search to cut
            continue
        rest = "\n".join(str(t) for t in statements if str(t) != constraint) + "\n"
        try:
            program = templates.expand(node, rest)
        except ValueError:
            continue
        for name, facts in inputs:
            with_it = efforts[name]
            if with_it is None or with_it == float("inf"):
                continue
            without = asp.effort(program + "\n" + facts + "\n", options=checks.OPTN)
            if without is None or without < LEAST_EFFORT or without < PRUNES * max(with_it, 1):
                continue
            found[constraint] = (f"{name}: the search does not end in {asp.EFFORT_TIMEOUT:g}s without it, "
                                 f"{with_it} conflicts and choices with it" if without == float("inf") else
                                 f"{name}: {without} conflicts and choices without it, {with_it} with it")
            break
    return found


MUTANT_FACTOR = 5  # a mutant's time limit on an example: this many times the solution's slowest example ...
MUTANT_FLOOR = 3.0  # ... and never less than this (seconds)


def _split(node: Node) -> tuple[list[str], dict[str, str]]:
    """The untested constraints of node's solution, and the ones that cut the search (with how much)."""
    code = node.solution
    if code is None:
        return [], {}
    outcomes = checks.check_all(node)
    if not any(o.ok for o in outcomes) or not all(o.ok or o.status == checks.SKIP for o in outcomes):
        return [], {}
    try:
        statements = templates.statements(code)
    except ValueError:
        return [], {}
    found = []
    # a mutant is told apart at its first failing example; one that takes far longer than the solution on an
    # example is told apart too (as a timeout always was), so it is not waited for to the example's own limit
    slowest = max((o.seconds for o in outcomes if o.status != checks.SKIP), default=0.0)
    limit = min(max(MUTANT_FLOOR, MUTANT_FACTOR * slowest),
                min((checks.spec_of(e).timeout for e in node.examples), default=MUTANT_FLOOR))
    for i, s in enumerate(statements):
        if not removable(s):
            continue
        mutant = "\n".join(str(t) for j, t in enumerate(statements) if j != i) + "\n"
        if all(o.ok or o.status == checks.SKIP
               for o in checks.check_all(node, code=mutant, until_failure=True, timeout=limit)):
            found.append(str(s))
    cuts = _pruning(node, code, statements, found)
    return [c for c in found if c not in cuts], cuts


def _key(node: Node, code: str) -> str:
    """What the result depends on: the solution, the examples, and the templates it applies (their expansion)."""
    digest = hashlib.sha256(code.encode())
    for e in node.examples:
        for f in (e.input, e.expect):
            if f is not None:
                digest.update(f.name.encode() + f.read_bytes())
    try:
        digest.update(templates.expand(node, code).encode())
    except ValueError:
        pass
    return digest.hexdigest()


def untested_cached(node: Node) -> list[str]:
    """untested, kept in the current attempt (attempts/NNN/mutants.json) while the solution and examples stay."""
    return _split_cached(node)[0]


def pruning_cached(node: Node) -> dict[str, str]:
    """The constraints no example tests that cut the search (implied, kept for speed), each with how much."""
    return _split_cached(node)[1]


def _split_cached(node: Node) -> tuple[list[str], dict[str, str]]:
    attempt = attempts.current(node)
    if attempt is None:
        return _split(node)
    key = _key(node, attempt.code)
    file = attempt.path / "mutants.json"
    if file.exists():
        saved = json.loads(file.read_text())
        if saved.get("key") == key and "pruning" in saved:
            return saved["untested"], saved["pruning"]
    found, cuts = _split(node)
    file.write_text(json.dumps({"key": key, "untested": found, "pruning": cuts}, indent=1))
    return found, cuts
