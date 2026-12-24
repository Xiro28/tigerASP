"""Why a grounding that would end is too long, said from the parsed rules (AST), without the LLM: four ways to make clingo write
an atom for every value something may take, before any choice is made. A total of chosen atoms kept in an atom, or given to
a variable of a constraint, a number
counted along chosen links, the pairs of a closure on chosen links. It is asked only of a program whose grounding was
stopped."""

from clingo import ast

from core.asp import statements, variables
from core.causes import C, T, body_of, cause, reads
from core.endless import _Rule, alone, moves, reachable

SAID = 4  # rules said


def heavy(own: str, program: str) -> list[str]:
    """What makes too many atoms in the encoding's own rules (core/templater.py own_part). program: the whole program, where a
    template may hold the choice."""
    mine = [_Rule(s) for s in statements(own)[0] if s.ast_type == T.Rule]
    everything = [_Rule(s) for s in statements(program)[0] if s.ast_type == T.Rule]
    chosen, reach = decided(everything), reachable(everything)
    said = [text for rule in mine for text in (total(rule, chosen, own), counter(rule, chosen, reach, own), pairs(rule, chosen, reach, own)) if text]
    said += [text for rule in mine if (text := assigned(rule, chosen, own))]
    return said[:SAID]


def decided(rules: list[_Rule]) -> set:
    """The predicates a choice decides, itself or through other rules."""
    found = {sig for r in rules if r.statement.head.ast_type == T.Aggregate for sig, _ in r.heads}
    while True:
        more = found | {sig for r in rules if any(a in found for a, _ in reads(body_of(r.statement)).atoms) for sig, _ in r.heads}
        if more == found:
            return found
        found = more


def named(sig: tuple[str, int]) -> str:
    """A predicate as name/arity."""
    return f"{sig[0]}/{sig[1]}"


def total(rule: _Rule, chosen: set, own: str) -> str:
    """tree_weight(W) :- W = #sum{ L,A,B : in_tree(A,B), wire(A,B,L) }: one atom for each total the choice can give."""
    for name, of in totals(rule, chosen) if rule.heads else ():  # a constraint keeps it in no atom (assigned)
        return cause(f"{name} is a total of {named(of)}, which a choice decides, kept in {named(rule.heads[0][0])}", [rule.statement], own,
                     "clingo works out every total the choice could give before solving, and they can be as many as the subsets. Keep the total in no atom: "
                     "write the #sum where it is used, in the constraint that compares it or in #minimize (a difference is one #sum with negative weights). "
                     "When a rule needs its value, compute it from facts alone, without the choice, if the problem determines it")
    return ""


def assigned(rule: _Rule, chosen: set, own: str) -> str:
    """:- S = #sum{ L,A,B : in_tree(A,B), wire(A,B,L) }, S > M: the constraint once for each total the choice can give."""
    for name, of in totals(rule, chosen) if not rule.heads else ():
        return cause(f"{name} is a total of {named(of)}, which a choice decides, given to a variable of a constraint", [rule.statement], own,
                     f"clingo writes this constraint once for every value {name} could have, before solving. Compare the #sum itself, with no variable for it: "
                     f"in place of {name} = #sum{{ ... }}, {name} + D > M write #sum{{ ... }} > M - D, the other terms on the other side")
    return ""


def totals(rule: _Rule, chosen: set):
    """The variables a rule gives a #sum of chosen atoms to, each with the predicate chosen."""
    for lit in rule.statement.body:
        if lit.ast_type != T.Literal or lit.atom.ast_type != T.BodyAggregate or lit.atom.function not in (ast.AggregateFunction.Sum, ast.AggregateFunction.SumPlus):
            continue
        guard = lit.atom.left_guard
        of = [sig for e in lit.atom.elements for sig, _ in reads(e.condition).atoms if sig in chosen]
        if of and guard and guard.comparison == C.Equal and guard.term.ast_type == T.Variable:
            yield guard.term.name, of[0]


def counter(rule: _Rule, chosen: set, reach: dict, own: str) -> str:
    """pos(Y,P+1) :- next(X,Y), pos(X,P): every number for every link that could be chosen."""
    moved = {v for name, _, _, _, source in moves(rule, reach) for v in (name, source)}
    if any(link in chosen and link not in reach.get(link, ()) and moved & variables([t for _, t in args]) for link, args in rule.atoms):
        return ""  # a step of time: what is chosen has the number too
    for name, head, _, _, source in moves(rule, reach):
        for link, args in rule.atoms:
            if link in chosen and link not in reach.get(head, ()) and not any((term := alone(t)) and term[0] in (name, source) for _, t in args):
                return cause(f"{name} counts along {named(link)}, which a choice decides", [rule.statement], own,
                             f"clingo writes this rule for each {named(link)} that could be chosen times each value of {name}. When it only has to say what is reached, or "
                             f"that there is one path or no cycle, leave {name} out (reached(Y) :- reached(X), and the link). When the number is needed, choose it once "
                             "for each element and compare the numbers of the two ends, and give each element only the values it can have")
    return ""


def pairs(rule: _Rule, chosen: set, reach: dict, own: str) -> str:
    """comp(X,Y) :- comp(X,Z), adj(Z,Y): what is reached from every X, when one start is enough to say it is connected."""
    if any(True for _ in moves(rule, reach)):
        return ""
    for head, args in rule.heads:
        for sig, others in rule.atoms:
            if sig != head or head not in reach.get(head, ()):
                continue
            before, after = {p: str(t) for p, t in others}, {p: str(t) for p, t in args}
            kept = {t for p, t in after.items() if before.get(p) == t and t[:1].isupper()}
            links = [(s, a) for s, a in rule.atoms if s in chosen and s not in reach.get(head, ())]
            linked = {v for _, a in links for _, t in a for v in variables(t)}
            if links and kept - linked and any(before.get(p) != t for p, t in after.items()):
                start = ", ".join(sorted(kept - linked))
                return cause(f"{named(head)} follows {named(links[0][0])}, which a choice decides, from every {start}", [rule.statement], own,
                             "clingo makes an atom for each pair, and this rule for each pair and each link. To say that all is connected, or what one element reaches, "
                             f"one start is enough: take {start} away and start from one element, the smallest")
    return ""
