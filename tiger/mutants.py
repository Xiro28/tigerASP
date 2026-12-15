"""Which constraints of a solution its examples test: each integrity constraint and weak constraint of the
solution is removed in turn, and the examples are run again. When they all still pass, no example tests that
constraint: it is not needed, or the examples are too weak to notice a solution without it (one that accepts too
much, or optimizes something else).

Only the solution's own statements are removed, not the rules of the templates it applies.
"""

import hashlib
import json

from clingo import ast

from tiger import attempts, checks, templates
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


def untested(node: Node, timeout: float | None = None) -> list[str]:
    """The constraints of node's solution whose removal no example notices; [] when the solution does not pass all
    its examples (there is nothing to compare with)."""
    code = node.solution
    if code is None:
        return []
    outcomes = checks.check_all(node, timeout)
    if not any(o.ok for o in outcomes) or not all(o.ok or o.status == checks.SKIP for o in outcomes):
        return []
    try:
        statements = templates.statements(code)
    except ValueError:
        return []
    found = []
    for i, s in enumerate(statements):
        if not removable(s):
            continue
        mutant = "\n".join(str(t) for j, t in enumerate(statements) if j != i) + "\n"
        if all(o.ok or o.status == checks.SKIP for o in checks.check_all(node, timeout, code=mutant)):
            found.append(str(s))
    return found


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
    attempt = attempts.current(node)
    if attempt is None:
        return untested(node)
    key = _key(node, attempt.code)
    file = attempt.path / "mutants.json"
    if file.exists():
        saved = json.loads(file.read_text())
        if saved.get("key") == key:
            return saved["untested"]
    found = untested(node)
    file.write_text(json.dumps({"key": key, "untested": found}, indent=1))
    return found
