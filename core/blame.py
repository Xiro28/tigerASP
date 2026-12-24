"""How a constraint comes to be violated, without the LLM: from its atoms back, rule by rule, to what the choices take, in an
answer set that violates it. A few lines, not a tree: what only the instance decides is left out, a rule that repeats is said
once, and an aggregate shows what it counts."""

import re

import clingo
from clingo import ast

from core.causes import T, reads, short
from core.endless import _Rule
from core.heavy import decided

LINES = 8  # atoms explained
COUNTED = 4  # elements of an aggregate shown
TRIED = 20  # ways to derive an atom looked at
REPEATS = 200  # times a recursive rule is followed back
FREE = re.compile(r"(?<![\w'])(?:_*[A-Z][\w']*|_)(?![\w'])")  # a variable left without a value
NAMES = re.compile(r"(?<![\w'#])-?_*[a-z][\w']*")


class Blame:
    """The explanation of a violated constraint. rules: the other statements; atoms: the answer set; forced: the atoms in every
    answer set (None when not known)."""

    def __init__(self, rules: list, atoms: list[str], forced: set[str] | None = None):
        self.forced, self.by_name, self.heads = forced, {}, {}
        self.constants = [str(s) for s in rules if s.ast_type == T.Definition]
        for a in atoms:
            self.by_name.setdefault(NAMES.match(a).group(), []).append(a + ".")
        mine = [_Rule(s) for s in rules if s.ast_type == T.Rule]
        self.open = {name for name, _ in decided(mine)}  # the predicates the choices decide
        for rule in mine:
            choice = rule.statement.head.ast_type in (T.Aggregate, T.Disjunction)
            for element in rule.statement.head.elements if choice else [None]:
                head = element.literal if choice else rule.statement.head
                for (name, _), term in reads([head]).atoms:
                    self.heads.setdefault(name, []).append((rule.statement, term, list(element.condition) if choice else [], choice))

    def lines(self, constraint, values: dict[str, str]) -> list[str]:
        """What makes the constraint violated with these values of its variables, one line an atom, the nearest first."""
        found = self.instances(list(constraint.body), [f"{k} = {v}" for k, v in values.items()])
        if not found:
            return []
        said: list[str] = []
        chosen, seen, waiting = {}, set(), self.pieces(*found[0], said)
        while waiting and len(said) < LINES:
            what, atom = waiting.pop(0)
            if (what, atom) in seen or name_of(atom) not in self.open:
                continue
            seen.add((what, atom))
            if what == "missing":
                said += self.missing(atom)
                continue
            way = self.derived(atom, seen)
            if way is None:
                continue
            rule, body, bound, choice = way
            if choice:
                chosen.setdefault(text_of(rule), []).append(atom)
                continue
            back, times = self.repeated(atom, rule, seen)
            if times > 1:
                said.append(f"{atom}: by {text_of(rule)}, {times} times in a row, from {back}")
                waiting.append(("true", back))
                continue
            more: list[str] = []
            pieces = self.pieces(body, bound, more)
            read = [a if what == "true" else f"not {a}" for what, a in pieces if name_of(a) in self.open]
            said.append(f"{atom}: by {text_of(rule)}" + (f", from {', '.join(read)}" if read else ""))
            said += more
            waiting += pieces
        for rule, atoms in chosen.items():
            always = self.forced is not None and all(a in self.forced for a in atoms)
            said.append(f"{', '.join(atoms[:COUNTED])}{', ...' if len(atoms) > COUNTED else ''}: chosen by {rule}"
                        + (" (the same in every answer set: here nothing is left to choose)" if always else ""))
        return said

    def pieces(self, body: list, values: dict[str, str], said: list[str]) -> list[tuple[str, str]]:
        """The atoms a true body rests on, as (true or missing, atom); what its aggregates count goes to said."""
        found = []
        for lit in body:
            if lit.ast_type != T.Literal:
                continue
            if lit.atom.ast_type == T.SymbolicAtom:
                found.append(("true" if lit.sign == ast.Sign.NoSign else "missing", ground(lit.atom.symbol, values)))
            elif lit.atom.ast_type == T.BodyAggregate:
                found += self.counted(lit, values, said)
        return found

    def counted(self, aggregate, values: dict[str, str], said: list[str]) -> list[tuple[str, str]]:
        """What an aggregate counts, said on a line; the atoms of its first elements."""
        shown, first, total = [], [], 0
        for element in aggregate.atom.elements:
            condition = [named(lit) for lit in element.condition]
            atoms = [lit.atom.symbol for lit in condition if positive(lit)]
            if not any(name in self.open for (name, _), _ in reads(atoms_of(condition)).atoms):
                continue
            body = [f"{k} = {v}" for k, v in values.items() if k in variables([element])] + [str(lit) for lit in condition]
            for symbol in self.ask(f"(({','.join(map(str, element.terms))},),({''.join(f'{a},' for a in atoms)}))", body):
                total += 1
                if len(shown) < COUNTED:
                    from_atoms = [str(a) for a in symbol.arguments[1].arguments if a.name in self.open]
                    shown.append(f"({','.join(map(str, symbol.arguments[0].arguments))}) for {', '.join(from_atoms)}")
                    first += [("true", a) for a in from_atoms]
        text = substituted(aggregate, values)
        if total or any(name in self.open for (name, _), _ in reads(atoms_of([c for e in aggregate.atom.elements for c in e.condition])).atoms):
            said.append(f"{text}: " + (f"it counts {', '.join(shown)}" + (f" and {total - len(shown)} more" if total > len(shown) else "") if total else "it counts nothing"))
        return first[:2]

    def derived(self, atom: str, seen: set) -> tuple | None:
        """The rule that makes an atom true: (rule, body, values, whether it is a choice), not one that rests on an atom already
        explained when there is another."""
        ways = []
        for rule, head, condition, choice in self.heads.get(name_of(atom), []):
            for body, values in self.instances(list(rule.body) + condition, [f"{atom} = {head}"])[:TRIED]:
                rests = [ground(lit.atom.symbol, values) for lit in body if positive(lit)]
                ways.append((any(("true", a) in seen for a in rests), choice, len(rests), str(rule), rule, body, values))
        if not ways:
            return None
        _, choice, _, _, rule, body, values = min(ways, key=lambda w: w[:4])
        return rule, body, values, choice

    def repeated(self, atom: str, rule, seen: set) -> tuple[str, int]:
        """How many times in a row one rule leads back from an atom, through atoms of its predicate, and the atom it comes from."""
        times, passed = 0, set(seen)
        while times < REPEATS:
            way = self.derived(atom, passed)
            if way is None or way[3] or str(way[0]) != str(rule):
                break
            back = [a for lit in way[1] if positive(lit) and name_of(a := ground(lit.atom.symbol, way[2])) == name_of(atom)]
            times += 1
            if not back or ("true", back[0]) in passed:
                break
            atom = back[0]
            passed.add(("true", atom))
        return atom, times

    def missing(self, atom: str) -> list[str]:
        """Why an atom is not true: the rules that would give it but for one condition."""
        free = FREE.sub("Any", atom)
        said = []
        for rule, head, condition, choice in self.heads.get(name_of(atom), []):
            body = list(rule.body) + condition
            if choice and self.instances(body, [f"{free} = {head}"]):
                said.append(f"{atom} is not true: it could be chosen by {text_of(rule)}")
                continue
            for i, lit in enumerate(body):
                if near := self.instances(body[:i] + body[i + 1:], [f"{free} = {head}"], head):
                    said.append(f"{atom} is not true: {text_of(rule)} lacks only {substituted(lit, near[0][1])}")
                    break
        return said[:2]

    def instances(self, body: list, more: list[str], head=None) -> list[tuple[list, dict[str, str]]]:
        """The ways a body is true in the answer set: (the body, the values of its variables), more: other conditions; head: a term
        whose variables take a value too."""
        body = [named(lit) for lit in body]
        names = list(dict.fromkeys(outside(body) + (variables([head]) if head is not None else [])))
        found = self.ask(f"({''.join(f'{n},' for n in names)})", [str(lit) for lit in body] + more)
        return [(body, dict(zip(names, map(str, s.arguments)))) for s in found]

    def ask(self, term: str, body: list[str]) -> list[clingo.Symbol]:
        """The values of a term for which a body is true in the answer set ([] when clingo refuses it)."""
        text = "; ".join(body) or "#true"
        facts = [a for name in set(NAMES.findall(text)) for a in self.by_name.get(name, [])]
        control = clingo.Control(["--warn=none"], logger=lambda *_: None)
        try:
            control.add("base", [], "\n".join(facts + self.constants) + f"\n__asked({term}) :- {text}.")
            control.ground([("base", [])])
        except RuntimeError:
            return []
        return [a.symbol.arguments[0] for a in control.symbolic_atoms.by_signature("__asked", 1)]


def positive(lit) -> bool:
    """Whether a literal is an atom that must be true."""
    return lit.ast_type == T.Literal and lit.sign == ast.Sign.NoSign and lit.atom.ast_type == T.SymbolicAtom


def atoms_of(literals: list) -> list:
    """The literals on atoms."""
    return [lit for lit in literals if lit.ast_type == T.Literal and lit.atom.ast_type == T.SymbolicAtom]


def variables(nodes) -> list[str]:
    """The names of the variables of some nodes, each once, without _."""
    found: dict[str, None] = {}

    class Names(ast.Transformer):
        def visit_Variable(self, variable):
            if variable.name != "_":
                found[variable.name] = None
            return variable
    for node in nodes:
        Names()(node)
    return list(found)


def outside(body: list) -> list[str]:
    """The variables of a body that have one value each: not those inside an aggregate, or a condition, alone."""
    plain = [lit for lit in body if lit.ast_type == T.Literal and lit.atom.ast_type != T.BodyAggregate]
    guards = [g.term for lit in body if lit.ast_type == T.Literal and lit.atom.ast_type == T.BodyAggregate
              for g in (lit.atom.left_guard, lit.atom.right_guard) if g is not None]
    return variables(plain + guards)


def named(lit):
    """A literal that must be true, with a name for each _ in it, so that its value is known."""
    class Named(ast.Transformer):
        def visit_Variable(self, variable):
            place = variable.location.begin
            return variable.update(name=f"Any{place.line}_{place.column}") if variable.name == "_" else variable
    return Named()(lit) if positive(lit) else lit


def text_of(rule) -> str:
    """A rule inside a sentence, without its period."""
    return short(rule).rstrip(".")


def name_of(atom: str) -> str:
    """The predicate of an atom."""
    return NAMES.match(atom).group()


def substituted(node, values: dict[str, str]) -> str:
    """A node with the values of its variables."""
    return FREE.sub(lambda m: values.get(m.group(), m.group()), short(node))


def ground(term, values: dict[str, str]) -> str:
    """An atom with the values of its variables, its arithmetic worked out."""
    text = FREE.sub(lambda m: values.get(m.group(), m.group()), str(term))
    if FREE.search(text):
        return text
    try:
        return str(clingo.parse_term(text))
    except RuntimeError:
        return text
