"""The rules of an encoding in words: a controlled natural language, always the same sentence for the same form of rule,
the sentences of core/prompts/clingo.md. No LLM: the words come from the parsed rule, so they say what the code says and
not what its author meant. The atoms stay as written; the words say what clingo does with them (what is chosen and how
many, for which cases a rule holds, what is counted once)."""

import re

from clingo import ast

from core.asp import statements

T = ast.ASTType
GREATER, LESS, AT_MOST, AT_LEAST, DIFFERENT, EQUAL = range(6)  # ast.ComparisonOperator
SIGNS = {GREATER: ">", LESS: "<", AT_MOST: "<=", AT_LEAST: ">=", DIFFERENT: "!=", EQUAL: "="}
MIRRORED = {GREATER: LESS, LESS: GREATER, AT_MOST: AT_LEAST, AT_LEAST: AT_MOST, DIFFERENT: DIFFERENT, EQUAL: EQUAL}  # 1 <= x is x >= 1
QUANTITY = {GREATER: "more than", LESS: "less than", AT_MOST: "at most", AT_LEAST: "at least", DIFFERENT: "any number but", EQUAL: "exactly"}
COUNT, SUM, SUM_PLUS, MIN, MAX = range(5)  # ast.AggregateFunction
TEMPLATE = "__apply_template__"
_PARENTHESES = re.compile(r"(?<=[(,])\(([^(),]+)\)(?=[,)])")  # those the parser adds: p((T-1)) is p(T-1)


def in_words(code: str, templates: dict[str, str] | None = None) -> str:
    """Each rule of some code as written, and under it what it says; "" when the code does not parse. templates: the
    description of each template, by the name it is applied with: what its application says."""
    lines, last = code.splitlines(), None
    found = []
    for statement in statements(code)[0]:
        if statement.ast_type in (T.Program, T.Comment):
            continue
        written = source(lines, statement.location.begin, statement.location.end)
        if statement.ast_type == T.Minimize and not written.startswith(":~"):  # the parser gives one for each element
            written = element(statement)
        found += ([] if written == last else [written]) + ["    " + (applied(statement, templates or {}) or _PARENTHESES.sub(r"\1", sentence(statement)))]
        last = written
    return "\n".join(found)


def source(lines: list[str], begin, end) -> str:
    """The text of a rule between two positions, on one line, without its comments."""
    rows = lines[begin.line - 1:end.line]
    rows[-1] = rows[-1].encode()[:end.column - 1].decode(errors="ignore")
    rows[0] = rows[0].encode()[begin.column - 1:].decode(errors="ignore")
    return " ".join(" ".join(row.split("%", 1)[0] for row in rows).split())


def sentence(statement) -> str:
    """What a statement says."""
    kind = statement.ast_type
    if kind == T.Rule:
        return rule(statement.head, list(statement.body))
    if kind == T.Minimize:
        return optimum(statement)
    if kind == T.ShowSignature:
        return f"The answer shows the atoms of {statement.name}/{statement.arity}." if statement.name else "The answer shows only what the other #show say."
    if kind == T.ShowTerm:
        return f"The answer shows {statement.term}{such_that(' for every', names(statement.term), list(statement.body))}."
    if kind == T.Definition:
        return f"{statement.name} stands for {statement.value}."
    return f"{statement}"


# ---------------------------------------------------------------- the statements


def rule(head, body: list) -> str:
    """A rule: a constraint, a choice, or atoms that hold when the body does."""
    if head.ast_type == T.Literal and head.atom.ast_type == T.BooleanConstant and not head.atom.value:
        return f"It is wrong when {there_are(outside(body))}{all_of(body)}."
    if head.ast_type == T.Aggregate:
        cases = f"For every {', '.join(outside(body))} such that {all_of(body)}: choose" if outside(body) else f"When {all_of(body)}: choose" if body else "Choose"
        return f"{cases} {quantity(head, choice=True)} of the atoms {atoms_of_set(head, outside(body))}."
    said = literal(head) if head.ast_type == T.Literal else either(head) if head.ast_type == T.Disjunction else str(head)
    mine = names(head) if head.ast_type == T.Literal else outside(body)
    text = (f"for every {', '.join(mine)}: " if mine else "") + said
    text += f" when {there_are([v for v in outside(body) if v not in mine])}{all_of(body)}." if body else "."
    return text[0].upper() + text[1:] if mine else text


def applied(statement, templates: dict[str, str]) -> str:
    """The application of a template: its predicates with yours, then its description, as the library has it; "" for any
    other statement."""
    symbol = getattr(getattr(getattr(statement, "head", None), "atom", None), "symbol", None)
    if getattr(symbol, "name", "") != TEMPLATE:
        return ""
    name, *pairs = symbol.arguments
    renamed = ", ".join(f"its {p.arguments[0]} is your {p.arguments[1]}" for p in pairs if len(getattr(p, "arguments", [])) == 2)
    described = {call.lower(): text for call, text in templates.items()}.get(str(name).strip('"').lower(), "")
    return f"The template {name} is applied" + (f", where {renamed}" if renamed else "") + (f". What it does: {' '.join(described.split())}" if described else ".")


def either(head) -> str:
    """A head with more than one atom."""
    return "at least one is true of: " + "; ".join(f"{e.literal}" + such_that(" for every", names(e.literal), list(e.condition)) for e in head.elements)


def element(statement) -> str:
    """An element of #minimize or #maximize as a statement of its own."""
    weight, most = opposite(statement.weight)
    terms = ",".join([f"{weight}" + (f"@{statement.priority}" if str(statement.priority) != "0" else ""), *map(str, statement.terms)])
    return f"#{'maximize' if most else 'minimize'}{{ {terms} : {', '.join(map(str, statement.body))} }}."


def opposite(weight) -> tuple:
    """(the weight, whether the most is asked): the parser reads #maximize as #minimize of the opposite weight."""
    most = weight.ast_type == T.UnaryOperation and weight.operator_type == ast.UnaryOperator.Minus
    return (weight.argument, True) if most else (weight, False)


def optimum(statement) -> str:
    """An element of #minimize or #maximize, or a weak constraint."""
    weight, most = opposite(statement.weight)
    level = "" if str(statement.priority) == "0" else f", at level {statement.priority}"
    return (f"The best answer has the {'largest' if most else 'smallest'} sum of {weight} over the distinct "
            f"{tuple_of([weight, *statement.terms])}{condition_of([weight, *statement.terms], list(statement.body), [])}{level}.")


# ---------------------------------------------------------------- the parts of a body


def all_of(body: list, known: list[str] = ()) -> str:
    """A body: all its literals (known: the variables of the rule outside it)."""
    known = [*known, *outside(body)]
    said = [(f"({conditional(b, known)})" if len(body) > 1 else conditional(b, known)) if b.ast_type == T.ConditionalLiteral else literal(b, known) for b in body]
    return ", ".join(said[:-1]) + " and " + said[-1] if len(said) > 1 else "".join(said)


def literal(node, known: list[str] = ()) -> str:
    """A literal: an atom, true or not, a comparison or an aggregate."""
    atom, sign = node.atom, node.sign
    if atom.ast_type == T.SymbolicAtom:
        some = "_" in every_name(atom)
        if sign == ast.Sign.Negation:
            return f"no {atom} is true" if some else f"{atom} is not true"
        return ("it is not the case that " if sign else "") + ("no " if sign and some else "some " if some else "") + f"{atom} is " + ("not true" if sign and not some else "true")
    said = aggregate(atom, known) if atom.ast_type in (T.BodyAggregate, T.Aggregate) else comparison(atom) if atom.ast_type == T.Comparison else str(atom)
    return ("it is not the case that " if sign == ast.Sign.Negation else "") + said


def comparison(atom) -> str:
    """A comparison as written; X = 1..N is every integer between them."""
    if len(atom.guards) == 1 and atom.guards[0].comparison == EQUAL and atom.guards[0].term.ast_type == T.Interval:
        return f"{atom.term} is an integer from {atom.guards[0].term.left} to {atom.guards[0].term.right}"
    return " ".join([bare(atom.term)] + [f"{SIGNS[g.comparison]} {bare(g.term)}" for g in atom.guards])


def bare(term) -> str:
    """A term without the parentheses the parser puts around an operation or a range."""
    return str(term)[1:-1] if term.ast_type in (T.BinaryOperation, T.Interval) and str(term).startswith("(") else str(term)


def conditional(node, known: list[str] = ()) -> str:
    """An atom with a condition (a(X) : b(X)), in a body or in a head."""
    free = [v for v in names(node.literal) if v not in known]
    return literal(node.literal, known) + such_that(" for every", free, list(node.condition), known)


def aggregate(atom, known: list[str]) -> str:
    """An aggregate and what it is compared with."""
    if atom.ast_type == T.Aggregate:
        return f"{quantity(atom)} are true of the atoms {atoms_of_set(atom, known)}"
    left, value = atom.left_guard, value_of(atom, known)
    if left and not atom.right_guard and left.comparison == EQUAL and left.term.ast_type == T.Variable:
        return f"{left.term} is {value}"
    return f"{value} is {quantity(atom)}"


def value_of(atom, known: list[str]) -> str:
    """What an aggregate computes: over a set, so what is equal counts once."""
    elements = list(atom.elements)
    if atom.function == COUNT:
        return "the number of " + " or ".join(f"distinct {tuple_of(e.terms)}{condition_of(e.terms, list(e.condition), known)}" for e in elements)
    if atom.function in (MIN, MAX):
        return f"the {'smallest' if atom.function == MIN else 'largest'} " + " or ".join(
            f"{e.terms[0]}{condition_of(e.terms[:1], list(e.condition), known)}" for e in elements)
    positive = "positive " if atom.function == SUM_PLUS else ""
    return "the sum of " + " and of ".join(
        f"{positive}{e.terms[0]} over the distinct {tuple_of(e.terms)}{condition_of(e.terms, list(e.condition), known)}" for e in elements)


def condition_of(terms, condition: list, known: list[str]) -> str:
    """The condition of an element of an aggregate; the variables that are not in its tuple are said apart."""
    if not condition:
        return ""
    others = [v for v in outside(condition) if v not in known and v not in names(*terms)]
    said = (f"for some {', '.join(others)}, " if others else "") + all_of(condition, known)
    return f" such that ({said})" if len(condition) > 1 else f" such that {said}"


def atoms_of_set(node, known: list[str]) -> str:
    """The atoms of a choice (or of a set in a body), and the values they take: known: the variables of the rule's body."""
    said = []
    for e in node.elements:
        condition = list(e.condition)
        free = [v for v in dict.fromkeys(names(e.literal) + outside(condition)) if v not in known]
        where = f" where {', '.join(free)} {'is any value' if len(free) == 1 else 'are any values'} such that {all_of(condition)}" if condition and free else f" if {all_of(condition)}" if condition else ""
        said.append(f"{e.literal}{where}")
    return "; ".join(said)


def quantity(node, choice: bool = False) -> str:
    """How many, from the bounds of a choice or of an aggregate."""
    left, right = node.left_guard, node.right_guard
    if left and right and left.comparison == right.comparison == AT_MOST:
        if str(left.term) == str(right.term):
            return f"exactly {left.term}"
        if str(left.term) == "0":
            left = None
    bounds = ([f"{QUANTITY[MIRRORED[left.comparison]]} {bare(left.term)}"] if left else []) + ([f"{QUANTITY[right.comparison]} {bare(right.term)}"] if right else [])
    ranges = [g.term for g in (left, right) if g and g.term.ast_type == T.Interval] if choice else []
    all_at_once = "".join(f" (every value of {bare(t)} is a bound, all at once)" for t in ranges)  # { ... } 0..1 is at most 0 and at most 1
    return (" and ".join(bounds) or "any number") + all_at_once


# ---------------------------------------------------------------- variables


def such_that(every: str, mine: list[str], body: list, known: list[str] = ()) -> str:
    """ for every X such that <body>, or  when <body> without variables."""
    if not body:
        return ""
    free = [v for v in dict.fromkeys(mine + outside(body)) if v not in known]
    return f"{every} {', '.join(free)} such that {all_of(body)}" if free else f" when {all_of(body)}"


def there_are(found: list[str]) -> str:
    """The variables a rule looks for."""
    return f"there {'is' if len(found) == 1 else 'are'} {', '.join(found)} such that " if found else ""


def tuple_of(terms) -> str:
    """The tuple of an element of an aggregate."""
    return str(terms[0]) if len(terms) == 1 else f"({','.join(map(str, terms))})"


def every_name(*nodes) -> list[str]:
    """The variables of some nodes, in order, _ too."""
    found: list[str] = []

    class Names(ast.Transformer):
        def visit_Variable(self, variable):
            found.append(variable.name)
            return variable
    for node in nodes:
        Names()(node)
    return list(dict.fromkeys(found))


def names(*nodes) -> list[str]:
    """The variables of some nodes, in order, without _."""
    return [v for v in every_name(*nodes) if v != "_"]


def outside(body: list) -> list[str]:
    """The variables of a body, in order, without those only inside an aggregate or a condition."""
    found = []
    for b in body:
        if b.ast_type == T.ConditionalLiteral:
            continue
        if b.atom.ast_type in (T.BodyAggregate, T.Aggregate):
            found += names(*[g.term for g in (b.atom.left_guard, b.atom.right_guard) if g])
        else:
            found += names(b)
    return list(dict.fromkeys(found))
