"""Templates (dumbo-asp): how a solved subproblem becomes reusable code, and how a solution that applies templates
becomes a plain program.

The template of a node is its solution.lp, wrapped:

    __template__("tiger/<path>").
    __doc__("<title>").
    <its rules, the helper predicates made local (__name), #show removed>
    __end__.

Its interface is the input and output predicates of its problem.md; the parent applies it with
    __apply_template__("tiger/<path>", (template_predicate, parent_predicate), ...).
The templates available to a node: dumbo-asp's ("@dumbo/..."), those of the library at the root ("lib/<name>")
and those of its descendants. Only the ones applied are defined, each after the templates it applies.
"""

import fnmatch
import os
import re
from pathlib import Path

import clingo
from clingo import ast

from tiger.asp import signature
from tiger.dumbo import SymbolicProgram, Template
from tiger.node import Node

APPLY = "__apply_template__"


def statements(code: str) -> list:
    """The statements of code (clingo's AST); ValueError with clingo's message when it does not parse."""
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


class _Tag(ast.Transformer):
    """Adds a term to the tuple of every weak constraint and #minimize element."""

    def __init__(self, tag: str):
        self.tag = tag

    def visit_Minimize(self, statement):
        term = ast.SymbolicTerm(statement.location, clingo.String(self.tag))
        return statement.update(terms=[*statement.terms, term])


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


def template_of(node: Node) -> str:
    """The definition of node's template, from its solution; ValueError naming the node when it cannot be made."""
    code = node.solution
    if code is None:
        raise ValueError(f"{node.template_name} has no solution.lp: it cannot be a template")
    try:
        return _template(node, code)
    except ValueError as e:
        raise ValueError(f"in the template {node.template_name} ({node.path / 'solution.lp'}): {e}") from None


def with_definitions(node: Node) -> str:
    """node's template after the definitions of the templates it applies (its subproblems', the library's): all
    a parent needs, but dumbo-asp's own templates, which dumbo-asp knows."""
    own = template_of(node)
    used = definitions(node, node.solution or "")
    return f"{used}\n{own}" if used else own


def _template(node: Node, code: str) -> str:
    doc = " ".join(node.title.split()).replace('"', "'")
    body = "\n".join("    " + line if line.strip() else line for line in template_body(node, code).splitlines())
    return f'__template__("{node.template_name}").\n    __doc__("{doc}").\n{body}\n__end__.\n'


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


def library_templates(node: Node) -> dict[str, str]:
    """name -> definition, the templates in the library of node's tree (library/<name>.lp)."""
    folder = node.library
    return {f"lib/{f.stem}": f.read_text() for f in sorted(folder.glob("*.lp"))} if folder.exists() else {}


CALLED = re.compile(r'__apply_template__\(\s*"([^"]+)"')  # the name of an applied template


HIDE = "hide_templates"  # in the front matter of the root's problem.md: templates no node of the tree may apply
HIDE_ENV = "TIGER_HIDE_TEMPLATES"  # more of them, for one run: comma-separated


def hidden_patterns(node: Node) -> list[str]:
    """The names (or glob patterns: @dumbo/reachable*, lib/*) of the templates hidden in node's tree."""
    value = node.root.meta.get(HIDE) or []
    found = [value] if isinstance(value, str) else [str(v) for v in value] if isinstance(value, list) else []
    found += [p.strip() for p in os.environ.get(HIDE_ENV, "").split(",") if p.strip()]
    return found


def is_hidden(node: Node, name: str) -> bool:
    return any(fnmatch.fnmatchcase(name, p) for p in hidden_patterns(node))


def hidden_error(name: str, by: str = "") -> ValueError:
    return ValueError(f'{by + " applies " if by else ""}the template "{name}", which is hidden in this tree '
                      f'({HIDE} in the root\'s problem.md, or {HIDE_ENV}): write what it does instead')


def definitions(node: Node, code: str) -> str:
    """The definitions of the templates code applies, also through other templates, each after those it applies:
    from the library and the subproblems of node (dumbo-asp's are known to dumbo-asp). Others are not looked at, so
    a broken subproblem that code does not apply does not matter."""
    known = {name: (lambda text=text: text) for name, text in library_templates(node).items()}
    unsolved = set()
    for d in node.descendants():
        if d.solution is None:
            unsolved.add(d.template_name)
        else:
            known[d.template_name] = lambda d=d: template_of(d)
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
        for applied in CALLED.findall(text):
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
    code = node.solution if code is None else code
    if code is None:
        raise ValueError(f"{node.path} has no solution")
    if APPLY not in code:
        return code
    statements(code)  # a syntax error of the solution itself, said as clingo says it
    defined = definitions(node, code)  # an error in a subproblem's template names it
    try:
        program = Template.expand_program(SymbolicProgram.parse(defined + "\n" + code), trace=True)
    except Exception as e:  # dumbo-asp: an unknown template, a wrong renaming, ...
        raise ValueError(f"expanding the templates of {node.template_name}: {_short(e)}") from None
    return numbered("\n".join(separate_costs(str(r) for r in program)) + "\n")


UUID = re.compile(r"_[0-9a-f]{8}_[0-9a-f]{4}_[0-9a-f]{4}_[0-9a-f]{4}_[0-9a-f]{12}")  # dumbo-asp's local names


def numbered(code: str) -> str:
    """The random ids dumbo-asp gives local predicates, as numbers in order of appearance: the same program
    expands to the same text every time."""
    ids: dict[str, str] = {}
    return UUID.sub(lambda m: ids.setdefault(m.group(0), f"_{len(ids) + 1}"), code)


BEGIN, END = "%* __apply_template__(", "%* __end__. *%"  # how dumbo-asp's trace marks an application


def separate_costs(rules) -> list[str]:
    """The rules of a traced expansion, without the trace, and with the cost tuples of each application of a template
    made its own: clingo counts a tuple once, so two applications penalizing the same tuple (two templates, or one
    applied twice) would pay once. Each application, nested ones too, gets a number, added to the tuples of its
    weak constraints and #minimize elements; the solution's own ones are left as they are."""
    found: list[str] = []
    stack: list[int] = []
    count = 0
    for rule in rules:
        if rule.startswith(BEGIN):
            count += 1
            stack.append(count)
        elif rule == END:
            stack.pop()
        elif stack and (rule.startswith(":~") or rule.startswith("#minimize") or rule.startswith("#maximize")):
            tag = _Tag(f"__application_{stack[-1]}")
            found += [str(tag(s)) for s in statements(rule)]
        else:
            found.append(rule)
    return found


def _short(error: Exception) -> str:
    text = str(error)
    return text if len(text) < 300 else text[:300] + "..."


def available(node: Node) -> list[tuple[str, str]]:
    """(name, documentation) of every template node's solution may apply: the hidden ones left out."""
    found = [(str(name), Template.core_template(name).documentation or "")
             for name in Template.core_template_names()]
    for name, text in library_templates(node).items():
        found.append((name, _doc(text)))
    for d in node.descendants():
        if d.solution is not None:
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


def promote(node: Node, name: str) -> Path:
    """Put node's template in the library of its tree, as lib/<name>: any node of the tree may then apply it."""
    text = template_of(node).replace(f'__template__("{node.template_name}")', f'__template__("lib/{name}")', 1)
    node.library.mkdir(exist_ok=True)
    file = node.library / f"{name}.lp"
    file.write_text(f"% from {node.template_name}; input {', '.join(node.inputs)}; output {', '.join(node.outputs)}\n" + text)
    return file
