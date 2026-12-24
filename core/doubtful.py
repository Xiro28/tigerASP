"""What runs, but seldom says what was meant, from the parsed rules (AST), without the LLM: a choice no number can satisfy, one
choice for all the cases in place of one each, a choice that took nothing, a total that counts equal values once. Lines are
those of the encoding."""

import re
from dataclasses import dataclass

import clingo
from clingo import ast

from core.asp import statements, variables
from core.causes import C, T, head_atoms, line, number_of, quoted

SAID = 4  # said of each kind
SUMS = (ast.AggregateFunction.Sum, ast.AggregateFunction.SumPlus)
ATOMS = 20_000  # atoms of an answer set in which equal tuples are looked for; with more, nothing is said


@dataclass
class Tuple:
    """A tuple of a total, and the conditions that give its cases."""

    statement: object
    what: str
    terms: list
    conditions: list
    outside: set  # the variables the rest of the rule fixes

    def texts(self) -> list[str]:
        """The conditions, with a name for each _."""
        count = iter(range(10_000))
        return [re.sub(r"(?<![\w'])_(?![\w'])", lambda _: f"Any__{next(count)}", str(c)) if "not " not in str(c) else str(c) for c in self.conditions]

    def lost(self) -> list[str]:
        """The variables of the cases that are not in the tuple and that nothing fixes."""
        names = {v for text in self.texts() for v in re.findall(r"(?<![\w'])(Any__\d+)", text)} | variables(self.conditions)
        return sorted(names - variables(self.terms) - self.outside - {"_"})


def doubtful(own: str, status: str, answers: list[list[str]]) -> list[str]:
    """What is doubtful in the encoding's own rules (core/templater.py own_part), given how the run ended: a choice for all the
    cases only when it is UNSAT, a choice that may take nothing only when an answer set is empty."""
    code = [s for s in statements(own)[0] if s.ast_type != T.Program]
    choices = [s for s in code if s.ast_type == T.Rule and s.head.ast_type == T.Aggregate]
    said = [impossible(s) for s in choices]
    if status == "UNSAT":
        said += [one_for_all(s) for s in choices if not impossible(s)]
    if status == "SAT" and [] in answers:
        said += [may_take_none(s) for s in choices]
    return [text for text in said if text][:2 * SAID]


def bounds(head) -> tuple[int | None, int | None]:
    """The least and the most atoms a choice takes, None where it does not say a number."""
    least = most = None
    for guard, left in ((head.left_guard, True), (head.right_guard, False)):
        value = number_of(guard.term) if guard else None
        if value is None:
            continue
        operator = guard.comparison  # clingo gives the left guard as it is written: 1 <= { ... }
        if operator == C.Equal:
            least = most = value
        elif operator in (C.LessEqual, C.LessThan):
            more = 0 if operator == C.LessEqual else 1
            least, most = (value + more, most) if left else (least, value - more)
        elif operator in (C.GreaterEqual, C.GreaterThan):
            more = 0 if operator == C.GreaterEqual else 1
            least, most = (least, value - more) if left else (value + more, most)
    return least, most


def impossible(rule) -> str:
    """1 { ... } 0, and { ... } 0."""
    least, most = bounds(rule.head)
    if most == 0 and not least:
        return (f"line {line(rule)}: this choice takes at most 0 atoms, so it never makes one true: {quoted(rule)}. The number on the right is the most it may take: "
                "without it, any number")
    if least is None or most is None or least <= most:
        return ""
    return (f"line {line(rule)}: a choice of at least {least} and at most {most} atoms cannot be made, so there is no answer set"
            f"{' whenever its body is true' if rule.body else ''}: {quoted(rule)}. The number on the left is the least, the one on the right the most: none or one is {{ ... }} 1")


def one_for_all(rule) -> str:
    """{ pick(A,B,1) : pair(A,B) } 1: one pair in all, where one for each pair may be meant."""
    _, most = bounds(rule.head)
    inside = set().union(*(variables(e.literal) for e in rule.head.elements))
    if not most or inside & variables(rule.body) or max((sig[1] for sig, _ in head_atoms(rule.head)), default=0) < 2:
        return ""  # one number of all is what { n(N) : num(N) } 1 means
    return (f"line {line(rule)}: this choice takes at most {most} atom{'s' if most != 1 else ''} in all, over every value of {', '.join(sorted(inside))}, not for each of them: "
            f"{quoted(rule)}. When it is meant for each case, the case goes in the body: {{ ... }} {most} :- the atom that gives the case")


def may_take_none(rule) -> str:
    """{ n(N) : num(N) } 1: also no N."""
    guards = [g for g in (rule.head.left_guard, rule.head.right_guard) if g]
    if bounds(rule.head)[0] or any(number_of(g.term) is None for g in guards):
        return ""
    return (f"line {line(rule)}: this choice may take nothing, and an answer set here is empty: {quoted(rule)}. When at least one is needed, "
            "write it on the left: 1 { ... }")


def tuples(own: str) -> list[Tuple]:
    """The tuples of the #sum, #minimize, #maximize and :~ of the own rules whose cases have variables that are not in them."""
    found = []
    for s in statements(own)[0]:
        if s.ast_type == T.Minimize:
            found.append(Tuple(s, "the #minimize, #maximize or :~", [s.weight, *s.terms], list(s.body), set()))
        elif s.ast_type == T.Rule:
            body = list(s.body)
            for k, lit in enumerate(body):
                if lit.ast_type == T.Literal and lit.atom.ast_type == T.BodyAggregate and lit.atom.function in SUMS:
                    rest = body[:k] + body[k + 1:]
                    around = [b for b in rest if b.ast_type == T.Literal and b.sign == ast.Sign.NoSign and b.atom.ast_type == T.SymbolicAtom]
                    found += [Tuple(s, "the #sum", list(e.terms), list(e.condition) + around, variables(s.head, rest)) for e in lit.atom.elements if e.terms]
    return [t for t in found if t.lost()]


def equal_once(cases: list[Tuple], atoms: list[str]) -> list[str]:
    """The tuples that really lose something: in an answer set (all its atoms), two cases give the same one, so it counts once."""
    if not cases or len(atoms) > ATOMS:
        return []
    said = []
    for t in cases:
        lost = t.lost()
        key = sorted((variables(t.terms) | t.outside) & variables(t.conditions))
        rule = f"__case(({','.join(key)},),({','.join(lost)},)) :- {'; '.join(t.texts())}."
        control = clingo.Control(logger=lambda *_: None)
        try:
            control.add("base", [], "\n".join(f"{a}." for a in atoms) + "\n" + rule)
            control.ground([("base", [])])
        except RuntimeError:
            continue  # a variable that only the rest of the rule gives
        seen = {}
        for atom in control.symbolic_atoms.by_signature("__case", 2):
            same, case = atom.symbol.arguments
            if (first := seen.setdefault(same, case)) != case:
                shown = [", ".join(f"{'_' if v.startswith('Any__') else v}={x}" for v, x in zip(lost, c.arguments)) for c in (first, case)]
                term = ", ".join(map(str, t.terms))
                given = ", ".join(f"{v}={x}" for v, x in zip(key, same.arguments))
                said.append(f"line {line(t.statement)}: {t.what} counts equal tuples once, and here two cases give the same tuple ({term})"
                            f"{f' with {given}' if given else ''}: {shown[0]} and {shown[1]}. Its weight {t.terms[0]} is added one time for both: {quoted(t.statement)}. "
                            "To add it for each, put in the tuple, after the weight, the variables that tell the cases apart"
                            + (" (a name in place of _)" if any(v.startswith("Any__") for v in lost) else ""))
                break
    return said
