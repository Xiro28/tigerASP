"""Why a grounding never ends, said from the parsed rules (AST), without the LLM: a rule that makes atoms with a larger (or
smaller) number from atoms of its own recursion, with nothing that limits the number, as in(I,B,T) :- in(I,B,T-1), not
moved(I,T). It is asked only of a program whose grounding was stopped. Lines are those of the encoding.

Each argument of a predicate has a rank: how far it can be from the numbers of the facts, going up and going down. A variable
takes the lowest rank of what limits it (an atom of the body, a comparison), an argument the highest one of its rules. An
argument whose rank keeps growing has no limit."""

from collections import Counter
from math import inf

from clingo import ast

from core.causes import ORDERS, C, T, body_of, head_atoms, line, short

UP, DOWN = 1, -1
SAID = 3  # variables said
LINES = 6  # rules said of a variable
SMALLER = (C.LessThan, C.LessEqual)


class _Rule:
    """A rule as the ranks need it: the arguments of its heads and of the positive atoms of its body, and what limits its
    variables."""

    def __init__(self, statement):
        self.statement = statement
        self.heads = [(sig, list(arguments(term))) for sig, term in head_atoms(statement.head)]
        literals = [lit for lit in body_of(statement) if lit.ast_type == T.Literal and lit.sign == ast.Sign.NoSign]
        self.atoms = [(sig, list(arguments(term))) for lit in literals if lit.atom.ast_type == T.SymbolicAtom
                      for sig, term in head_atoms(lit)]
        self.limits = {UP: [], DOWN: []}  # (variable, what it is at most or at least: (variable, how much more) of a term)
        for lit in literals:
            if lit.atom.ast_type == T.Comparison:
                terms = [lit.atom.term] + [g.term for g in lit.atom.guards]
                for guard, left, right in zip(lit.atom.guards, terms, terms[1:]):
                    self.limit(left, guard.comparison, right)
                    self.limit(right, ORDERS.get(guard.comparison, guard.comparison), left)

    def limit(self, term, operator, other) -> None:
        """Add the limits a comparison gives to the variable of its first term."""
        if (own := alone(term)) is None:
            return
        name, more = own
        for way in (UP, DOWN):
            if operator == C.Equal or (operator in ORDERS and (operator in SMALLER) == (way == UP)):
                end = (other.right if way == UP else other.left) if other.ast_type == T.Interval else other
                self.limits[way].append((name, [(v, d - more) for v, d in numbers(end)]))

    def ranks(self, known: dict, way: int) -> dict[str, float]:
        """The rank of each variable of the body, from those of the arguments."""
        found = {}
        for sig, args in self.atoms:
            for place, term in args:
                if own := alone(term):
                    found[own[0]] = min(found.get(own[0], inf), known.get((sig, place, way), 0) - way * own[1])
        for _ in range(len(self.limits[way]) + 1):
            for name, others in self.limits[way]:
                if all(v in found for v, _ in others):
                    found[name] = min(found.get(name, inf), max((found[v] + way * d for v, d in others), default=0))
        return found


def endless(own: str) -> list[str]:
    """The variables that nothing limits in the encoding's own rules (core/templater.py own_part), with the rules they grow in."""
    from core.asp import statements  # here: core.asp imports this file
    rules = [_Rule(s) for s in statements(own)[0] if s.ast_type == T.Rule]
    reach = reachable(rules)
    known = ranks_of(rules, reach)
    grows = {}  # variable -> [(rule, head, the atom it comes from, way)]
    for rule in rules:
        if found := growing(rule, reach, known):
            grows.setdefault(found[0], []).append((rule, *found[1:]))
    return [said(name, places, rules, reach, known) for name, places in list(grows.items())[:SAID]]


def ranks_of(rules: list[_Rule], reach: dict) -> dict:
    """The rank of each argument of the heads, up and down: (predicate, place, way) -> how far; inf when it has no limit.
    First as if no rule stopped by itself, then again with the rules that those ranks show to stop, until nothing changes."""
    stops = [False] * len(rules)
    while True:
        known = grown_ranks(rules, stops)
        now = [limited(r, reach, known) for r in rules]
        if now == stops:
            return known
        stops = now


def grown_ranks(rules: list[_Rule], stops: list[bool]) -> dict:
    """The ranks, when the rules that stop by themselves (stops) add nothing to a rank but an inf."""
    known = {(sig, place, way): 0 for r in rules for sig, args in r.heads for place, _ in args for way in (UP, DOWN)}
    turns = len(known) + 1  # an argument that still grows after so many turns is in a recursion that never stops
    while True:
        changed = set()
        for turn in range(2 * turns):
            before = dict(known)
            for rule, stop in zip(rules, stops):
                for way in (UP, DOWN):
                    found = rule.ranks(known, way)
                    for sig, args in rule.heads:
                        for place, term in args:
                            rank = max((found.get(v, 0) + way * d for v, d in numbers(term)), default=0)
                            if rank == inf or not stop:
                                known[sig, place, way] = max(known[sig, place, way], rank)
            grown = {k for k in known if known[k] != before[k]}
            changed |= grown if turn >= turns else set()
            if not grown:
                return known
        known |= dict.fromkeys(changed, inf)


def limited(rule: _Rule, reach: dict, known: dict) -> bool:
    """Whether a recursive rule can be used only so many times in a row: one of its numbers moves at each use, and has a limit
    (N in cnt(B,T,N) :- dst(B,T), cnt(B,T-1,N-1): T moves too, and dst limits it)."""
    ranks = {way: rule.ranks(known, way) for way in (UP, DOWN)}
    return any(ranks[way].get(name, 0) < inf for name, _, _, way in moves(rule, reach))


def moves(rule: _Rule, reach: dict):
    """The variables whose number the head has larger (UP) or smaller (DOWN) than an atom of the same recursion in the
    body, both with the variable: (variable, head, that atom, way)."""
    for head, args in rule.heads:
        for place, term in args:
            for name, more in numbers(term):
                for sig, others in rule.atoms:
                    if head in reach.get(sig, ()) and sig in reach.get(head, ()):
                        for at, other in others:
                            if (sig != head or at == place) and (own := alone(other)) and own[0] == name and own[1] != more:
                                yield name, head, sig, UP if more > own[1] else DOWN


def growing(rule: _Rule, reach: dict, known: dict) -> tuple | None:
    """The variable of a recursive rule that nothing limits: (its name, head, the atom it comes from, way); None without one."""
    found = {way: rule.ranks(known, way) for way in (UP, DOWN)}
    if limited(rule, reach, known):
        return None
    for name, head, sig, way in moves(rule, reach):
        if found[way].get(name) == inf:
            return name, head, sig, way
    for way in (UP, DOWN):  # H in ht(I,H) :- ht(I,N), H = N + 1
        for name, others in rule.limits[way]:
            for head, args in rule.heads:
                if found[way].get(name) == inf and any(v == name for _, term in args for v, _ in numbers(term)):
                    for sig, terms in rule.atoms:
                        if head in reach.get(sig, ()) and sig in reach.get(head, ()) and any(
                                (own := alone(t)) and any(v == own[0] and way * (d - own[1]) > 0 for v, d in others) for _, t in terms):
                            return name, head, sig, way
    return None


def reachable(rules: list[_Rule]) -> dict:
    """The predicates that each predicate helps to make true, at any distance."""
    after = {}
    for rule in rules:
        for sig, _ in rule.atoms:
            after.setdefault(sig, set()).update(head for head, _ in rule.heads)
    while True:
        more = {sig: heads | {h for x in heads for h in after.get(x, ())} for sig, heads in after.items()}
        if more == after:
            return after
        after = more


def arguments(term, place: tuple = ()):
    """The arguments of an atom that are not a tuple or a function, each with its place: assign((R,C),V) has R at (0,0)."""
    for k, a in enumerate(term.arguments if term.ast_type == T.Function else []):
        if a.ast_type == T.Function and a.arguments:
            yield from arguments(a, place + (k,))
        else:
            yield place + (k,), a


def alone(term) -> tuple[str, int] | None:
    """The variable of a term that is X, X+3 or X-1, and the number added; None for any other term."""
    return next(iter(numbers(term)), None)


def numbers(term) -> list[tuple[str, int]]:
    """The variable a term follows, with how much more than it the term is: X+1 gives (X, 1). Empty for any other term: a sum
    of two variables may grow, but often on something that ends (the inputs of a gate), so nothing is said of it."""
    if term.ast_type == T.Variable:
        return [(term.name, 0)]
    if term.ast_type != T.BinaryOperation or term.operator_type not in (ast.BinaryOperator.Plus, ast.BinaryOperator.Minus):
        return []
    minus = term.operator_type == ast.BinaryOperator.Minus
    if (value := number(term.right)) is not None:
        return [(v, d + (-value if minus else value)) for v, d in numbers(term.left)]
    if (value := number(term.left)) is not None and not minus:
        return [(v, d + value) for v, d in numbers(term.right)]
    return []


def number(term) -> int | None:
    """The integer a term is, None when it is another term."""
    try:
        return int(str(term))
    except ValueError:
        return None


def said(name: str, places: list, rules: list[_Rule], reach: dict, known: dict) -> str:
    """What is said of a variable without a limit: the rules it grows in, what happens, and what would limit it."""
    rule, head, sig, way = places[0]
    lines = sorted({line(r.statement) for r, *_ in places})
    where = f"line{'s' if len(lines) > 1 else ''} {', '.join(map(str, lines[:LINES]))}"
    source = "itself" if sig == head else f"{sig[0]}/{sig[1]}, which comes from {head[0]}/{head[1]}"
    domain = domain_of(name, rules, known)
    through = sorted({f"{s[0]}/{s[1]}" for r, h, *_ in places for s, args in r.atoms if args and (h not in reach.get(s, ()) or s not in reach.get(h, ()))})
    ends = f"the grounding does not end when {', '.join(through)} can bring back to the same values, as in a cycle" if through else "the grounding never ends"
    return (f"{where}: nothing limits {name}, so {ends}. In {short(rule.statement)} {head[0]}/{head[1]} is made from {source}, with "
            f"a {'larger' if way == UP else 'smaller'} number each time, and what is after not does not stop it. A smaller horizon or a "
            f"smaller instance does not help: add to the body {f'{domain[0]}, as in line {domain[1]}' if domain else f'a positive atom with all the values {name} can take, or a comparison that stops it'}"
            + (", in each of these rules" if len(lines) > 1 else ""))


def domain_of(name: str, rules: list[_Rule], known: dict) -> tuple[str, int] | None:
    """The atom that gives the values of a variable in the other rules, with the line of one: step(T), when one is used and
    has a limit."""
    found, at = Counter(), {}
    for rule in rules:
        for sig, args in rule.atoms:
            if len(args) == 1 and sig[1] == 1 and str(args[0][1]) == name and all(known.get((sig, (0,), way), 0) < inf for way in (UP, DOWN)):
                found[f"{sig[0]}({name})"] += 1
                at.setdefault(f"{sig[0]}({name})", line(rule.statement))
    return (found.most_common(1)[0][0], at[found.most_common(1)[0][0]]) if found else None
