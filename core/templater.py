"""Templater: an encoding with its __apply_template__ calls of the library (@dumbo/..., @lib/...) expanded by
dumbo-asp, with the origin of each predicate. The helper predicates of a template (__name) are renamed at every
application (dumbo-asp 0.5: __name_<prefix>_<n>, the same text at every expansion of the same code); dumbo-asp gives
the cost tuples of each application its id, so two applications penalizing the same tuple both pay. expand() expands
each call and says which template (or the encoding's own rules) defines each predicate."""

import re


from core.asp import analyze, names
from dumbo_asp.primitives.programs import SymbolicProgram
from dumbo_asp.primitives.templates import Template as DumboTemplate

CALL = re.compile(r"__apply_template__\(\s*\"([^\"]+)\".*?\)\s*\.", re.S)  # a call of a template, and its name
OWN = "encoding"  # the origin of the encoding's own rules

# dumbo-asp registers its core templates the first time one is asked for, and not safely for threads: the first thread
# sets an empty registry and fills it, a second one finds it already set and fails on a template not yet there
# ("Unknown template: @dumbo/collect arguments (arity 2)": the first benchmark of version 41 with two workers). They
# are registered here, at import, before any thread starts.
DumboTemplate.core_templates()


def applied_templates(code: str) -> list[str]:
    """The names of the templates an encoding applies, in order (@dumbo/..., @lib/...)."""
    return list(dict.fromkeys(CALL.findall(code)))


def expand(code: str) -> tuple[str, str, dict[str, str]]:
    """The encoding with its templates expanded (without __debug__ rules), why dumbo-asp cannot expand it ("" when
    it can), and the origin of each predicate (a library template, or OWN). Each call is expanded alone, then the own
    rules follow."""
    if error := unended_calls(code):
        return "", error, {}
    calls = [m.group(0) for m in CALL.finditer(code)]
    if not calls:
        return code, "", {name: OWN for name in names(analyze(code).heads)}
    parts, found = [], {}
    for call in calls:
        text, error = expanded_call(call)
        if error:
            return "", error, {}
        parts.append(text)
        found |= {name: origin_of(call) for name in names(analyze(text).heads)}
    own = own_part(code)
    found |= {name: OWN for name in names(analyze(own).heads)} if own.strip() else {}
    return "\n".join(parts + [own]), "", found


def own_part(code: str) -> str:
    """The encoding's own rules: the code without its calls, each call left as the newlines it had, so that a line of
    them is the same line of the encoding (located: clingo's errors said on the encoding's lines)."""
    return CALL.sub(lambda m: "\n" * m.group(0).count("\n"), code)


def unended_calls(code: str) -> str:
    """Why some __apply_template__ calls of the code are not ended by a full stop ("" when all are): without it the
    call runs on into the rules after it, and dumbo-asp's error shows the rest of the file."""
    found = []
    for m in re.finditer(r"__apply_template__\s*\(", code):
        depth, i, quoted = 1, m.end(), False
        while i < len(code) and depth:
            quoted = quoted != (code[i] == '"')
            depth += 0 if quoted else (code[i] == "(") - (code[i] == ")")
            i += 1
        if depth or not code[i:].lstrip(" \t").startswith("."):
            line = code[:m.start()].count("\n") + 1
            found.append(f"line {line}: {' '.join(code[m.start():i].split())[:200]}")
    if not found:
        return ""
    return ("these __apply_template__ calls are not ended by a full stop right after their closing parenthesis: "
            + "; ".join(found) + ". Write each call as __apply_template__(...). with the full stop after the ')'")


def expanded_call(call: str) -> tuple[str, str]:
    """One __apply_template__ call expanded by dumbo-asp, and why it cannot be ("" when it can)."""
    from core.library import supplementary_template  # here: core.library imports this file
    name = CALL.match(call).group(1)
    if name.startswith("@lib/"):
        if (defined := supplementary_template(name)) is None:
            return "", f"there is no template {name} in the library (search_templates shows them)"
    elif not name.startswith("@dumbo/"):
        return "", f"there is no template {name}: the templates of the library are @dumbo/<name> and @lib/<name> (search_templates shows them)"
    else:
        defined = ""
    try:
        rules = DumboTemplate.expand_program(SymbolicProgram.parse(defined + call), prefix="auto")
    except Exception as e:  # noqa: BLE001 - what dumbo-asp says is an error of the encoding
        said = str(e).splitlines()[0][:300] if str(e) else type(e).__name__
        if "no nesting" in said:
            said = (f"the code of {name} holds the lines of a template (__template__, __doc__ or __end__): a template cannot "
                    "hold another one; its code must be only rules")
        return "", f"dumbo-asp cannot expand {' '.join(call.split())[:300]} ({said})"
    return "\n".join(str(r) for r in rules if not str(r).startswith("__debug__(")), ""


RULE_LINES = 8  # lines of a rule shown with an error; of a longer one, the line of the error
BLOCK = re.compile(r"<block>:(\d+):\d+(?:-\d+)?(?::\d+)?:")  # where clingo puts an error: <block>:22:1-48: or <block>:32:1-34:43:


def located(error: str, code: str) -> tuple[str, list[str]]:
    """An error of the expanded encoding said on the encoding: each place becomes a line of its own rules, or the
    template it is in with the line of its call; and the templates the error comes from."""
    named = [m.group(1) for m in re.finditer(r'dumbo-asp cannot expand __apply_template__\(\s*"([^"]+)"', error)]
    if named or not BLOCK.search(error):
        return error, named
    spans, start, found = [], 1, []
    for m in CALL.finditer(code):
        text, failed = expanded_call(m.group(0))
        if failed:
            return error, []
        spans.append((start, m.group(1), code[:m.start()].count("\n") + 1))
        start += text.count("\n") + 1

    def place(m: re.Match) -> str:
        line = int(m.group(1))
        if line >= start:
            return f"line {line - start + 1}:"
        _, name, at = max(s for s in spans if s[0] <= line)
        found.append(name)
        return f"in the rules of template {name} (applied at line {at}):"
    said = BLOCK.sub(place, error)
    return said, list(dict.fromkeys(found))


def on_code(error: str, code: str) -> str:
    """An error said on the lines of the encoding (located), with the rules in place of the numbers of the lines, which the model
    does not see: under the messages of a rule, the rule as it is written."""
    said, shown = [], None
    for text in error.splitlines():
        m = re.match(r"line (\d+): ?|in the rules of template .+? \(applied at line (\d+)\):", text)
        rule = rule_at(code, int(m.group(1) or m.group(2))) if m else shown
        if shown and rule != shown:
            said.append(shown)
        shown = rule
        said.append(text[m.end():] if m and m.group(1) else re.sub(r" \(applied at line \d+\)", "", text))
    return re.sub(r"\bline \d+: ", "", "\n".join(said + ([shown] if shown else [])))


def rule_at(code: str, number: int) -> str:
    """The rule a line of some code is in, indented, also when it does not parse: from after the line that ends the rule before it
    to the line that ends it; when it is long, the line alone."""
    lines = [row.split("%", 1)[0].rstrip() for row in code.splitlines()]
    if not 0 < number <= len(lines):
        return ""
    first = last = number - 1
    while first and lines[first - 1] and not lines[first - 1].endswith("."):
        first -= 1
    while last + 1 < len(lines) and lines[last] and not lines[last].endswith("."):
        last += 1
    rows = lines[first:last + 1] if last - first < RULE_LINES else [lines[number - 1]]
    return "\n".join(f"    {row}" for row in rows if row)


def origin_of(call: str) -> str:
    """The origin of the rules of a call: the library template's name for @dumbo/<name> and @lib/<name>."""
    return CALL.match(call).group(1).removeprefix("@dumbo/").removeprefix("@lib/")
