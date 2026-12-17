"""Mistakes in a node that no test would point at: its interface, its examples, its solution, its subproblems.

Errors make the examples meaningless (an input atom of a predicate that is not an input, an expected atom that is
not an output, a solution that defines its own input); warnings are likely mistakes (a predicate used and never
defined, a subproblem not applied, examples that cannot reject a solution that accepts too much).
"""

import re
import fnmatch
from dataclasses import dataclass

import clingo
from clingo import ast

from tiger import asp, checks, templates
from tiger.node import EXAMPLES, HOLDOUT, Node

ERROR, WARNING = "error", "warning"


@dataclass
class Issue:
    level: str
    where: str
    text: str

    def line(self) -> str:
        return f"{self.level}: {self.where}: {self.text}"


def _sig(p: tuple[str, int]) -> str:
    return f"{p[0]}/{p[1]}"


def _head_atoms(head) -> list:
    """The atoms a head may derive (not the conditions of its elements)."""
    t = head.ast_type
    if t == ast.ASTType.Literal:
        return [head.atom] if head.atom.ast_type == ast.ASTType.SymbolicAtom else []
    if t in (ast.ASTType.Aggregate, ast.ASTType.Disjunction):  # choice, disjunction
        return [e.literal.atom for e in head.elements if e.literal.atom.ast_type == ast.ASTType.SymbolicAtom]
    if t == ast.ASTType.HeadAggregate:
        return [e.condition.literal.atom for e in head.elements
                if e.condition.literal.atom.ast_type == ast.ASTType.SymbolicAtom]
    return []


def _predicate(atom) -> tuple[str, int] | None:
    symbol = atom.symbol
    if symbol.ast_type == ast.ASTType.Pool:  # p(a;b): a pool of atoms of the same predicate
        symbol = symbol.arguments[0]
    if symbol.ast_type == ast.ASTType.Function and symbol.name:
        return symbol.name, len(symbol.arguments)
    if symbol.ast_type == ast.ASTType.SymbolicTerm and symbol.symbol.type == clingo.SymbolType.Function:
        return symbol.symbol.name, 0
    return None


def defined_and_used(code: str) -> tuple[set, set]:
    """The predicates code derives (heads) and those it reads (anywhere else)."""
    heads, everything = set(), set()
    for s in templates.statements(code):
        if s.ast_type == ast.ASTType.Rule:
            heads |= {p for p in map(_predicate, _head_atoms(s.head)) if p}
        everything |= {p for p in templates.predicates(str(s)) if p[1] is not None}
    return heads, everything - heads


def _interface(node: Node, issues: list[Issue]) -> tuple[set, set] | None:
    where = "problem.md"
    found = []
    for key in ("input", "output"):
        value = node.meta.get(key, [])
        if not isinstance(value, list):
            issues.append(Issue(ERROR, where, f"{key}: expected a list of predicates, e.g. [node/1, edge/2]"))
            return None
        sigs = set()
        for s in value:
            try:
                sigs.add(asp.signature(str(s)))
            except ValueError as e:
                issues.append(Issue(ERROR, where, str(e)))
        found.append(sigs)
    inputs, outputs = found
    for p in sorted(inputs & outputs):
        issues.append(Issue(ERROR, where, f"{_sig(p)} is both an input and an output"))
    return inputs, outputs


def _atoms_of(atoms: list[str], allowed: set, where: str, what: str, issues: list[Issue], level: str = ERROR) -> None:
    wrong = sorted({asp.predicate(a) for a in atoms} - allowed)
    if wrong:
        issues.append(Issue(level, where, f"atoms of {', '.join(map(_sig, wrong))}, which is not {what}"))


def _examples(node: Node, inputs: set, outputs: set, issues: list[Issue], kind: str = EXAMPLES) -> None:
    folder = node.path / kind
    examples = node.holdout if kind == HOLDOUT else node.examples
    if not examples:
        if kind == EXAMPLES:
            issues.append(Issue(WARNING, EXAMPLES, "no examples: nothing can be tested"))
        return
    names = {e.name for e in examples}
    for f in sorted(folder.iterdir()) if folder.is_dir() else []:
        if f.name.endswith(".in.lp"):
            continue
        if not f.name.endswith(".expect.yaml"):
            issues.append(Issue(WARNING, f"{kind}/{f.name}", "not read: an example is NAME.in.lp and NAME.expect.yaml"))
        elif f.name.removesuffix(".expect.yaml") not in names:
            issues.append(Issue(WARNING, f"{kind}/{f.name}", "not part of an example (no matching NAME.in.lp)"))
    rejecting = False
    for e in examples:
        where = f"{kind}/{e.name}"
        try:
            spec = checks.spec_of(e)
            facts = asp.parse_atoms(e.input.read_text())
        except ValueError as error:
            issues.append(Issue(ERROR, where, str(error)))
            continue
        if spec.empty:
            issues.append(Issue(WARNING, where, f"no expectations (no {e.name}.expect.yaml)"))
        rejecting |= spec.rejecting
        for c in checks.contradictions(spec):
            issues.append(Issue(ERROR, where, f"expectations that contradict each other: {c}"))
        _atoms_of(facts, inputs, where + ".in.lp", "an input", issues)
        for output in [*spec.contains, *spec.rejects, *(spec.all or [])]:
            _atoms_of(output, outputs, where, "an output", issues)
        if spec.all and len(spec.all) > 1 and all(len(o) == 1 for o in spec.all):
            issues.append(Issue(WARNING, where, f"all: {len(spec.all)} answer sets of one atom each (an item of 'all' "
                                                f"is one answer set): if they are the atoms of one answer set, write "
                                                f"them in one item, \"a(1). b(2).\""))
        for key in ("brave", "cautious", "never"):
            _atoms_of(getattr(spec, key), outputs, f"{where} ({key})", "an output", issues, WARNING)
    if not rejecting and kind == EXAMPLES:
        issues.append(Issue(WARNING, EXAMPLES, "no example can reject a solution that accepts too much: add sat: false, "
                                               "rejects, models (with a maximum), all, optimum, cautious or never"))


LONG = 30  # rules: more than this in one solution is hard to read at once


def size(code: str) -> tuple[int, int, int]:
    """(rules, template calls, predicates) of a program as written, not expanded; ValueError when it does not
    parse. A rule is any statement but #show and a template call: a fact, a rule, a constraint, a weak one."""
    rules = calls = 0
    for s in templates.statements(code):
        if s.ast_type not in (ast.ASTType.Rule, ast.ASTType.Minimize):
            continue  # comments, #show, #program, ...
        if s.ast_type == ast.ASTType.Rule and s.head.ast_type == ast.ASTType.Literal \
                and s.head.atom.ast_type == ast.ASTType.SymbolicAtom \
                and s.head.atom.symbol.ast_type == ast.ASTType.Function and s.head.atom.symbol.name == templates.APPLY:
            calls += 1
        else:
            rules += 1
    named = {p for p in templates.predicates(code) if p[0] != templates.APPLY and p[1] is not None}
    return rules, calls, len(named)


def _solution(node: Node, code: str | None, inputs: set, outputs: set, issues: list[Issue]) -> None:
    if code is None:
        return
    try:
        templates.statements(code)
        rules, _, _ = size(code)
        if rules > LONG:
            issues.append(Issue(WARNING, "solution.lp", f"{rules} rules: long to read at once; a part said twice "
                                                        f"(for rows and for columns, say) or a separate concern "
                                                        f"could be a subproblem, applied where it is needed"))
        program = templates.expand(node, code)
        heads, used = defined_and_used(program)
    except ValueError as e:
        issues.append(Issue(ERROR, "solution.lp", str(e)))
        return
    for element in sums_of_one_term(code):
        issues.append(Issue(WARNING, "solution.lp", f"`#sum {{ {element} }}` adds each distinct value once: two elements "
                                                    f"with the same weight count once. Write `#sum {{ "
                                                    f"{distinct(element)} }}`: after the weight, the variables of the "
                                                    f"condition that tell the elements apart (never a variable that "
                                                    f"is not in the condition: it would be unsafe)"))
    for p in sorted(heads & inputs):
        issues.append(Issue(ERROR, "solution.lp", f"defines {_sig(p)}, an input: the examples give it"))
    for p in sorted(used - heads - inputs):
        if not p[0].startswith("__"):
            issues.append(Issue(WARNING, "solution.lp", f"{_sig(p)} is used but never defined (nor an input)"
                                                        + _other_arity(p, inputs | heads)))
    for p in sorted(outputs - heads):
        issues.append(Issue(WARNING, "solution.lp", f"the output {_sig(p)} is never defined"))
    if node.parent is not None:
        _as_template(node, code, inputs, issues)
    applied = set(templates.CALLED.findall(code))
    for child in node.children:
        if child.template_name not in applied:
            issues.append(Issue(WARNING, "solution.lp", f"the subproblem {child.template_name} is not applied"))


SUM = re.compile(r"#sum\+?\s*\{([^{}]*)\}")


def distinct(element: str) -> str:
    """The element with the variables of its condition after the weight, anonymous ones named: `N : e(X,_,N)`
    becomes `N,X,V1 : e(X,V1,N)`."""
    weight, condition = (s.strip() for s in element.split(":", 1))
    fresh = iter(f"V{i}" for i in range(1, 100))  # an anonymous variable may be what tells two elements apart
    named = re.sub(r"(?<![\w'])_(?![\w'])", lambda m: next(fresh), condition)
    if named != condition:  # the anonymous ones, named: the others are usually bound outside (global)
        return f"{','.join([weight, *re.findall(r'(?<![\w])V[0-9]+', named)])} : {named}"
    names = []
    for v in re.findall(r"(?<![\w'])([A-Z][A-Za-z0-9_']*)", condition):
        if v != weight and v not in names:
            names.append(v)
    return f"{','.join([weight, *names])} : {condition}"


def _variables(term) -> set[str]:
    found = set()
    term.visit(lambda x: found.add(x.name) if x.ast_type == ast.ASTType.Variable else None) if hasattr(term, "visit") \
        else None
    if not found:
        found = set(re.findall(r"(?<![\w'])([A-Z][A-Za-z0-9_']*)", str(term)))
    return found


def unbounded_recursion(code: str) -> list[str]:
    """Recursive rules that compute a number (`L = R+M`) with nothing to bound it: each round derives a bigger one
    (a longer walk around a cycle), so grounding never ends. A bound is a comparison of the number (`L <= D`), or an
    atom outside the recursion that holds it (`step(N)`)."""
    try:
        rules = [s for s in templates.statements(code) if s.ast_type == ast.ASTType.Rule]
    except Exception:
        return []
    reads: dict = {}
    for r in rules:
        body = {_predicate(l.atom) for l in r.body
                if l.ast_type == ast.ASTType.Literal and l.atom.ast_type == ast.ASTType.SymbolicAtom}
        for h in filter(None, map(_predicate, _head_atoms(r.head))):
            reads.setdefault(h, set()).update(filter(None, body))

    def reaches(a, b) -> bool:
        seen, todo = set(), [a]
        while todo:
            for q in reads.get(todo.pop(), ()):
                if q == b:
                    return True
                if q not in seen:
                    seen.add(q)
                    todo.append(q)
        return False

    bounding = {ast.ComparisonOperator.LessThan, ast.ComparisonOperator.LessEqual,
                ast.ComparisonOperator.GreaterThan, ast.ComparisonOperator.GreaterEqual}
    found = []
    for r in rules:
        heads = set(filter(None, map(_predicate, _head_atoms(r.head))))
        atoms = [l.atom for l in r.body if l.ast_type == ast.ASTType.Literal and l.sign == ast.Sign.NoSign
                 and l.atom.ast_type == ast.ASTType.SymbolicAtom]
        recursive = [a for a in atoms if (q := _predicate(a)) and any(reaches(q, h) or q == h for h in heads)]
        if not recursive:
            continue
        computed, bounded = set(), set()
        for l in r.body:
            if l.ast_type != ast.ASTType.Literal or l.atom.ast_type != ast.ASTType.Comparison:
                continue
            c = l.atom
            for g in c.guards:
                sides = (c.term, g.term)
                if g.comparison == ast.ComparisonOperator.Equal:
                    for x, y in (sides, sides[::-1]):
                        if x.ast_type == ast.ASTType.Variable and y.ast_type == ast.ASTType.BinaryOperation:
                            computed.add(x.name)
                elif g.comparison in bounding:
                    bounded |= _variables(c.term) | _variables(g.term)
        for a in atoms:
            if a not in recursive:
                bounded |= _variables(a)
        in_head = set().union(*(_variables(h) for h in _head_atoms(r.head))) if heads else set()
        loose = (computed & in_head) - bounded
        for h in _head_atoms(r.head):  # t(N+1) :- t(N).
            for arg in getattr(h.symbol, "arguments", []):
                if arg.ast_type == ast.ASTType.BinaryOperation and not _variables(arg) & bounded:
                    loose.add(str(arg))
        if loose and not (computed & bounded):
            found.append(f"`{' '.join(str(r).split())}`: {', '.join(sorted(loose))} grows with each step of the "
                         f"recursion and nothing bounds it")
    return found


def sums_of_one_term(code: str) -> list[str]:
    """The elements of #sum aggregates whose tuple is the weight alone: equal weights would count once."""
    found = []
    for body in SUM.findall("\n".join(line.split("%")[0] for line in code.splitlines())):
        for element in body.split(";"):
            terms = element.split(":")[0].strip()
            if terms and "," not in terms and (e := " ".join(element.split())) not in found:
                found.append(e)
    return found


def _other_arity(p: tuple[str, int], known: set) -> str:
    """When p has the name of a known predicate with another arity: a wrong number of arguments, said so."""
    others = sorted(_sig(q) for q in known if q[0] == p[0] and q[1] != p[1])
    return (f": it has {p[1]} arguments, but {' and '.join(others)} is the one that exists (a wrong number of "
            f"arguments)") if others else ""


def _as_template(node: Node, code: str, inputs: set, issues: list[Issue]) -> None:
    """The solution as its parent gets it: its helpers made local. A predicate that only a template it applies defines,
    and that the call does not map, keeps its name there while the solution reads it as local: never defined."""
    try:
        heads, used = defined_and_used(templates.expand(node, templates.template_body(node, code)))
    except ValueError as e:
        issues.append(Issue(ERROR, "solution.lp", f"as a template: {e}"))
        return
    for p in sorted(used - heads - inputs):
        if p[0].startswith("__") and (p[0][2:], p[1]) in heads:
            issues.append(Issue(ERROR, "solution.lp", f"as a template, {_sig((p[0][2:], p[1]))} is read as local but "
                                                      f"defined by an applied template under its own name: map it in "
                                                      f"the call, e.g. ({p[0][2:]}, {p[0][2:]}_)"))
        elif p[0].startswith("__"):
            q = (p[0][2:], p[1])
            issues.append(Issue(ERROR, "solution.lp", f"as a template, {_sig(q)} is never defined"
                                                      + _other_arity(q, inputs | {(h[0].lstrip("_"), h[1]) for h in heads})))


def _hidden(root: Node, issues: list[Issue]) -> None:
    """The hidden templates of the tree: a list of names or patterns, each matching some template."""
    value = root.meta.get(templates.HIDE)
    if value is None:
        return
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        issues.append(Issue(ERROR, "problem.md", f"{templates.HIDE}: expected a list of template names or patterns, "
                                                 f'e.g. ["@dumbo/reachable nodes", "lib/*"]'))
        return
    names = templates.all_names(root)
    for pattern in value:
        if not any(fnmatch.fnmatchcase(n, pattern) for n in names):
            issues.append(Issue(WARNING, "problem.md", f"{templates.HIDE}: {pattern!r} matches no template "
                                                       f"(tiger templates lists them)"))


def lint(node: Node, code: str | None = None, holdout: bool = False) -> list[Issue]:
    """The issues of node; of code as its solution, when given. The holdout instances only with holdout: the agent
    sees the issues, and must not see those."""
    issues: list[Issue] = []
    interface = _interface(node, issues)
    if interface is None:
        return issues
    if node.parent is None:
        _hidden(node, issues)
    _examples(node, *interface, issues)
    if holdout:
        _examples(node, *interface, issues, kind=HOLDOUT)
    _solution(node, node.solution if code is None else code, *interface, issues)
    return issues


def solution_errors(node: Node, code: str) -> list[Issue]:
    """The errors of code as node's solution (not those of the examples)."""
    return [i for i in lint(node, code) if i.level == ERROR and i.where == "solution.lp"]
