"""Mistakes in a node that no test would point at: its interface, its examples, its solution.

Errors make the examples meaningless (an input atom of a predicate that is not an input, an expected atom that is
not an output, a solution that defines its own input); warnings are likely mistakes (a predicate used and never
defined, examples that cannot reject a solution that accepts too much).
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
        elif s.ast_type == ast.ASTType.External:  # #external query(t): set from outside (incremental solving)
            heads |= {p for p in templates.predicates(str(s.atom) + ".") if p[1] is not None}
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
    given: set = set()  # the input predicates (name, arity) that some example gives facts of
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
        given |= {asp.signature_of_atom(a) for a in facts}
        for output in [*spec.contains, *spec.rejects, *(spec.all or [])]:
            _atoms_of(output, outputs, where, "an output", issues)
        if spec.all and len(spec.all) > 1 and all(len(o) == 1 for o in spec.all):
            issues.append(Issue(WARNING, where, f"all: {len(spec.all)} answer sets of one atom each (an item of 'all' "
                                                f"is one answer set): if they are the atoms of one answer set, write "
                                                f"them in one item, \"a(1). b(2).\""))
        for key in ("brave", "cautious", "never"):
            _atoms_of(getattr(spec, key), outputs, f"{where} ({key})", "an output", issues, WARNING)
    if kind == EXAMPLES and (never := sorted(inputs - given)):
        # in nono, compute_domains given the clues as inputs late, its examples none: what it does with them untested
        issues.append(Issue(WARNING, EXAMPLES, f"no example gives facts of {', '.join(_sig(p) for p in never)}: what "
                                               f"the program does with {'it' if len(never) == 1 else 'them'} is untested"))
    if not rejecting and kind == EXAMPLES:
        issues.append(Issue(WARNING, EXAMPLES, "no example can reject a solution that accepts too much: add sat: "
                                               "false, rejects, models (with a maximum), all, optimum, cautious or "
                                               "never"))




def _solution(node: Node, code: str | None, inputs: set, outputs: set, issues: list[Issue]) -> None:
    if code is None:
        return
    try:
        templates.statements(code)
        program = templates.expand(node, code)
        heads, used = defined_and_used(program)
    except ValueError as e:
        issues.append(Issue(ERROR, "solution.lp", str(e)))
        return
    for line in asp.DIRECTIVE.findall(code):
        found, refused = asp.parse_options(line)
        for why in refused:
            issues.append(Issue(ERROR, "solution.lp", f"%! clingo: {why}"))
        if found:
            issues.append(Issue(WARNING, "solution.lp", f"`%! clingo:{line}` is the older way: write each option as a "
                                                        f"fact, " + " ".join(_as_suggestion(o) for o in found)))
    for conflict in templates.option_conflicts(code):
        issues.append(Issue(WARNING, "solution.lp", f"clingo option {conflict} (by the program and the templates it "
                                                    f"applies): left to clingo's default. Suggest the one you want "
                                                    f"at a higher priority, as `__clingo_option__(\"--opt-strategy\", "
                                                    f"\"usc\", 1, 1).`"))
    if asp.preferred(program):
        issues += [Issue(ERROR, "solution.lp", why) for why in preferred_errors(program)]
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
    for name, p in templates.undeclared_reads(code):
        issues.append(Issue(WARNING, "solution.lp", f'the template "{name}" reads {_sig(p)} without declaring it '
                                                    f"(__input__) or defining it: in a template that declares its "
                                                    f"interface, every other predicate is its own, so nothing "
                                                    f"defines it there. Declare it __input__ (what the program or "
                                                    f"another step defines), or define it inside"))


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
    atom outside the recursion that holds it (`step(N)`). Of an incremental program, the base part only: a step's
    rules are grounded once per horizon, their parameter a number (from t-1 to t is no recursion)."""
    code = asp.base_part(code)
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


def _hidden(root: Node, issues: list[Issue]) -> None:
    """The hidden templates: a list of names or patterns, each matching some template."""
    value = root.meta.get(templates.HIDE)
    if value is None:
        return
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        issues.append(Issue(ERROR, "problem.md", f"{templates.HIDE}: expected a list of template names or patterns, "
                                                 f'e.g. ["@dumbo/reachable nodes", "@dumbo/guess*"]'))
        return
    names = templates.all_names()
    for pattern in value:
        if not any(fnmatch.fnmatchcase(n, pattern) for n in names):
            issues.append(Issue(WARNING, "problem.md", f"{templates.HIDE}: {pattern!r} matches no template "
                                                       f"(tiger templates lists them)"))


def _as_suggestion(option: str) -> str:
    """`--opt-strategy=usc` as dumbo-asp's `__clingo_option__("--opt-strategy", "usc").`"""
    name, _, value = option.partition("=")
    return f'`__clingo_option__("{name}"' + (f', "{value}"' if value else "") + ").`"


def preferred_errors(program: str) -> list[str]:
    """Why a program that declares `__preferred__.` cannot keep its preferred answer sets (as dumbo-asp's tests have
    it): no #heuristic to prefer by, or a part clingo's domRec does not take."""
    why = []
    if not re.search(r"#heuristic\b", program):
        why.append("`__preferred__.` keeps the answer sets preferred by the #heuristic directives, and there is none: "
                   "add one (`#heuristic p(X). [1,false]` keeps those whose p atoms are subset-minimal), or remove "
                   "`__preferred__.`")
    if re.search(r":~|#minimi[sz]e\b|#maximi[sz]e\b", program):
        why.append("`__preferred__.` does not go with weak constraints: prefer with #heuristic, or optimize with weak "
                   "constraints, not both")
    if asp.incremental(program):
        why.append("`__preferred__.` does not go with incremental parts (#program step/check)")
    return why


def lint(node: Node, code: str | None = None, holdout: bool = False) -> list[Issue]:
    """The issues of node; of code as its solution, when given. The holdout instances only with holdout: the agent
    sees the issues, and must not see those."""
    issues: list[Issue] = []
    interface = _interface(node, issues)
    if interface is None:
        return issues
    _hidden(node, issues)
    given = node.meta.get("clingo")
    for why in asp.parse_options(" ".join(map(str, given)) if isinstance(given, list) else str(given or ""))[1]:
        issues.append(Issue(ERROR, "problem.md", f"clingo: {why}"))
    _examples(node, *interface, issues)
    if holdout:
        _examples(node, *interface, issues, kind=HOLDOUT)
    _solution(node, node.solution if code is None else code, *interface, issues)
    return issues


def solution_errors(node: Node, code: str) -> list[Issue]:
    """The errors of code as node's solution (not those of the examples)."""
    return [i for i in lint(node, code) if i.level == ERROR and i.where == "solution.lp"]
