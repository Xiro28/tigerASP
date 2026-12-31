"""Why clingo refuses some code (a syntax error), said from the words of the rule it refuses, without the LLM: clingo names only
the symbol it did not expect, and there is no parsed rule (AST) to read. Each cause says what the rule has that clingo has
not, and how to write it."""

import re
from dataclasses import dataclass

TOKEN = re.compile(r'(?P<string>"(?:\\.|[^"\\])*")|(?P<block>%\*.*?\*%)|(?P<comment>%[^\n]*)|(?P<directive>#[a-z]+\+?)|(?P<variable>_*[A-Z][\w\']*)'
                   r"|(?P<name>_*[a-z][\w']*)|(?P<number>\d+)|(?P<sign>:-|:~|\.\.|!=|<=|>=|<<|>>|\*\*|//|&&|\|\||[^\s])", re.S)
ERROR = re.compile(r"<block>:(\d+):(\d+)[-\d:]*: error: syntax error")
AGGREGATES = ("#count", "#sum", "#sum+", "#min", "#max")
COMPARED = ("=", "!=", "<", ">", "<=", ">=")
ARITHMETIC = ("+", "-", "*", "/", "\\", "..", "**")
OPEN, CLOSED = "({[", ")}]"
OPERATORS = {"mod": ("\\", "the modulo"), "div": ("/", "the integer division"),
             "//": ("/", "the integer division"), "is": ("=", "the assignment"), "and": (",", "and"), "&&": (",", "and")}
AFTER = r"\s*%\s*(\d+|[A-Z]\w*|\()"  # what follows a % written for the modulo, not for a comment
SAID = 6  # causes said


@dataclass
class Word:
    """A word or a sign of some code: its text, what it is (a group of TOKEN), its line and column from 1, where it ends in the code."""

    text: str
    kind: str
    line: int
    column: int
    end: int


def words(code: str) -> list[Word]:
    """The words of some code, without its comments."""
    found = []
    for m in TOKEN.finditer(code):
        if m.lastgroup not in ("comment", "block"):
            found.append(Word(m.group(), m.lastgroup, code.count("\n", 0, m.start()) + 1, m.start() - code.rfind("\n", 0, m.start()), m.end()))
    return found


def refused(own: str, first: int, messages: list[str]) -> list[str]:
    """Why clingo refuses the encoding's own rules. first: the line of the program where they start."""
    found = words(own)
    if found and all(w.kind in ("name", "variable") or w.text in "/." for w in found) and "\n" not in own.strip():
        return [f'the code is only "{own.strip()}": write there the whole program, every rule of it']
    said = []
    for row, column in (m.groups() for message in messages for m in ERROR.finditer(message)):
        if int(row) < first:  # in the rules of a template
            continue
        at = next((i for i, w in enumerate(found) if (w.line, w.column) >= (int(row) - first + 1, int(column))), len(found))
        said += unfinished(own, found, at) or rule_causes(statement(found, at))
    return list(dict.fromkeys(said))[:SAID]


def statement(found: list[Word], at: int) -> list[Word]:
    """The words of the statement the word at is in, from after the period before it to its own; the weight of a weak constraint
    and what is written after the period on the same line of a #show stay with it."""
    ends = [i for i, w in enumerate(found) if w.text == "." and not (i + 1 < len(found) and found[i + 1].text == "[")]
    start = max((i + 1 for i in ends if i < at), default=0)
    return found[start:next((i for i in ends if i >= at), len(found)) + 1]


def unfinished(own: str, found: list[Word], at: int) -> list[str]:
    """The rule before the refused word, when that word starts a line and nothing ended the rule: a missing period, or a %
    written for the modulo, that hides the rest of the line."""
    if not at:
        return []
    before = found[at - 1]
    if at < len(found) and found[at].line == before.line or before.text == ".":
        return []
    rest = own[before.end:].split("\n", 1)[0]
    if re.match(AFTER, rest) and (before.text == ")" or before.kind in ("variable", "number")):
        return ["% starts a comment, so the rest of the line after it is lost: the modulo is \\, as in X \\ 2"]
    line = own.splitlines()[before.line - 1].strip()
    if at == len(found):
        return [f"the code ends inside a rule: every rule ends with a period. Its last line: {line}"]
    begins = found[at].kind in ("name", "directive") or found[at].text in (":-", ":~", "{") or [w.text for w in found[at + 1:at + 2]] == ["{"]
    if not begins or before.text in COMPARED + ARITHMETIC + (",", ";", ":", ":-", "(", "{", "not"):
        return []
    if found[at].column > 1:
        return [f"after this line there is no comma, if the rule goes on, or no period, if it ends: {line}"]
    return [f"no period ends the rule before it, so clingo reads the two as one: every rule ends with a period. The line without it: {line}"]


def rule_causes(rule: list[Word]) -> list[str]:
    """What a refused statement has that clingo has not."""
    text = [w.text for w in rule]
    directive = text[0] if text else ""
    if directive == "#show":
        return show_causes(rule)
    if directive == "#const":
        return [f"the name of a constant starts with a lowercase letter: write {lowered(w.text)}, here and in every rule that uses it"
                for w in rule[1:2] if w.kind == "variable"]
    if len(rule) == 4 and rule[0].kind == "name" and text[1] == "/" and rule[2].kind == "number":
        return [f"each predicate to show needs its own #show: #show {''.join(text)}"]
    if rule and rule[0].kind == "variable" and text[1:2] == [":-"]:
        return [f"the head of a rule is an atom, and {directive} alone is a variable: write p({directive}) :- ..."]
    if text.count(":-") > 1:
        return ["a rule has one :- only: a second rule needs its own head and a period before it"]
    if directive == ":~" and "]" in text and text[-1] == ".":
        return ["a weak constraint has its period before the weight, and none after it: :~ p(X). [1@2,X]"]
    said = []
    if directive in ("#minimize", "#maximize") and ("[" in text or "@" in text[partner(rule, 1):] if len(text) > 1 else False):
        said.append(f"the weight and its level are inside the braces, before the other terms: {directive}{{ W@2,X : p(X,W) }}")
    return said + capital_causes(rule) + operator_causes(rule) + group_causes(rule) + aggregate_causes(rule) + element_causes(rule)


def show_causes(rule: list[Word]) -> list[str]:
    """One #show with more than one predicate."""
    text = [w.text for w in rule]
    named = [f"{text[i - 1]}/{text[i + 1]}" for i in range(1, len(rule) - 1) if text[i] == "/" and rule[i - 1].kind == "name" and rule[i + 1].kind == "number"]
    return [f"a #show takes one predicate: write {' '.join(f'#show {n}.' for n in named)}"] if len(named) > 1 else []


def capital_causes(rule: list[Word]) -> list[str]:
    """Variables written with arguments: a predicate whose name starts with an uppercase letter."""
    names = list(dict.fromkeys(w.text for w, then in zip(rule, rule[1:]) if w.kind == "variable" and then.text == "("))
    return [f"the name of a predicate starts with a lowercase letter, and {n} is a variable: write {lowered(n)}(...), in every rule that has it" for n in names]


def operator_causes(rule: list[Word]) -> list[str]:
    """Operators of other languages."""
    said = []
    for before, w, then in zip(rule, rule[1:], rule[2:]):
        if before.text in (",", ";", ":", ":-") or then.text in (",", ".", ";"):
            continue
        if then.text == "(" and before.text != ")" and before.kind not in ("variable", "number"):
            continue  # a predicate with this name, as in not in(X) or { in(X) : ... }: an operator comes after a term
        if w.text in OPERATORS:
            said.append(operator_text(w.text, f"{before.text} {OPERATORS[w.text][0]} {then.text}" if {before.text, then.text}.isdisjoint("()") else ""))
        elif w.text in ("<<", ">>"):
            said.append(f"clingo has no {w.text}: X {w.text} N is X {'*' if w.text == '<<' else '/'} 2**N")
        elif w.text == "in":
            said.append("clingo has no in: a range is X = 1..N, and a choice among names needs a predicate that lists them, p(a). p(b). and then p(X)")
    return list(dict.fromkeys(said))


def operator_text(sign: str, example: str) -> str:
    """What clingo writes in place of an operator of another language."""
    right, what = OPERATORS[sign]
    return f"clingo has no {sign}: {what} is {right}" + (f", here {example}" if example else ", as in X \\ 2" if right == "\\" else "")


def group_causes(rule: list[Word]) -> list[str]:
    """Parentheses around conditions: an "or", a negated group, a comparison used as a number."""
    said, inner = [], 0
    for i, w in enumerate(rule):
        before = rule[i - 1] if i else None
        if w.text != "(" or before and (before.kind in ("name", "variable") and before.text not in ("not", "or", "and") or before.kind == "directive"):
            continue
        inside = rule[i + 1:partner(rule, i)]
        if i < inner or in_arguments(rule, i):  # said with the parentheses around it; a tuple or a pool of an atom
            continue
        level = [x.text for x, deep in depths(inside) if not deep]
        compared = any(x.text in COMPARED for x in inside)
        if before and before.text in ARITHMETIC and compared:
            said.append("a comparison is a condition, not a number (1 or 0), so it is not part of an operation: write one rule for each case")
        elif before and before.text == "not" and ("," in level or ";" in level or compared or partner(rule, i) + 1 < len(rule) and rule[partner(rule, i) + 1].text in ".,;"):
            said.append("not is for one atom, never for a group in parentheses: name the group with a rule of its own, r(X) :- p(X), q(X). and then write not r(X)")
        elif (";" in level or "or" in level) and (compared or "or" in level or atoms_in(inside)):
            said.append("a body has no \"or\" and no parentheses around conditions: name what the parentheses say with one rule for each case, "
                        "r(X,Y) :- p(X), p(Y), X < Y. and r(X,Y) :- p(X), p(Y), X = Y, q(Y). (p: an atom that gives the values), and then write r(X,Y) in their place"
                        + (". Two pairs compare as they are: (A,B) != (C,D) when they differ in A or in B, (A,B) < (C,D) when A < C, or A = C and B < D" if compared else ""))
            inner = partner(rule, i)
        elif compared and "," in level:
            said.append("there are no parentheses around conditions: a comma already means \"and\", so write them without")
    if not said and any(w.text == "or" or w.text == "||" for w in rule[1:]):
        said.append("clingo has no or: write one rule for each case")
    return list(dict.fromkeys(said))


def aggregate_causes(rule: list[Word]) -> list[str]:
    """Aggregates in an operation, in another aggregate, or compared with one another."""
    said, reach = [], -1
    for i, w in enumerate(rule):
        if w.text not in AGGREGATES or i + 1 >= len(rule) or rule[i + 1].text != "{":
            continue
        end = partner(rule, i + 1)
        before, then = rule[i - 1].text if i else "", rule[end + 1].text if end + 1 < len(rule) else ""
        if i < reach:
            said.append(f"an aggregate cannot be inside the braces of another: give its value to a predicate first, q(X,N) :- p(X), N = {w.text}{{ ... }}. and then use q(X,N) inside")
        elif before in ARITHMETIC or then in ARITHMETIC:
            said.append(f"an aggregate is never part of an operation (no 1 + {w.text}{{ ... }}, no sum of two): give it a variable, N = {w.text}{{ ... }}, and compute after it, M = N + 1. "
                        "The sum of two aggregates is also one, with the elements of both: #sum{ W,X : p(X,W) ; W,X,q : q(X,W) }")
        elif then in COMPARED and end + 2 < len(rule) and rule[end + 2].text in AGGREGATES:
            said.append("two aggregates are not compared directly: give each a variable, N = #count{ ... }, M = #count{ ... }, and then compare N and M")
        reach = max(reach, end)
    return list(dict.fromkeys(said))


def element_causes(rule: list[Word]) -> list[str]:
    """Variables alone where a condition is expected, and braces that count without #count."""
    said, outside = [], []
    for i, w in enumerate(rule):
        if w.text != "{":
            continue
        inside = rule[i + 1:partner(rule, i)]
        kind = rule[i - 1].text if i else ""
        for element in parted(inside, ";"):
            side = parted(element, ":")
            if kind not in AGGREGATES + ("#minimize", "#maximize") and len(side) > 1 and side[0] and side[0][0].kind == "variable" and (len(side[0]) == 1 or side[0][1].text == ","):
                said.append("inside { } alone, what is chosen is an atom, before the colon: { q(X) : p(X) }. To count, or to say that none exists, "
                            "write #count in front: #count{ X : p(X) } = 0")
            for x in [c[0].text for part in side[1:2] for c in parted(part, ",") if len(c) == 1 and c[0].kind == "variable"]:
                said.append(f"{x} stands alone after the colon, where each part is an atom or a comparison: "
                            + (f"a variable that only tells the elements apart goes before the colon, {kind}{{ W,{x} : ... }}" if kind in AGGREGATES else "write the atom that gives its values"))
    if ":-" in [w.text for w in rule]:
        body = rule[[w.text for w in rule].index(":-") + 1:]
        body = body[:-1] if body and body[-1].text == "." else body
        outside = [c[0].text for part in parted(body, ",") for c in parted(part, ";") if len(c) == 1 and c[0].kind == "variable"]
    return list(dict.fromkeys(said + [f"{x} stands alone in the body, where each part is an atom or a comparison: write the atom that gives its values" for x in outside]))


def partner(rule: list[Word], i: int) -> int:
    """Where the bracket at i closes (the end of the rule when it does not)."""
    deep = 0
    for k in range(i, len(rule)):
        deep += (rule[k].text in OPEN) - (rule[k].text in CLOSED)
        if deep <= 0:
            return k
    return len(rule)


def depths(some: list[Word]) -> list[tuple[Word, int]]:
    """Each word with the brackets open around it (a bracket: those around it)."""
    found, deep = [], 0
    for w in some:
        deep -= w.text in CLOSED
        found.append((w, deep))
        deep += w.text in OPEN
    return found


def parted(some: list[Word], sign: str) -> list[list[Word]]:
    """Some words split at a sign, outside every bracket."""
    parts = [[]]
    for w, deep in depths(some):
        if w.text == sign and not deep:
            parts.append([])
        else:
            parts[-1].append(w)
    return parts


def in_arguments(rule: list[Word], i: int) -> bool:
    """Whether the word at i is among the arguments of an atom."""
    around = []
    for before, w in zip([None, *rule], rule[:i]):
        if w.text in OPEN:
            around.append(w.text == "(" and before is not None and before.kind in ("name", "variable") and before.text not in ("not", "or", "and"))
        elif w.text in CLOSED and around:
            around.pop()
    return any(around)


def atoms_in(some: list[Word]) -> bool:
    """Whether some words have an atom with arguments."""
    return any(w.kind == "name" and then.text == "(" for w, then in zip(some, some[1:]))


def lowered(name: str) -> str:
    """A name as a predicate or a constant has it: its first letter lowercase, all of them when all are uppercase."""
    if name.isupper():
        return name.lower()
    start = len(name) - len(name.lstrip("_"))
    return name[:start] + name[start].lower() + name[start + 1:]
