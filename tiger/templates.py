"""Templates (dumbo-asp): how a solved subproblem becomes reusable code, and how a solution that applies templates
becomes a plain program.

The template of a node is its solution.lp, wrapped:

    __template__("@tiger/<path>").
    __doc__("<title>").
    <its rules, the helper predicates made local (__name), #show removed>
    __end__.

Its interface is the input and output predicates of its problem.md; the parent applies it with
    __apply_template__("@tiger/<path>", (template_predicate, parent_predicate), ...).
The templates available to a node: dumbo-asp's ("@dumbo/..."), those of the shared library ("lib/<name>",
tiger/library.py)
and those of its descendants. Only the ones applied are defined, each after the templates it applies.
"""

import fnmatch
from dataclasses import dataclass
import functools
import os
import re

import clingo
from clingo import ast

from tiger import asp, state
from tiger.asp import signature
from tiger.node import Node, current_names
from tiger.lazy import Lazy

SymbolicProgram = Lazy("dumbo_asp.primitives.programs", "SymbolicProgram")  # imported when first used
Template = Lazy("dumbo_asp.primitives.templates", "Template")  # imported when first used

APPLY = "__apply_template__"


def statements(code: str) -> list:
    """The statements of code (clingo's AST), its test blocks aside; ValueError with clingo's message when it does
    not parse."""
    from tiger import testblocks
    code = testblocks.strip(code)
    found: list = []
    messages: list[str] = []
    try:
        ast.parse_string(code, found.append, logger=lambda c, m: messages.append(m.strip()))
    except RuntimeError:
        raise ValueError("\n".join(messages) or "syntax error") from None
    return [s for s in found if s.ast_type != ast.ASTType.Program]


class _Predicates(ast.Transformer):
    """Collects the predicates (name, arity) of the statements, and renames them when given a mapping. In the
    renamings of an __apply_template__ call, (template_predicate, new_name), new_name has no arity: it is found as
    (name, None) and renamed when its name is renamed at some arity."""

    def __init__(self, rename: dict[tuple[str, int], str] | None = None):
        self.rename = rename or {}
        self.by_name = {name: new for (name, _), new in self.rename.items()}
        self.found: set[tuple[str, int | None]] = set()

    def visit_SymbolicAtom(self, atom):
        symbol = atom.symbol
        if symbol.ast_type == ast.ASTType.Pool:  # p(a;b): each atom of the pool, renamed alike
            return atom.update(symbol=symbol.update(arguments=[
                self.visit_SymbolicAtom(atom.update(symbol=s)).symbol for s in symbol.arguments]))
        if symbol.ast_type == ast.ASTType.Function and symbol.name:
            if symbol.name == APPLY:
                return atom.update(symbol=symbol.update(arguments=[self._pair(a) for a in symbol.arguments]))
            key = (symbol.name, len(symbol.arguments))
            self.found.add(key)
            if key in self.rename:
                return atom.update(symbol=symbol.update(name=self.rename[key]))
        elif symbol.ast_type == ast.ASTType.SymbolicTerm and symbol.symbol.type == clingo.SymbolType.Function:
            key = (symbol.symbol.name, 0)  # a predicate of arity 0
            self.found.add(key)
            if key in self.rename:
                return atom.update(symbol=symbol.update(symbol=clingo.Function(self.rename[key])))
        return atom

    def _pair(self, term):
        if term.ast_type == ast.ASTType.Function and not term.name and len(term.arguments) == 2:
            old, new = term.arguments
            name = _constant(new)
            if name:
                self.found.add((name, None))
                if name in self.by_name:
                    replaced = ast.SymbolicTerm(new.location, clingo.Function(self.by_name[name]))
                    return term.update(arguments=[old, replaced])
        return term


def _constant(term) -> str | None:
    """The name of a constant term (`edge` in `(link, edge)`), else None."""
    if term.ast_type == ast.ASTType.SymbolicTerm and term.symbol.type == clingo.SymbolType.Function \
            and not term.symbol.arguments and term.symbol.name:
        return term.symbol.name
    if term.ast_type == ast.ASTType.Function and term.name and not term.arguments:
        return term.name
    return None


def calls(code: str) -> list[tuple[str | None, list[tuple[str | None, str | None]]]]:
    """The template calls of code, in order: (template name, [(predicate of the template, predicate here), ...]);
    None for a part that is not a name. ValueError when code does not parse."""
    found = []
    for s in statements(code):
        if s.ast_type != ast.ASTType.Rule or s.head.ast_type != ast.ASTType.Literal \
                or s.head.atom.ast_type != ast.ASTType.SymbolicAtom:
            continue
        symbol = s.head.atom.symbol
        if symbol.ast_type != ast.ASTType.Function or symbol.name != APPLY or not symbol.arguments:
            continue
        first = symbol.arguments[0]
        name = first.symbol.string if first.ast_type == ast.ASTType.SymbolicTerm \
            and first.symbol.type == clingo.SymbolType.String else None
        pairs = []
        for argument in symbol.arguments[1:]:
            if argument.ast_type == ast.ASTType.Function and not argument.name and len(argument.arguments) == 2:
                pairs.append((_constant(argument.arguments[0]), _constant(argument.arguments[1])))
            else:
                pairs.append((None, None))
        found.append((name, pairs))
    return found


def predicates(code: str) -> set[tuple[str, int | None]]:
    """The predicates of code, (name, arity); (name, None) for a new name in an __apply_template__ call."""
    collect = _Predicates()
    for s in statements(code):
        collect(s)
    return collect.found


def renamed(code: str, mapping: dict[tuple[str, int], str]) -> str:
    rename = _Predicates(mapping)
    return "\n".join(str(rename(s)) for s in statements(code)) + "\n"


def template_of(node: Node, tests: bool = False) -> str:
    """The definition of node's template, from its solution; ValueError naming the node when it cannot be made. With
    tests: its examples (and the test blocks of its solution) as dumbo-asp's test blocks in it (tiger/testblocks.py)."""
    code = node.solution
    if code is None:
        raise ValueError(f"{node.template_name} has no solution.lp: it cannot be a template")
    try:
        text = _template(node, code)
        if tests:
            from tiger import testblocks
            if blocks := testblocks.template_tests(node):
                text = text.removesuffix("__end__.\n") + _indent(blocks) + "\n__end__.\n"
        return text
    except ValueError as e:
        raise ValueError(f"in the template {node.template_name} ({node.path / 'solution.lp'}): {e}") from None


def _indent(text: str) -> str:
    return "\n".join("    " + line if line.strip() else line for line in text.splitlines())


def _template(node: Node, code: str) -> str:
    doc = " ".join(node.title.split()).replace('"', "'")
    body = "\n".join("    " + line if line.strip() else line for line in template_body(node, code).splitlines())
    # its interface declared (dumbo-asp 0.28 takes the predicates of a template that declares none from its rules: an
    # input the solution does not read, mapped by a call, was an error there)
    interface = "".join(f"    __{role}__({name}, {arity}).\n" for role, sigs in (("input", node.inputs),
                                                                                  ("output", node.outputs))
                        for name, arity in dict.fromkeys(signature(s) for s in sigs))
    return f'__template__("{node.template_name}").\n    __doc__("{doc}").\n{interface}{body}\n__end__.\n'


def template_body(node: Node, code: str) -> str:
    """The rules of node's template: code with its helpers made local (__name) and without #show."""
    interface = {signature(s) for s in node.inputs + node.outputs}
    names = {name for name, _ in interface}
    found = predicates(code)
    helpers = {(n, a) for n, a in found if a is not None and (n, a) not in interface and not n.startswith("_")}
    helpers |= {(n, 0) for n, a in found if a is None and n not in names and not n.startswith("_")}
    body = [s for s in statements(renamed(code, {h: "__" + h[0] for h in helpers}))
            if s.ast_type not in (ast.ASTType.ShowSignature, ast.ASTType.ShowTerm)]
    return "\n".join(str(s) for s in body)


OWN_TEMPLATE = re.compile(r'(__template__\s*\(\s*"((?:[^"\\]|\\.)*)"\s*\)\s*\.)(.*?)(__end__\s*\.)', re.DOTALL)
DECLARED = re.compile(r'__(input|output)__\s*\(\s*"?([a-z_][A-Za-z0-9_\']*)"?\s*,\s*(\d+)')


# the form with names for the arguments (dumbo-asp 0.27): __input__(link(From,To), "..."), a tuple one argument
NAMED = re.compile(r'__(input|output)__\s*\(\s*([a-z_][A-Za-z0-9_\']*)\s*\(')


def _arity(text: str, start: int) -> int | None:
    """The number of arguments in text from start (just after the opening parenthesis) to its closing one, those in
    nested parentheses (a tuple) counted as one; None when it does not close."""
    depth, count, empty = 0, 1, True
    for c in text[start:]:
        if c == "(":
            depth += 1
        elif c == ")":
            if depth == 0:
                return 0 if empty else count
            depth -= 1
        elif c == "," and depth == 0:
            count += 1
        if not c.isspace() and c != ")":
            empty = False
    return None


def declared(body: str) -> dict[str, set[tuple[str, int]]]:
    """The interface a template of the program declares: {"input": {(name, arity)}, "output": {...}}, from
    `__input__(link, 2, ...)` and from `__input__(link(From,To), ...)`."""
    found: dict[str, set[tuple[str, int]]] = {"input": set(), "output": set()}
    for role, name, arity in DECLARED.findall(body):
        found[role].add((name, int(arity)))
    for m in NAMED.finditer(body):
        if (arity := _arity(body, m.end())) is not None:
            found[m.group(1)].add((m.group(2), arity))
    return found


def _own_helpers(body: str) -> tuple[set, set]:
    """The predicates a template of the program uses outside its declared interface (none, when it declares none),
    and those it reads with no rule of its own for them."""
    interface = set().union(*declared(body).values())
    if not interface:
        return set(), set()
    names = {name for name, _ in interface}
    found = predicates(body)
    helpers = {(n, a) for n, a in found if a is not None and (n, a) not in interface and not n.startswith("_")}
    helpers |= {(n, 0) for n, a in found if a is None and n not in names and not n.startswith("_")}
    from tiger import lint  # lint imports this module
    heads, _ = lint.defined_and_used(body)
    return helpers, {h for h in helpers if h not in heads and h[1] is not None}


def localized(code: str) -> str:
    """The templates of the program as tiger's own are: in one that declares its interface (__input__, __output__),
    every other predicate is its own (__name), as in a subproblem's template; one that declares none is left as
    dumbo-asp has it (every predicate not starting with __ shared)."""
    def local(m: re.Match) -> str:
        helpers, _ = _own_helpers(m.group(3))
        if not helpers:
            return m.group(0)
        from tiger import testblocks
        # renamed() reads the rules alone (statements() sets the test blocks aside): the blocks are kept after them,
        # a helper named in one renamed there too (they were lost, and the step said it had no tests)
        names = sorted({h[0] for h in helpers}, key=len, reverse=True)
        word = re.compile(r'("(?:[^"\\]|\\.)*")|(?<![A-Za-z0-9_\'])(' + "|".join(map(re.escape, names))
                          + r")(?![A-Za-z0-9_'])")  # a quoted string (a test's name) as it is
        tests = "".join("    " + word.sub(lambda w: w.group(1) or "__" + w.group(2), t.group(0)) + "\n"
                        for t in testblocks.BLOCK.finditer(m.group(3)))
        return m.group(1) + "\n" + renamed(m.group(3), {h: "__" + h[0] for h in helpers}) + tests + m.group(4)
    return OWN_TEMPLATE.sub(local, code)


def undeclared_reads(code: str) -> list[tuple[str, tuple[str, int]]]:
    """(template, predicate): what a template of the program that declares its interface reads without declaring
    it and without a rule of its own for it: its own there (localized), so nothing defines it."""
    found = []
    for m in OWN_TEMPLATE.finditer(code):
        try:
            _, unread = _own_helpers(m.group(3))
        except Exception:  # noqa: BLE001 - a block that does not parse: said elsewhere
            continue
        found += [(m.group(2), h) for h in sorted(unread)]
    return found


def library_templates(node: Node, shared: bool = True) -> dict[str, str]:
    """name -> definition, the templates of the shared library (tiger/library.py), when shared."""
    from tiger import library
    return library.definitions() if shared else {}


CALLED = re.compile(r'__apply_template__\(\s*"([^"]+)"')  # the name of an applied template


HIDE = "hide_templates"  # in the front matter of the root's problem.md: templates no node of the tree may apply
HIDE_ENV = "TIGER_HIDE_TEMPLATES"  # more of them, for one run: comma-separated


HIDDEN_TOPICS = ("utilities",)  # dumbo-asp's topics hidden in every tree: one rule each (a copy, a projection),
# clearer written out than applied through a mapping


@functools.cache
def hidden_by_default() -> tuple[str, ...]:
    """The templates hidden in every tree: the topics of HIDDEN_TOPICS, and those that need an external theory
    (clingo-dl, clingcon, clingo-lpx: tiger's solver runs plain clingo, and their values are no atoms of an answer
    set, so no output of a node could come from them)."""
    return tuple(sorted({n for e in Template.catalogue_entries()
                         if e.topic in HIDDEN_TOPICS or getattr(e, "theories", ())
                         for n in (e.name, *e.templates)}))


def hidden_patterns(node: Node) -> list[str]:
    """The names (or glob patterns: @dumbo/reachable*, lib/*) of the templates hidden in node's tree: dumbo-asp's
    utilities, those the root's problem.md or the environment names, and tiger's generated ones unless they are
    visible (tiger/generated.py)."""
    from tiger import generated
    value = node.root.meta.get(HIDE) or []
    found = list(hidden_by_default()) + ([] if generated.visible() else list(generated.names()))
    found += [value] if isinstance(value, str) else [str(v) for v in value] if isinstance(value, list) else []
    found += [p.strip() for p in os.environ.get(HIDE_ENV, "").split(",") if p.strip()]
    return found


def is_hidden(node: Node, name: str) -> bool:
    return any(fnmatch.fnmatchcase(name, p) for p in hidden_patterns(node))


def hidden_error(name: str, by: str = "") -> ValueError:
    return ValueError(f'{by + " applies " if by else ""}the template "{name}", which is hidden in this tree '
                      f'({HIDE} in the root\'s problem.md, or {HIDE_ENV}): write what it does instead')


def definitions(node: Node, code: str, tests: bool = False) -> str:
    """The definitions of the templates code applies, also through other templates, each after those it applies:
    from the library and the subproblems of node (dumbo-asp's are known to dumbo-asp). Others are not looked at, so
    a broken subproblem that code does not apply does not matter."""
    known = {name: (lambda text=text: text) for name, text in library_templates(node).items()}
    unsolved = set()
    for d in node.descendants():
        if d.solution is None:
            unsolved.add(d.template_name)
        else:
            known[d.template_name] = lambda d=d: template_of(d, tests)
    ordered: list[str] = []
    done: set[str] = set()

    def visit(name: str, path: list[str]) -> None:
        if name in path:
            raise ValueError(f"templates applying each other: {' -> '.join(path + [name])}")
        if name in unsolved:
            raise ValueError(f"{name} is applied, but it has no solution.lp yet")
        if name in done or name not in known:
            return
        text = known[name]()
        from tiger import testblocks  # a test block applies its own template: not a call of the definition
        for applied in CALLED.findall(testblocks.strip(text)):
            if is_hidden(node, applied):
                raise hidden_error(applied, name)
            visit(applied, path + [name])
        done.add(name)
        ordered.append(text)

    for name in CALLED.findall(code):
        if is_hidden(node, name):
            raise hidden_error(name)
        visit(name, [])
    return "\n".join(ordered)


def expand(node: Node, code: str | None = None) -> str:
    """The plain program of node's solution (or of code): its template calls expanded."""
    code = node.solution if code is None else current_names(code)
    if code is None:
        raise ValueError(f"{node.path} has no solution")
    from tiger import testblocks
    code = testblocks.strip(code)  # tests of the program: run by tiger check, not part of the program
    code = localized(code)  # a template of the program with an interface: its other predicates its own
    code = asp.shown_as_rules(code, node.outputs)  # an output written as a term shown: read as an atom
    if APPLY not in code and CLINGO_OPTION not in code:
        return asp.closed(clingo_head(node, code) + code)
    statements(code)  # a syntax error of the solution itself, said as clingo says it
    defined = definitions(node, code) if APPLY in code else ""  # an error in a subproblem's template names it
    try:
        expansion = Template.expand(SymbolicProgram.parse(defined + "\n" + code), prefix=prefix(node))
    except Exception as e:  # dumbo-asp: an unknown template, a wrong renaming, a malformed __clingo_option__ ...
        raise ValueError(f"expanding the templates of {node.template_name}: {_short(e)}{_meant(node, e)}") from None
    head = clingo_head(node, code, expansion.clingo_options)
    return asp.closed(head + "\n".join(str(r) for r in expansion.program) + "\n")


def _call_spans(code: str) -> list[tuple[int, int, int, str]]:
    """The template calls of code: (start, end, line, template), end just after the call's period; none in a
    comment."""
    found = []
    for m in CALLED.finditer(code):
        start = m.start()
        line_start = code.rfind("\n", 0, start) + 1
        if "%" in code[line_start:start]:
            continue
        depth, i, quoted = 0, code.index("(", start), False
        while i < len(code):
            c = code[i]
            if c == '"':
                quoted = not quoted
            elif not quoted and c == "(":
                depth += 1
            elif not quoted and c == ")":
                depth -= 1
                if depth == 0:
                    break
            i += 1
        end = code.find(".", i)
        if end < 0:
            continue
        found.append((start, end + 1, code.count("\n", 0, start) + 1, m.group(1)))
    return found


def origins(node: Node, code: str | None = None) -> dict[int, tuple[str, int]]:
    """The lines of expand(node, code) that a template call adds: line -> (the template, the line of its call in
    code). Found by expanding code with its first calls only (later ones blanked, so each call keeps its number and
    its own predicates their names): the lines the k-th call adds are those that appear with it. {} when code
    applies no template, or does not expand."""
    code = node.solution if code is None else code
    calls_ = _call_spans(code or "")
    if not calls_:
        return {}
    try:
        stages = []
        for k in range(len(calls_) + 1):
            staged = code
            for start, end, _, _ in reversed(calls_[k:]):
                staged = staged[:start] + "".join(c if c == "\n" else " " for c in staged[start:end]) + staged[end:]
            stages.append({" ".join(line.split()) for line in expand(node, staged).splitlines()})
        full = expand(node, code).splitlines()
    except ValueError:
        return {}
    found = {}
    for number, line in enumerate(full, 1):
        text = " ".join(line.split())
        if not text or text.startswith("#program") or text.startswith("%") or text in stages[0]:
            continue
        k = next((k for k in range(1, len(stages)) if text in stages[k]), None)
        if k is not None:
            found[number] = (calls_[k - 1][3], calls_[k - 1][2])
    return found


def expanded_view(node: Node, code: str | None = None) -> str:
    """The program as clingo gets it, its templates expanded, each call's rules under a comment that names it."""
    code = node.solution if code is None else code
    full, where, last = expand(node, code).splitlines(), origins(node, code), None
    shown = []
    for number, line in enumerate(full, 1):
        origin = where.get(number)
        if origin and origin != last:
            shown.append(f"% {origin[0]}, applied at line {origin[1]}:")
        elif not origin and last and line.strip() and not line.startswith("#program"):
            shown.append("% your rules:")
        if line.strip() and not line.startswith("#program"):
            last = origin
        shown.append(line)
    return "\n".join(shown)


def option_conflicts(node: Node, code: str) -> tuple[str, ...]:
    """The clingo options that the program and the templates it applies suggest with equally good values (left to
    clingo's default), as dumbo-asp resolves `__clingo_option__`."""
    code = testblocks_free(code)
    if APPLY not in code and CLINGO_OPTION not in code:
        return ()
    defined = definitions(node, code) if APPLY in code else ""
    try:
        return Template.expand(SymbolicProgram.parse(defined + "\n" + code), prefix=prefix(node)).clingo_option_conflicts
    except Exception:
        return ()  # an error of the expansion: lint says it


def testblocks_free(code: str) -> str:
    from tiger import testblocks
    return localized(testblocks.strip(current_names(code)))


def problem_options(node: Node) -> list[str]:
    """The clingo options of `clingo:` in the front matter of node's problem.md, else of its root's."""
    for n in (node, node.root):
        given = n.meta.get("clingo")
        if given:
            return asp.parse_options(" ".join(map(str, given)) if isinstance(given, list) else str(given))[0]
    return []


CLINGO_OPTION = "__clingo_option__"  # dumbo-asp's suggestion of a clingo option of the search


def clingo_head(node: Node, code: str, suggested: tuple[str, ...] = ()) -> str:
    """The directive an expanded program starts with: the options of the problem, those the program and its templates
    suggest (`__clingo_option__`, resolved by dumbo-asp), and those of code's own `%! clingo:` lines, a later one
    replacing an earlier one (code's lines do not survive the expansion of templates)."""
    return asp.directive(asp.merged(problem_options(node), asp.parse_options(" ".join(suggested))[0],
                                    asp.directives(code)))


def prefix(node: Node) -> str:
    """The prefix of the local names of node's expansion (tiger_line_runs for tiger/line/runs): the same program
    expands to the same text, and the expansions of different nodes have different local names."""
    return re.sub(r"[^A-Za-z0-9_]", "_", node.template_name.lstrip("@"))


UNKNOWN = re.compile(r"Unknown template: ([^.\n]+?)\. Error validating")


def _meant(node: Node, error: Exception) -> str:
    """For an unknown template whose name with @ is a template ("dumbo/x" for "@dumbo/x"): the name meant."""
    found = UNKNOWN.search(str(error))
    if not found or found.group(1).startswith("@"):
        return ""
    meant = "@" + found.group(1).strip()
    if meant in set(all_names(node)):
        return f'. Did you mean "{meant}"? Every template name starts with @'
    return ""


def _short(error: Exception) -> str:
    text = str(error)
    return text if len(text) < 300 else text[:300] + "..."


def available(node: Node, shared: bool = True) -> list[tuple[str, str]]:
    """(name, documentation) of every template node's solution may apply (with shared, those of the shared library
    too): the hidden ones left out."""
    found = [(str(name), Template.core_template(name).documentation or "")
             for name in Template.core_template_names()]
    for name, text in library_templates(node, shared).items():
        found.append((name, _doc(text)))
    for d in node.descendants():
        if d.solution is not None and not state.aside(d):  # set aside: not applied, not offered (tree.set_aside)
            found.append((d.template_name, f"{d.title}  (input {', '.join(d.inputs)}; output {', '.join(d.outputs)})"))
    return [(name, doc) for name, doc in found if not is_hidden(node, name)]


def all_names(node: Node) -> list[str]:
    """Every template of node's tree, the hidden ones included."""
    return ([str(n) for n in Template.core_template_names()] + list(library_templates(node))
            + [d.template_name for d in node.descendants() if d.solution is not None])


def _doc(text: str) -> str:
    for line in text.splitlines():
        if line.strip().startswith("__doc__("):
            return line.strip()[len('__doc__("'):].rstrip(").").rstrip('"')
    return ""


@dataclass(frozen=True)
class Info:
    """What is known of a template, wherever it comes from: dumbo-asp's catalogue gives a topic, an interface with
    roles and meanings, an example call, the family it belongs to (one per arity) and its guaranteed variant; the
    library and the tree give a title and an interface."""
    name: str  # a family of dumbo-asp is one entry, its name with "(arity N)"
    source: str  # "dumbo", "lib" or "tree"
    topic: str
    summary: str
    inputs: tuple[str, ...] = ()  # name/arity, or "name/arity: what it means" when known
    outputs: tuple[str, ...] = ()
    example: str = ""
    members: tuple[str, ...] = ()  # a family's templates, one per arity
    guaranteed: str = ""  # its variant that also requires what it computes to exist
    description: str = ""
    hidden: bool = False
    applied_by: tuple[str, ...] = ()  # the nodes of the tree whose solution applies it

    @property
    def names(self) -> tuple[str, ...]:
        return self.members or (self.name,)


LIBRARY_TOPIC = "shared library"
TREE_TOPIC = "this tree"


def _applied_by(node: Node) -> dict[str, list[str]]:
    """template name -> the nodes of node's tree whose solution applies it."""
    found: dict[str, list[str]] = {}
    for n in [node.root, *node.root.descendants()]:
        for name in sorted(set(CALLED.findall(n.solution or ""))):
            found.setdefault(name, []).append(n.template_name)
    return found


def catalogue(node: Node, hidden: bool = False) -> list[Info]:
    """Every template node's solution may apply, with what is known of each: dumbo-asp's by topic (in its order),
    then the shared library's, then the tree's solved subproblems; with hidden, the hidden ones too (marked)."""
    used = _applied_by(node)
    found = []
    for e in Template.catalogue_entries():
        members = tuple(e.templates) if len(e.templates) > 1 else ()
        names = members or (e.name,)
        found.append(Info(
            e.name, "dumbo", e.topic, e.summary,
            tuple(f"{p.name}/{'N' if members else p.arity}: {p.description}" for p in e.interface if p.role == "input"),
            tuple(f"{p.name}/{'N' if members else p.arity}: {p.description}" for p in e.interface
                  if p.role == "output"),
            e.example or "", members, e.guaranteed or "", e.description or "",
            all(is_hidden(node, n) for n in names), tuple(b for n in names for b in used.get(n, []))))
    from tiger import library
    for entry in library.entries():
        n = entry.node
        found.append(Info(entry.template_name, "lib", str(n.meta.get("topic") or LIBRARY_TOPIC), n.title,
                          tuple(n.inputs), tuple(n.outputs), description=n.description,
                          hidden=is_hidden(node, entry.template_name),
                          applied_by=tuple(used.get(entry.template_name, []))))
    for d in node.root.descendants():
        if d.solution is None or state.aside(d):
            continue
        found.append(Info(d.template_name, "tree", TREE_TOPIC, d.title, tuple(d.inputs), tuple(d.outputs),
                          description=d.description, hidden=is_hidden(node, d.template_name),
                          applied_by=tuple(used.get(d.template_name, []))))
    return [i for i in found if hidden or not i.hidden]


def info(node: Node, name: str) -> Info | None:
    """What is known of the template name (a member of a family, or a guaranteed variant, finds its entry)."""
    for i in catalogue(node, hidden=True):
        if name == i.name or name in i.members or (i.guaranteed and name == i.guaranteed):
            return i
    return None
