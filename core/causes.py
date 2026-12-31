"""Why some code gives nothing, or does not run: what clingo only hints at, said from the parsed rules (AST) and the atoms of
the grounding, without the LLM. Three causes: a condition no atom can match (a lowercase name written for a variable, a
predicate without rules or facts, another number of arguments), a predicate with rules that is never true, an unsafe
variable. The rules are shown as the encoding writes them: the model that reads this does not see the numbers of its lines."""

import re
from dataclasses import dataclass, field
from difflib import get_close_matches

import clingo
from clingo import ast

T = ast.ASTType
C = ast.ComparisonOperator
ORDERS = {C.LessThan: C.GreaterThan, C.GreaterThan: C.LessThan, C.LessEqual: C.GreaterEqual, C.GreaterEqual: C.LessEqual}  # 1 <= X is X >= 1
SCAN = 100_000  # atoms of a predicate looked at for one that matches; with more, nothing is said
VARIABLE = re.compile(r"[a-z]{1,2}\d*$")  # a lowercase name as short as the variables are (i, j, b2, bj); a longer one may be a value this instance lacks
SAID = 4  # causes said of each kind
RULE = 160  # characters of a condition shown
WRITTEN = 400  # characters of a rule of the encoding shown
RULES = 4  # rules shown of a cause
UNSAFE = re.compile(r"<block>:(\d+):(\d+)-[\d:]+: error: unsafe variables in:.*?(?=\n<block>:\d+:\d+-[\d:]+: (?!note)|\Z)", re.S)


@dataclass
class Read:
    """What some code reads: its atoms, and the constants no variable can be (in arithmetic, in an order)."""

    atoms: list = field(default_factory=list)  # (signature, the atom's term)
    odd: list = field(default_factory=list)  # (constant, the term or comparison it is in)


class _Reader(ast.Transformer):
    """Fills a Read from the visited nodes."""

    def __init__(self):
        self.read = Read()

    def visit_SymbolicAtom(self, atom):
        if atom.symbol.ast_type == T.Function:
            self.read.atoms.append(((atom.symbol.name, len(atom.symbol.arguments)), atom.symbol))
        self.visit_children(atom)
        return atom

    def visit_BinaryOperation(self, term):
        self.read.odd += [(str(t), str(term)) for t in (term.left, term.right) if constant(t)]
        self.visit_children(term)
        return term

    def visit_Comparison(self, comparison):
        terms = [comparison.term] + [g.term for g in comparison.guards]
        for guard, left, right in zip(comparison.guards, terms, terms[1:]):
            if guard.comparison in ORDERS:
                self.read.odd += [(str(t), str(comparison)) for t in (left, right) if constant(t)]
        self.visit_children(comparison)
        return comparison


def reads(nodes) -> Read:
    """What some AST nodes read."""
    reader = _Reader()
    for node in nodes:
        reader(node)
    return reader.read


def constant(term) -> bool:
    """Whether a term is a lowercase name alone."""
    if term.ast_type == T.SymbolicTerm:
        return term.symbol.type == clingo.SymbolType.Function and not term.symbol.arguments
    return term.ast_type == T.Function and bool(term.name) and not term.arguments and not term.external


def constants(term) -> list[str]:
    """The lowercase names among the arguments of a term, at any depth."""
    if constant(term):
        return [str(term)]
    return [c for a in term.arguments for c in constants(a)] if term.ast_type == T.Function else []


def matches(term, symbol: clingo.Symbol) -> bool:
    """Whether a term of a rule can be a ground symbol, each variable alone (X in p(X,X) may take two values)."""
    if term.ast_type == T.SymbolicTerm:
        return term.symbol == symbol
    if term.ast_type == T.Function and not term.external:
        return (symbol.type == clingo.SymbolType.Function and symbol.name == term.name and len(symbol.arguments) == len(term.arguments)
                and all(matches(a, s) for a, s in zip(term.arguments, symbol.arguments)))
    if term.ast_type in (T.Interval, T.BinaryOperation, T.UnaryOperation):
        return symbol.type == clingo.SymbolType.Number or term.ast_type == T.UnaryOperation
    return True


def body_of(statement) -> list:
    """The nodes a statement reads: its body, and the conditions in its head."""
    if statement.ast_type == T.Rule:
        inside = [c for e in getattr(statement.head, "elements", []) for c in getattr(e, "condition", []) if hasattr(c, "ast_type")] \
            if statement.head.ast_type in (T.Aggregate, T.Disjunction) else []
        return list(statement.body) + inside
    return list(statement.body) if statement.ast_type in (T.Minimize, T.ShowTerm) else []


def never_true(own: str, atoms, facts: str, templates: set[str]) -> list[str]:
    """What is never true in a program after its grounding. own: the encoding's own rules, on their lines
    (core/templater.py own_part); atoms: ctl.symbolic_atoms; facts: the instance ("" when none was given); templates: the predicates
    (name/arity) their rules define."""
    from core.asp import statements  # here: core.asp imports this file
    code = [s for s in statements(own)[0] if s.ast_type != T.Program]
    known = {(name, arity) for name, arity, positive in atoms.signatures if positive}
    set_by = {s.name for s in code if s.ast_type == T.Definition}
    found = {sig: next(iter(atoms.by_signature(*sig)), None) for sig in known}
    true = {sig for sig, atom in found.items() if atom}
    rules = {}  # the own rules of each predicate
    for s in code:
        if s.ast_type == T.Rule:
            for sig, _ in head_atoms(s.head):
                rules.setdefault(sig, []).append(s)

    lower, nothing, shapes = {}, {}, {}  # constant -> (what it is in, statement); predicate -> statements; atom -> its line
    for s in code:
        seen = reads(body_of(s))
        for name, where in seen.odd:
            if name not in set_by and VARIABLE.match(name):
                lower.setdefault(name, []).append((where, s))
        for sig, term in seen.atoms:
            if sig not in true:
                if sig not in rules:
                    if f"{sig[0]}/{sig[1]}" not in templates:
                        nothing.setdefault(sig, []).append(s)
                    continue
                names = [c for c in constants(term) if c not in set_by]
                if not names:
                    continue
            elif matched(term, atoms, sig, set_by):
                continue
            else:
                names = [c for c in constants(term) if c not in set_by and not anywhere(c, atoms, sig)]
            names = [c for c in names if VARIABLE.match(c) and not (sig in true and among_names(c, term, atoms, sig))]
            for c in names:
                lower.setdefault(c, []).append((str(term), s))
            if not names and sig in true and not other_case(s, term, atoms, sig, set_by, true):
                shapes.setdefault(str(term), (sig, s))
    lower = {c: places for c, places in lower.items() if not re.search(rf"(?<![\w']){re.escape(c)}(?![\w'(])", facts)
             and not is_value(c, code)}
    said = [lowercase_text(lower, own)] if lower else []
    if nothing and not facts.strip():
        said.append(f"no facts of an instance were given: {listed(nothing)} {'has' if len(nothing) == 1 else 'have'} no rule in this code, so nothing that needs "
                    "them is true. Give the name of an instance to run on its facts")
    else:
        said += [cause(f"{listed([sig])} has no rule and no fact here, so it is never true" + (alike(sig, true) or ": a wrong name, unless this instance just has none"), where, own)
                 for sig, where in list(nothing.items())[:SAID]]
    said += [cause(f"{term} matches no atom: the atoms of {listed([sig])} are like {found[sig].symbol}" + (" (names in quotes ' are not the names without them)" if "'" in term else ""), [s], own) for term, (sig, s) in list(shapes.items())[:SAID]]
    empty = [sig for sig in rules if sig not in true and not sig[0].startswith("__")]
    if empty and not (nothing and not facts.strip()):
        roots = [] if said else [(sig, s) for sig in empty for s in rules[sig] if all(a in true for a, _ in reads(body_of(s)).atoms)]
        said.append(cause(f"never true here, though {'it has' if len(empty) == 1 else 'they have'} rules: {listed(empty[:8])}" + (" and others" if len(empty) > 8 else "")
                    + ("; each condition of these rules has atoms, but never all together" if roots else ""), [s for _, s in roots[:2]], own))
    return said


def other_case(statement, term, atoms, sig, set_by: set[str], true: set) -> bool:
    """Whether a condition that matches no atom is only a case this instance has not: its numbers are what no atom has (p(X,2)
    when all are p(_,1)), and other rules make the predicates of the head true."""
    heads = [head for head, _ in head_atoms(statement.head)] if statement.ast_type == T.Rule else []
    return bool(heads) and all(head in true for head in heads) and matched(_AnyValue()(term), atoms, sig, set_by)


class _AnyValue(ast.Transformer):
    """A term with a variable in place of each number."""

    def visit_SymbolicTerm(self, term):
        return ast.Variable(term.location, "_") if term.symbol.type == clingo.SymbolType.Number else term


def head_atoms(head) -> list:
    """The atoms a head makes true, as (signature, term)."""
    if head.ast_type in (T.Aggregate, T.Disjunction):
        return reads([e.literal for e in head.elements]).atoms
    if head.ast_type == T.HeadAggregate:
        return reads([e.condition.literal for e in head.elements]).atoms
    return reads([head]).atoms if head.ast_type == T.Literal else []


def is_value(name: str, code: list) -> bool:
    """Whether the code uses a lowercase name as a value: in a fact, or in the head of a rule that no variable of its body
    could mean (q(1,a) :- ... is a value; q(i) :- p(i) is not)."""
    for s in code:
        if s.ast_type != T.Rule:
            continue
        inside = {c for _, term in reads(body_of(s)).atoms for c in constants(term)} | {c for c, _ in reads(body_of(s)).odd}
        if name not in inside and any(name in constants(term) for _, term in head_atoms(s.head)):
            return True
    return False


def matched(term, atoms, sig, set_by: set[str]) -> bool:
    """Whether some atom of the grounding matches an atom of a rule (true when there are too many to look at)."""
    if any(c in set_by for c in constants(term)) or all(a.ast_type == T.Variable for a in term.arguments):
        return True
    return any(k >= SCAN or matches(term, a.symbol) for k, a in enumerate(atoms.by_signature(*sig)))


def anywhere(name: str, atoms, sig) -> bool:
    """Whether a lowercase name is a value in the atoms of a predicate."""
    word = re.compile(rf"(?<![\w']){re.escape(name)}(?![\w'(])")
    return any(k >= SCAN or word.search(str(a.symbol)) for k, a in enumerate(atoms.by_signature(*sig)))


def among_names(name: str, term, atoms, sig) -> bool:
    """Whether a lowercase name is where the atoms of the predicate have names too (up in move(X,up), when all are
    move(_,down)): a value this instance has not, not a variable."""
    places = [k for k, a in enumerate(term.arguments) if constant(a) and str(a) == name]
    return bool(places) and all(any(k >= SCAN or a.symbol.arguments[place].type == clingo.SymbolType.Function
                                    for k, a in enumerate(atoms.by_signature(*sig))) for place in places)


def lowercase_text(lower: dict[str, list], own: str) -> str:
    """The lowercase names that match nothing: what they are, and how to write a variable."""
    names = list(lower)
    shown = "; ".join(list(dict.fromkeys(where for c in names for where, _ in lower[c]))[:SAID])
    held = sorted((s for c in names for _, s in lower[c]), key=line)
    from core.asp import variables
    taken = sorted({c.upper() for c in names for _, s in lower[c] if c.upper() in variables([s])})
    return cause(f"{', '.join(names)} {'is a constant' if len(names) == 1 else 'are constants'}, not {'a variable' if len(names) == 1 else 'variables'}: "
            f"a name that starts with a lowercase letter is one fixed value, and here nothing has it, so these never hold as meant: {shown}. "
            f"A variable starts with an uppercase letter: write {', '.join(c[0].upper() + c[1:] for c in names)}"
            + (f" ({', '.join(taken)} {'is' if len(taken) == 1 else 'are'} already a variable of some of these rules: the same name is the same value, so take another name only when it is another value)" if taken else "")
            + ", in the whole rule", held, own)


def alike(sig: tuple[str, int], true: set) -> str:
    """The predicates that a predicate without rules may have been meant to be."""
    others = sorted(s for s in true if s[0] == sig[0])
    near = get_close_matches(sig[0], sorted({n for n, _ in true if not n.startswith("__")}), n=1, cutoff=0.8)
    if others:
        return f"; there is {listed(others)}: another number of arguments is another predicate"
    return f"; there is {listed(s for s in sorted(true) if s[0] == near[0])}" if near else ""


def unsafe(own: str, first: int, messages: list[str]) -> list[str]:
    """Why each variable clingo calls unsafe is so, and what binds it. first: the line of the program where the own
    rules start (those before are of the templates)."""
    from core.asp import statements
    code = {(s.location.begin.line, s.location.begin.column): s for s in statements(own)[0] if s.ast_type != T.Program}
    said = []
    for m in (m for message in messages for m in UNSAFE.finditer(message)):
        statement = code.get((int(m.group(1)) - first + 1, int(m.group(2))))
        names = sorted(set(re.findall(r"note: '([A-Z_][\w']*)' is unsafe", m.group(0)))) if statement else []
        reasons = {}
        for name in names:
            if reason := why_unsafe(name, statement, names):
                reasons.setdefault(reason, []).append(name)
        said += [cause(f"{', '.join(same)}: {reason}", [statement], own) for reason, same in reasons.items()]
    return list(dict.fromkeys(said))[:2 * SAID]


def why_unsafe(name: str, statement, others: list[str]) -> str:
    """Where an unsafe variable is, and what would bind it; "" when it takes its value from an aggregate on other unsafe
    variables (others): they are the cause."""
    from core.asp import variables
    body = list(statement.body) if hasattr(statement, "body") else []
    holding = [lit for lit in body if name in variables([lit])]
    if not holding:
        return "no condition of the body has it: add one that gives its values, a positive atom with it"
    if any(lit.ast_type == T.Literal and lit.atom.ast_type == T.BodyAggregate and str(lit.atom.left_guard and lit.atom.left_guard.term) == name
           and variables([lit]) & (set(others) - {name}) for lit in holding):
        return ""
    bounds = {}  # the first bound of each side, as a term of a range
    for lit in holding:
        if lit.ast_type != T.Literal or lit.atom.ast_type != T.Comparison or lit.sign != ast.Sign.NoSign:
            continue
        terms = [lit.atom.term] + [g.term for g in lit.atom.guards]
        for guard, left, right in zip(lit.atom.guards, terms, terms[1:]):
            for one, other, op in ((left, right, guard.comparison), (right, left, ORDERS.get(guard.comparison))):
                if op in ORDERS and str(one) == name and name not in variables([other]):
                    side = "to" if op in (C.LessThan, C.LessEqual) else "from"
                    step = {C.LessThan: "-1", C.GreaterThan: "+1"}.get(op, "")
                    bounds.setdefault(side, f"{other}{step}")
    kinds = {"not": "after not", "compare": "in comparisons", "aggregate": "inside an aggregate", "atom": "in arithmetic inside an atom"}
    where = dict.fromkeys(kinds["compare" if lit.ast_type == T.Literal and lit.atom.ast_type == T.Comparison
                                else "atom" if lit.ast_type == T.Literal and lit.atom.ast_type == T.SymbolicAtom and lit.sign == ast.Sign.NoSign
                                else "not" if lit.ast_type == T.Literal and lit.atom.ast_type == T.SymbolicAtom else "aggregate"] for lit in holding)
    cure = (f"put {name} = {bounds['from']}..{bounds['to']} in place of its two bounds" if len(bounds) == 2
            else "add a positive atom that has all the values it can take")
    return f"only {' and '.join(where)} ({'; '.join(short(lit) for lit in holding[:3])}), which gives no value: {cure}"


def number_of(term) -> int | None:
    """The integer a term is, None when it is another term."""
    try:
        return int(str(term))
    except ValueError:
        return None


def line(statement) -> int:
    """The line a statement starts at."""
    return statement.location.begin.line


def short(node) -> str:
    """A node on one line, cut."""
    text = " ".join(str(node).split())
    return text if len(text) <= RULE else text[:RULE] + "..."


def source(lines: list[str], begin, end) -> str:
    """The text of a rule between two positions, on one line, without its comments."""
    rows = lines[begin.line - 1:end.line]
    rows[-1] = rows[-1].encode()[:end.column - 1].decode(errors="ignore")
    rows[0] = rows[0].encode()[begin.column - 1:].decode(errors="ignore")
    return " ".join(" ".join(row.split("%", 1)[0] for row in rows).split())


def element(statement) -> str:
    """An element of #minimize or #maximize as a statement of its own."""
    weight, most = opposite(statement.weight)
    terms = ",".join([f"{weight}" + (f"@{statement.priority}" if str(statement.priority) != "0" else ""), *map(str, statement.terms)])
    return f"#{'maximize' if most else 'minimize'}{{ {terms} : {', '.join(map(str, statement.body))} }}."


def opposite(weight) -> tuple:
    """(the weight, whether the most is asked): the parser reads #maximize as #minimize of the opposite weight."""
    most = weight.ast_type == T.UnaryOperation and weight.operator_type == ast.UnaryOperator.Minus
    return (weight.argument, True) if most else (weight, False)


def written(statement, own: str) -> str:
    """A rule as the encoding writes it, on one line."""
    text = source(own.splitlines(), statement.location.begin, statement.location.end)
    if statement.ast_type == T.Minimize and not text.startswith(":~"):  # the parser gives one for each element
        text = element(statement)
    return text if len(text) <= WRITTEN else text[:WRITTEN] + "..."


def cause(what: str, rules: list, own: str, then: str = "") -> str:
    """A cause: what is wrong, the rules it is in, one on each line, and what follows."""
    shown = list(dict.fromkeys(written(s, own) for s in rules))
    return "\n".join([what + (":" if shown else "")] + [f"    {text}" for text in shown[:RULES]]
                     + ([f"    (and {len(shown) - RULES} more)"] if len(shown) > RULES else []) + ([then] if then else []))


def listed(signatures) -> str:
    """Predicates as name/arity."""
    return ", ".join(f"{name}/{arity}" for name, arity in signatures)
