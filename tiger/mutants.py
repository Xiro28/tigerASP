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
import time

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


def _pruning(node: Node, code: str, statements, constraints: list[str],
             deadline: float | None = None) -> tuple[dict[str, str], set[str]]:
    """Of constraints (untested), those that cut the search of some example: each with how much, as text; and those
    that could not be compared before deadline (time.monotonic), of which nothing can be said."""
    def left() -> float:
        return asp.EFFORT_TIMEOUT if deadline is None else min(asp.EFFORT_TIMEOUT, deadline - time.monotonic())
    if not constraints:
        return {}, set()
    inputs = [(e.name, e.input.read_text()) for e in node.examples if e.input is not None and e.input.exists()]
    try:
        whole = templates.expand(node, code)
    except ValueError:
        return {}, set()
    efforts, took, short = {}, {}, set()  # short: the inputs on which the time was cut
    for name, facts in inputs:
        seconds, began = left(), time.monotonic()
        efforts[name] = asp.effort(whole + "\n" + facts + "\n", seconds, checks.OPTN) if seconds > 0 else float("inf")
        took[name] = time.monotonic() - began
        if efforts[name] == float("inf") and seconds < asp.EFFORT_TIMEOUT:
            short.add(name)
    found, unknown = {}, set()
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
            if name in short:
                unknown.add(constraint)
            if with_it is None or with_it == float("inf"):
                continue
            seconds = left()
            without = asp.effort(program + "\n" + facts + "\n", seconds, checks.OPTN) if seconds > 0 else float("inf")
            if without == float("inf") and seconds < max(PRUNES * took[name], 1.0):  # stopped too early to tell
                unknown.add(constraint)
                continue
            if without is None or without < LEAST_EFFORT or without < PRUNES * max(with_it, 1):
                continue
            found[constraint] = (f"{name}: the search does not end in {round(seconds, 1):g}s without it, "
                                 f"{with_it} conflicts and choices with it" if without == float("inf") else
                                 f"{name}: {without} conflicts and choices without it, {with_it} with it")
            break
    return found, unknown - set(found)


MUTANT_FACTOR = 5  # a mutant's time limit on an example: this many times the solution's slowest example ...
MUTANT_FLOOR = 3.0  # ... and never less than this (seconds)


def _split(node: Node, outcomes: list | None = None, seconds: float | None = None) -> tuple[list[str], dict[str, str]]:
    """The untested constraints of node's solution, and the ones that cut the search (with how much). outcomes: those of
    the examples, when known. seconds: for all of it; a constraint not reached by then is in neither."""
    deadline = None if seconds is None else time.monotonic() + seconds
    code = node.solution
    if code is None:
        return [], {}
    outcomes = checks.check_all(node) if outcomes is None else outcomes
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
        if deadline is not None:
            if (left := deadline - time.monotonic()) <= 0:
                break
            limit = min(limit, left)
        mutant = "\n".join(str(t) for j, t in enumerate(statements) if j != i) + "\n"
        if all(o.ok or o.status == checks.SKIP
               for o in checks.check_all(node, code=mutant, until_failure=True, timeout=limit)):
            found.append(str(s))
    cuts, unknown = _pruning(node, code, statements, found, deadline)
    return [c for c in found if c not in cuts and c not in unknown], cuts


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
