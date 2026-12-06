"""Templater: makes a dumbo-asp template of the code of every subtask, by code (no LLM), and applies it.

Every subtask that passes its checks becomes a template, saved by the pipeline in templates/<id>.lp:

    __template__("tiger/S1").
    __doc__("goal of the subtask").
    the rules of the subtask
    __end__.

The template is stateless: it is never registered in dumbo-asp (Template.expand_program with
register_templates=False; True would keep it in the registry of the process, like the @dumbo/ templates); it is
defined and applied in the same program, and lives only in its file. Its helper predicates (plain names in the
writer's code) become local (__name), which dumbo-asp renames with a new UUID at every application; no __static_
predicate (one UUID shared by every application). The "in" and "visible" predicates keep their names.

- Code written by the writer: the template holds its rules, helpers made local.
- Code that applies templates of the library: the template holds the writer's __apply_template__("@dumbo/...")
  calls and its adapters, their helpers made local the same way (the new names of the calls' renamings and the
  predicates the adapters define, but the in and visible ones); dumbo-asp expands the calls inside it.
The writer is never told about __: it names its helpers as it likes, and they become local here.
In both cases the code of the subtask becomes the expansion of __apply_template__("tiger/<id>"): every local
predicate gets its UUID from dumbo-asp, so the composer never renames them.
In the program the template of a subtask is applied with its neutral in/visible renamed onto the problem's predicates
(calls(): __apply_template__("tiger/S2", (edge, link), (reach, visited))): the renaming, written by the
decomposer, is the whole connection, done by dumbo-asp; an adapter rule reshapes an input of the instance only where
its form differs (entrance_edge(A,B) :- entrance_wire(A,B,_).).
Costs: the tuple of every weak constraint and #minimize/#maximize element of a subtask gets the id of its template
(tagged: [1@1,X] becomes [1@1,X,s3]): clingo counts equal tuples once, so two subtasks penalizing the same X would
otherwise pay once in all; inside one subtask nothing changes (the same tag on all its tuples). A reuse applies the
same template, with the same tag.
Everything goes through dumbo-asp, directives included (core/dumbo.py makes its parser accept every statement
clingo accepts): what it cannot expand is an error that goes back to the writer, never a second way.
"""

import re

import clingo
from clingo import ast

from core.asp import analyze, names, rename
from core.decomposer import Subtask
from core.dumbo import SymbolicProgram, Template as DumboTemplate


def make(subtask: Subtask) -> list[str]:
    """Make the template of a subtask (subtask.made) and use its expansion as the code; the errors (none when it
    works)."""
    written = library_call(subtask) if subtask.source == "template" else local_helpers(subtask)
    subtask.made = template_text(subtask, tagged(written, (subtask.reuse or subtask.id).lower()))
    code, error = applied(subtask)
    if error:
        return [error]
    subtask.code = code
    return []


def tagged(code: str, tag: str) -> str:
    """The code with tag added to the tuple of every weak constraint and #minimize/#maximize element (the code as it
    is when it has none, or does not parse: its checks say why)."""
    statements: list = []
    try:
        ast.parse_string(code, statements.append)
    except RuntimeError:
        return code
    costs = [s for s in statements if s.ast_type == ast.ASTType.Minimize]
    if not costs:
        return code
    for s in costs:
        s.terms = list(s.terms) + [ast.SymbolicTerm(s.location, clingo.Function(tag))]
    return "\n".join(str(s) for s in statements if s.ast_type != ast.ASTType.Program)


def name_of(subtask: Subtask) -> str:
    """The name of the template of a subtask (a reuse applies the template of the subtask it reuses)."""
    return f"tiger/{subtask.reuse or subtask.id}"


def template_text(subtask: Subtask, body: str) -> str:
    """The template: its name, the goal as documentation, the rules."""
    doc = " ".join(subtask.goal.split()).replace("\\", " ").replace('"', "'")  # one line: a string cannot hold a newline
    return f'__template__("{name_of(subtask)}").\n__doc__("{doc}").\n{body.strip()}\n__end__.\n'


def library_call(subtask: Subtask) -> str:
    """The writer's code that applies templates of the library, with their full names (@dumbo/<name>) and its helper
    predicates made local: __name in its rules and as the new name of a renaming in its calls."""
    code = subtask.applied
    for name in subtask.templates:
        code = code.replace(f'"{name}"', f'"@dumbo/{name}"')
    calls = CALL.findall(code)
    adapters = CALL.sub("", code)
    named = {new for call in calls for new in PAIR.findall(call)} | names(analyze(adapters).heads if adapters.strip() else set())
    helpers = {h for h in named if not h.startswith("__")} - names(subtask.inputs + subtask.outputs)
    if not helpers:
        return code
    code = rename(code, {h: f"__{h}" for h in helpers})
    pair = re.compile(r",\s*(" + "|".join(map(re.escape, sorted(helpers))) + r")\s*\)")  # (template_predicate, helper)
    return CALL.sub(lambda m: pair.sub(r", __\1)", m.group(0)), code)


CALL = re.compile(r"__apply_template__\(.*?\)\s*\.", re.S)  # a call of a template, in the writer's code
PAIR = re.compile(r",\s*([a-z]\w*)\s*\)")  # the new name of a renaming (template_predicate, new_name)


def local_helpers(subtask: Subtask) -> str:
    """The writer's code with its helper predicates (defined, not "in" or "visible") made local: __name."""
    helpers = names(analyze(subtask.code).heads) - names(subtask.inputs + subtask.outputs)
    return rename(subtask.code, {h: f"__{h}" for h in helpers}) if helpers else subtask.code


def applied(subtask: Subtask) -> tuple[str, str]:
    """The template applied once and expanded by dumbo-asp (without its __debug__ rules), and why dumbo-asp cannot
    ("" when it can)."""
    program = f'{subtask.made}__apply_template__("{name_of(subtask)}").\n'
    try:
        expanded = DumboTemplate.expand_program(SymbolicProgram.parse(program), register_templates=False)
    except Exception as e:
        return "", f"dumbo-asp cannot parse it ({str(e).splitlines()[0][:200]})"
    return "\n".join(str(r) for r in expanded if not str(r).startswith("__debug__(")), ""



def calls(subtask: Subtask) -> str:
    """The call that puts a subtask in the program: its template applied with its in/visible renamed onto the problem's
    predicates (dumbo-asp renames them); its adapters after it. Without renaming its names stay as they are."""
    renaming = "".join(f", ({n}, {subtask.rename[n]})" for n in sorted(names(subtask.inputs + subtask.outputs))
                       if subtask.rename.get(n, n) != n)
    call = f'__apply_template__("{name_of(subtask)}"{renaming}).'
    return f"{call}\n{subtask.adapters.strip()}" if subtask.adapters.strip() else call
