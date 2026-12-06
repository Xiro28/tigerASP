"""Templater: the code of a subtask made a dumbo-asp template, by code (no LLM), and an encoding expanded by dumbo-asp
with the origin of each of its rules.

The template of subtask S1, saved in templates/S1.lp of the problem folder:

    __template__("tiger/S1").
    __doc__("goal of the subtask").
    the rules of the subtask
    __end__.

It is stateless: never registered in dumbo-asp (expand_program with register_templates=False), defined and applied in
the same program. Its helper predicates (every predicate it defines but its "in" and "visible", also the new names of
the renamings of the library templates it applies) become local (__name), which dumbo-asp renames with a new UUID at
every application. The cost tuples of its weak constraints and #minimize/#maximize get its id (tagged), so that two
templates penalizing the same tuple both pay.

An encoding applies templates with __apply_template__("tiger/S1", (in_name, problem_predicate), ...) or
__apply_template__("@dumbo/<library template>", ...): expand() expands each call with dumbo-asp and says where each
predicate of the expanded program comes from: the template whose application defines it (S1, or the name of a library
template) or the encoding's own rules; the run statistics are split by subtask with it.
"""

import re

import clingo
from clingo import ast

from core.asp import analyze, names, rename
from core.dumbo import SymbolicProgram, Template as DumboTemplate

CALL = re.compile(r"__apply_template__\(\s*\"([^\"]+)\".*?\)\s*\.", re.S)  # a call of a template, and its name
PAIR = re.compile(r",\s*\(\s*[\w']+\s*,\s*([a-z][\w']*)\s*\)")  # the new name of a renaming (template_predicate, new_name)
OWN = "encoding"  # the origin of the encoding's own rules


def template_text(subtask) -> str:
    """The template of a subtask: its name, its goal as documentation, its rules with the helpers local and the costs
    tagged with its id."""
    body = tagged(local_helpers(subtask.applied or subtask.code, subtask.inputs + subtask.outputs), subtask.id.lower())
    doc = " ".join(subtask.goal.split()).replace("\\", " ").replace('"', "'")  # one line: a string cannot hold a newline
    return f'__template__("tiger/{subtask.id}").\n__doc__("{doc}").\n{body.strip()}\n__end__.\n'


WRAPPER = re.compile(r'^(__template__\(".*"\)|__doc__\(".*"\)|__end__)\.[ \t]*\n?', re.M)  # the lines template_text adds


def unwrapped(text: str) -> str:
    """A template of the folder without the lines template_text adds (__template__, __doc__, __end__): what cat shows
    the agent, which writes only the rules of a subtask (the wrapping is the framework's)."""
    return WRAPPER.sub("", text)


def local_helpers(code: str, interface: list[str]) -> str:
    """The code with its helper predicates made local (__name): those its rules define and the new names of the
    renamings in its __apply_template__ calls, but the interface (in and visible)."""
    calls = CALL.findall(code) and [m.group(0) for m in CALL.finditer(code)]
    rules = CALL.sub("", code)
    named = {new for call in calls or [] for new in PAIR.findall(call)} | names(analyze(rules).heads if rules.strip() else set())
    helpers = {h for h in named if not h.startswith("__")} - names(interface)
    if not helpers:
        return code
    renamed = rename(code, {h: f"__{h}" for h in helpers})
    pair = re.compile(r",(\s*)(" + "|".join(map(re.escape, sorted(helpers))) + r")(\s*)\)")
    return CALL.sub(lambda m: pair.sub(r",\1__\2\3)", m.group(0)), renamed)


def tagged(code: str, tag: str) -> str:
    """The code with tag added to the tuple of every weak constraint and #minimize/#maximize element (as it is when it
    has none, or does not parse)."""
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


def applied_templates(code: str) -> list[str]:
    """The names of the templates an encoding applies, in order (tiger/S1, @dumbo/...)."""
    return list(dict.fromkeys(CALL.findall(code)))


def expand(code: str, templates: dict[str, str]) -> tuple[str, str, dict[str, str]]:
    """The encoding with its templates applied, expanded by dumbo-asp (without its __debug__ rules), why dumbo-asp
    cannot expand it ("" when it can), and where each predicate of the expansion comes from (origins: name -> the
    template whose application defines it, S1 for tiger/S1 or the library template's name, else OWN for the encoding's
    own rules). templates: the folder's templates by name (tiger/S1 -> its text). Each call is expanded alone, with the
    templates it applies before it (dumbo-asp gives its local predicates new names at every application, so this is
    the program dumbo-asp would make of the whole), then the encoding's own rules follow."""
    calls = [m.group(0) for m in CALL.finditer(code)]
    if not calls:
        return code, "", {name: OWN for name in names(analyze(code).heads)}
    parts, found = [], {}
    for call in calls:
        text, error = expanded_call(call, templates)
        if error:
            return "", error, {}
        parts.append(text)
        found |= {name: origin_of(call) for name in names(analyze(text).heads)}
    own = CALL.sub("", code).strip()
    found |= {name: OWN for name in names(analyze(own).heads)} if own else {}
    return "\n".join(parts + [own]), "", found


def expanded_call(call: str, templates: dict[str, str]) -> tuple[str, str]:
    """One __apply_template__ call expanded by dumbo-asp, and why it cannot be ("" when it can)."""
    name = CALL.match(call).group(1)
    if not name.startswith("@dumbo/") and name not in templates:
        return "", f"there is no template {name} (the templates of the folder: {', '.join(templates) or 'none'})"
    try:
        rules = DumboTemplate.expand_program(SymbolicProgram.parse(templates.get(name, "") + call), register_templates=False)
    except Exception as e:  # noqa: BLE001 - what dumbo-asp says is an error of the encoding
        return "", f"dumbo-asp cannot expand {call.strip()} ({str(e).splitlines()[0][:300] if str(e) else type(e).__name__})"
    return "\n".join(str(r) for r in rules if not str(r).startswith("__debug__(")), ""


def origin_of(call: str) -> str:
    """The origin of the rules of a call: S1 for tiger/S1, the library template's name for @dumbo/<name>."""
    return CALL.match(call).group(1).removeprefix("tiger/").removeprefix("@dumbo/")
