"""How to write again the rules that ground too much, from the parsed rules (AST), without the LLM, one way for each form: a rule
that joins too many variables is split, and the split is written out; a total that reads its own totals is added one part
after the other; a recursion that keeps where it started is counted, or started once; a number counted along chosen links
inside a template; a choice among too many values. It says how, where core/heavy.py and core/explosion.py say where."""

import re

from clingo import ast

from core.asp import statements, variables
from core.causes import C, T, body_of, cause, reads, written
from core.endless import _Rule, alone, moves, reachable
from core.heavy import counter, decided, named

SAID = 4  # said, the split rules counting as one
SPLIT = 5  # rules split
JOINED = 4  # variables, at least, of a rule that is split
LEAST, SHARE = 50_000, 0.1  # ground rules, at least, and of all those counted, for a predicate to be heavy
SUMS = (ast.AggregateFunction.Sum, ast.AggregateFunction.SumPlus, ast.AggregateFunction.Count)
PLAIN = (T.SymbolicAtom, T.Comparison)


def shrunk(own: str, program: str, keys: list[str]) -> list[str]:
    """How to shrink the encoding's own rules (core/templater.py own_part). program: the whole program, templates expanded; keys: what
    grounds most, a predicate or :-p for the constraints that read p first ([] when the counts do not tell)."""
    mine = [_Rule(s) for s in statements(own)[0] if s.ast_type == T.Rule]
    everything = [_Rule(s) for s in statements(program)[0] if s.ast_type == T.Rule]
    chosen, reach = decided(everything), reachable(everything)
    defined = {sig[0] for r in mine for sig, _ in r.heads}
    heavy = [r for r in mine if set(keys_of(r.statement)) & set(keys)]
    said = [recursive_total(r, chosen, reach, own) for r in mine] + [kept_start(r, chosen, reach, own) for r in heavy]
    said += [in_template(r, chosen, reach, program) for r in everything if {sig[0] for sig, _ in r.heads} & set(keys) - defined]
    said += [wide_choice(r, own) for r in heavy if r.statement.head.ast_type == T.Aggregate and keys[0] in keys_of(r.statement)]
    names = (f"part{n}" for n in range(1, 1000) if not re.search(rf"\bpart{n}\b", program))
    names_heavy = {key.removeprefix(":-") for key in keys}
    readers = [r for r in mine if not keys or {sig[0] for sig, _ in r.atoms} & names_heavy]  # clingo may be held inside one: it is not counted
    wide = [[r.statement for r in rules if len(seen(r.statement)) >= JOINED] for rules in (heavy, readers)]
    said.append(split_text(wide[0], names, own) or split_text(wide[1], names, own))
    return [text for text in dict.fromkeys(said) if text][:SAID]


def keys_of(statement) -> list[str]:
    """What the ground rules of a rule are counted under: the predicates of its head, or :-p for a constraint."""
    heads = [sig[0] for sig, _ in _Rule(statement).heads]
    return heads or [":-" + sig[0] for sig, _ in reads(body_of(statement)).atoms]


def heavy_keys(instances: dict[str, dict], chain: list[dict]) -> list[str]:
    """What grounds most in a run, the heaviest first: from the ground rules counted on its heaviest instance, and from the chain of an
    explosion (core/explosion.py)."""
    counts = max((i.get("heaviest") or [] for i in instances.values()), key=lambda h: sum(x["ground"] for x in h), default=[])
    least = max(LEAST, SHARE * sum(h["ground"] for h in counts))
    found = [(s["rules"], s["what"]) for s in chain if s["rules"] >= LEAST] + [(h["ground"], h["key"]) for h in counts if h["ground"] >= least]
    return list(dict.fromkeys(key for _, key in sorted(found, key=lambda f: -f[0])))


def split_text(rules: list, names, own: str) -> str:
    """The rules that can be split, each with the rules that take its place; "" without one."""
    found = [(rule, parts) for rule in rules if (parts := split(rule, names))][:SPLIT]
    if not found:
        return ""
    return ("A rule makes a ground rule for all the values of its variables together, and some of these are needed only by a part of the body. Split, these rules "
            "say the same with fewer variables in each (give each part a name that says what it holds, and write once a part that two rules share):\n"
            + "\n".join(f"    in place of  {written(rule, own)}\n" + "\n".join(f"        {part}" for part in parts) for rule, parts in found))


def split(statement, names) -> list[str]:
    """The rules that say the same as one rule, each with fewer variables: a variable that the head does not have goes, with the
    literals that read it, into a rule of its own, which keeps only what the rest needs; one that a single atom reads becomes _.
    [] when no variable can go."""
    head = seen(statement.head)
    parts, body = [], [(str(lit), seen(lit), positive(lit), lit.ast_type == T.Literal and lit.atom.ast_type in PLAIN) for lit in statement.body]
    changed = False
    while found := removable(body, head):
        name, taken, kept = found
        changed = True
        text, others = taken[0][0], taken[0][1] - {name}
        if len(taken) == 1 and len(re.findall(rf"\b{name}\b", text)) == 1 and (blank := re.sub(rf"(?<=[(,]){name}(?=[,)])", "_", text)) != text:
            body[body.index(taken[0])] = (blank, others, True, True)
            continue
        needed = set().union(*(b[1] for b in taken)) & set().union(head, *(b[1] for b in kept))
        order = [v for v in re.findall(r"\b[A-Z]\w*\b", " ".join(b[0] for b in taken)) if v in needed]
        atom = next(names) + (f"({','.join(dict.fromkeys(order))})" if needed else "")
        parts.append(f"{atom} :- {'; '.join(b[0] for b in taken)}.")
        body = kept + [(atom, needed, True, True)]
    start = "" if str(statement.head) == "#false" else f"{statement.head} "
    return parts + [f"{start}:- {'; '.join(b[0] for b in body)}."] if changed else []


def removable(body: list[tuple], head: set[str]) -> tuple | None:
    """The variable whose literals make the smallest rule of their own: (it, its literals, the others); None without one."""
    everything = set().union(head, *(b[1] for b in body))
    found = []
    for name in sorted(everything - head):
        taken, kept = [b for b in body if name in b[1]], [b for b in body if name not in b[1]]
        used, bound = set().union(*(b[1] for b in taken)), set().union(*(b[1] for b in taken if b[2]))
        if kept and used <= bound and len(used) < len(everything) and all(b[3] for b in taken):
            found.append((len(used), name, taken, kept))
    return min(found, key=lambda f: f[:2])[1:] if found else None


def seen(node) -> set[str]:
    """The variables of a node that have a name."""
    return variables(node) - {"_"}


def positive(literal) -> bool:
    """Whether a literal is an atom that gives values to its variables."""
    return literal.ast_type == T.Literal and literal.sign == ast.Sign.NoSign and literal.atom.ast_type == T.SymbolicAtom


def recursive_total(rule: _Rule, chosen: set, reach: dict, own: str) -> str:
    """size(X,S+1) :- node(X), S = #sum{ T,C : child(X,C), size(C,T) }: clingo tries every total the parts could give."""
    for lit in rule.statement.body:
        if lit.ast_type != T.Literal or lit.atom.ast_type != T.BodyAggregate or lit.atom.function not in SUMS:
            continue
        guard = lit.atom.left_guard
        if not guard or guard.comparison != C.Equal or guard.term.ast_type != T.Variable:
            continue
        for head, _ in rule.heads:
            inside = [sig for e in lit.atom.elements for sig, _ in reads(e.condition).atoms]
            if head not in chosen and any(sig == head or sig in reach.get(head, ()) for sig in inside):
                return cause(f"{named(head)} is a total of other {named(head)}", [rule.statement], own,
                             "clingo does not wait for the parts to be known: it makes an atom for every total they could give. No choice is in it, so add the parts one after the "
                             "other, with no aggregate: each atom then has one value only. The parts of X in the order of their numbers, first(X,C) and next(X,C,D) with #min:\n"
                             "    upto(X,C,S) :- first(X,C), value(C,S).\n    upto(X,D,S+V) :- upto(X,C,S), next(X,C,D), value(D,V).\n"
                             "    value(X,S+1) :- upto(X,C,S), not next(X,C,_).     and a rule for an X without parts")
    return ""


def kept_start(rule: _Rule, chosen: set, reach: dict, own: str) -> str:
    """under(X,Z) :- under(X,Y), child(Y,Z), with no choice in it: an atom for each start and each element reached."""
    if any(True for _ in moves(rule, reach)):
        return ""
    for head, args in rule.heads:
        for sig, others in rule.atoms:
            if head in chosen or sig != head or head not in reach.get(head, ()):
                continue
            carried = {v[0] for _, t in args if (v := alone(t)) and v[1] == 0} & {v[0] for _, t in others if (v := alone(t)) and v[1] == 0}
            rest = [lit for lit in rule.statement.body if str(lit) != f"{sig[0]}({','.join(str(t) for _, t in others)})"]
            if kept := sorted(carried - variables(rest)):
                return cause(f"{named(head)} carries {', '.join(kept)} through the whole recursion", [rule.statement], own,
                             f"It makes an atom for each {', '.join(kept)} with each element it meets. When only how many there are is needed, keep the number and not the elements: the count of an "
                             "element is one more than the counts of its parts, added one after the other with no aggregate. When only whether something is reached is needed, start from one element")
    return ""


def in_template(rule: _Rule, chosen: set, reach: dict, program: str) -> str:
    """A number counted along chosen links by a rule of a template, that the encoding cannot change."""
    text = counter(rule, chosen, reach, program)
    return text and text + (". The rule is in a template, whose code never changes: take the call away, and write that part with rules of your own")


def wide_choice(rule: _Rule, own: str) -> str:
    """1 { at(K,X) : place(X) } 1 :- step(K): an atom for each step and each place."""
    each, among = sorted(variables(rule.statement.body) - {"_"}), sorted(seen(rule.statement.head) - variables(rule.statement.body))
    if not each or not among:
        return ""
    return cause(f"This choice makes an atom for each {', '.join(each)} times each {', '.join(among)}", [rule.statement], own,
                 "Give each one only the values it can have there (what the instance rules out goes in the condition of the choice, not in a constraint), "
                 "or choose something smaller from which the rest follows")
