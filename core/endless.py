"""Why a grounding never ends, said from the parsed rules (AST), without the LLM: a rule that makes atoms with a larger (or
smaller) number from atoms of its own recursion, with nothing that limits the number, as p(X,N) :- p(X,N-1), not
q(X,N). It is asked only of a program whose grounding was stopped. 
Each argument of a predicate has a rank: how far it can be from the numbers of the facts, going up and going down. A variable
takes the lowest rank of what limits it (an atom of the body, a comparison), an argument the highest one of its rules. An
argument whose rank keeps growing has no limit."""

from collections import Counter
from math import inf

from clingo import ast

from core.causes import ORDERS, C, T, body_of, cause, head_atoms, number_of, reads

UP, DOWN = 1, -1
SAID = 3  # variables said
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
        self.equal = []  # (variable, another one, how much more than it): Y = X + 1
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
        if operator == C.Equal:
            self.equal += [(name, v, d - more) for v, d in numbers(other)]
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
    return [said(name, places, rules, reach, known, own) for name, places in list(grows.items())[:SAID]]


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
    (N in r(X,M,N) :- p(X,M), r(X,M-1,N-1): M moves too, and p limits it)."""
    ranks = {way: rule.ranks(known, way) for way in (UP, DOWN)}
    return any(ranks[way].get(name, 0) < inf for name, _, _, way, _ in moves(rule, reach))


def moves(rule: _Rule, reach: dict):
    """The variables whose number the head has larger (UP) or smaller (DOWN) than an atom of the same recursion in the body:
    (variable of the head, head, that atom, way, variable of that atom)."""
    for head, args in rule.heads:
        recursive = [(sig, others) for sig, others in rule.atoms if head in reach.get(sig, ()) and sig in reach.get(head, ())]
        for place, term in args:
            for name, more in numbers(term):
                for source, extra in [(name, 0)] + [(v, d) for n, v, d in rule.equal if n == name]:
                    for sig, others in recursive:
                        for at, other in others:
                            if (sig != head or at == place) and (own := alone(other)) and own[0] == source and own[1] != more + extra:
                                yield name, head, sig, UP if more + extra > own[1] else DOWN, source


def growing(rule: _Rule, reach: dict, known: dict) -> tuple | None:
    """The variable of a recursive rule that nothing limits: (its name, head, the atom it comes from, way); None without one."""
    if limited(rule, reach, known):
        return None
    found = {way: rule.ranks(known, way) for way in (UP, DOWN)}
    return next((move[:4] for move in moves(rule, reach) if found[move[3]].get(move[0]) == inf), None)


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
    """The arguments of an atom that are not a tuple or a function, each with its place: p((X,Y),Z) has X at (0,0)."""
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
    of two variables may grow, but often on something that ends, so nothing is said of it."""
    if term.ast_type == T.Variable:
        return [(term.name, 0)]
    if term.ast_type != T.BinaryOperation or term.operator_type not in (ast.BinaryOperator.Plus, ast.BinaryOperator.Minus):
        return []
    minus = term.operator_type == ast.BinaryOperator.Minus
    if (value := number_of(term.right)) is not None:
        return [(v, d + (-value if minus else value)) for v, d in numbers(term.left)]
    if (value := number_of(term.left)) is not None and not minus:
        return [(v, d + value) for v, d in numbers(term.right)]
    return []


def said(name: str, places: list, rules: list[_Rule], reach: dict, known: dict, own: str) -> str:
    """What is said of a variable without a limit: the rules it grows in, what happens, and what would limit it."""
    _, head, sig, way = places[0]
    source = "itself" if sig == head else f"{sig[0]}/{sig[1]}, which comes from {head[0]}/{head[1]}"
    domain = domain_of(name, rules, known)
    through = sorted({f"{s[0]}/{s[1]}" for r, h, *_ in places for s, args in r.atoms if args and (h not in reach.get(s, ()) or s not in reach.get(h, ()))})
    if stops := stoppers(name, places, rules, reach):
        return cause(f"nothing limits {name} but not {', '.join(stops)}, so the grounding goes on until {'it is' if len(stops) == 1 else 'they are'} true", [r.statement for r, *_ in places], own,
                     f"{head[0]}/{head[1]} is made from {source}, with a {'larger' if way == UP else 'smaller'} number each time: it stops only at a value of {name} "
                     f"for which {', '.join(stops)} is true, and never when there is none or it is not reached. When that value is far, the atoms are too many: add to the body"
                     f"{' of each' if len(places) > 1 else ''} {f'{domain}, that your other rules use' if domain else f'a positive atom with all the values {name} can take, or a comparison that stops it'}")
    ends = f"the grounding does not end when {', '.join(through)} can bring back to the same values" if through else "the grounding never ends"
    return cause(f"nothing limits {name}, so {ends}", [r.statement for r, *_ in places], own,
                 f"{head[0]}/{head[1]} is made from {source}, with a {'larger' if way == UP else 'smaller'} number each time, and what is after not does not "
                 "stop it. A smaller range or a smaller instance does not help: add to the body"
                 f"{' of each' if len(places) > 1 else ''} {f'{domain}, that your other rules use' if domain else f'a positive atom with all the values {name} can take, or a comparison that stops it'}")


def stoppers(name: str, places: list, rules: list[_Rule], reach: dict) -> list[str]:
    """The predicates after not, with the variable that grows, that are known when the rule is grounded: no choice decides them
    and they do not come from the head. clingo leaves out the rule where one is true, so the recursion ends there."""
    from core.asp import variables  # here: core.asp imports core.causes
    from core.heavy import decided
    chosen = decided(rules)
    found = []
    for rule, head, *_ in places:
        for lit in body_of(rule.statement):
            if lit.ast_type == T.Literal and lit.sign == ast.Sign.Negation and lit.atom.ast_type == T.SymbolicAtom and name in variables(lit):
                found += [f"{sig[0]}/{sig[1]}" for sig, _ in reads([lit]).atoms if sig not in chosen and sig != head and sig not in reach.get(head, ())]
    return list(dict.fromkeys(found))


def domain_of(name: str, rules: list[_Rule], known: dict) -> str:
    """The atom that gives the values of a variable in the other rules, p(N), when one is used and has a limit; "" without one."""
    found = Counter()
    for rule in rules:
        for sig, args in rule.atoms:
            if len(args) == 1 and sig[1] == 1 and str(args[0][1]) == name and all(known.get((sig, (0,), way), 0) < inf for way in (UP, DOWN)):
                found[f"{sig[0]}({name})"] += 1
    return found.most_common(1)[0][0] if found else ""
