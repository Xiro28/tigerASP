"""What keeps a program from running, or makes it read nothing, beyond what its examples say: clingo's errors
explained with the lines they point at, template calls that map a predicate to nothing, recursion whose numbers
grow without bound. The same for every agent: tiger's own (tiger/tools.py), the MCP server's and Claude Code's hook
(tiger/claude_code.py)."""

import re

from tiger import checks, lint, templates
from tiger.node import Node


def notes(node: Node, program: str) -> list[str]:
    """What tiger says with the results of a program that runs: template calls that read nothing, recursion that may
    never end."""
    return empty_template_inputs(node, program) + endless(program)


def template_roles(node: Node, name: str) -> dict[str, tuple[str, int]]:
    """The predicates of a template, by name: ("input" or "output", arity); {} when unknown (a template of the
    shared library)."""
    if name.startswith("@dumbo/"):
        try:
            from tiger.templates import Template  # with tiger's generated templates
            return {i.name: (i.role, i.arity) for i in Template.core_template(name).metadata.interface}
        except Exception:
            return {}
    sub = next((d for d in node.root.descendants() if d.template_name == name), None)
    if sub is None:
        return {}
    def split(s: str) -> tuple[str, int]:
        n, _, a = s.partition("/")
        return n, int(a or 0)
    return ({split(s)[0]: ("input", split(s)[1]) for s in sub.inputs}
            | {split(s)[0]: ("output", split(s)[1]) for s in sub.outputs})


# an optional input in a definition: `optional` after its description (dumbo-asp 0.27), or a description starting
# with "optional" (0.26: said in the text only, as dumbo-asp's own templates do)
OPTIONAL = re.compile(r'__input__\s*\(\s*"?([a-z_][A-Za-z0-9_\']*)[^.]*?(?:,\s*optional\s*\)|,\s*"optional\b)')


def optional_inputs(node: Node, name: str, code: str = "") -> set[str]:
    """The inputs of the template name that it works without (dumbo-asp's `__input__(..., optional)`): a call may
    leave them out. Of dumbo-asp's templates, a template of the program in code, or one of the shared library."""
    if name.startswith("@dumbo/"):
        try:
            from tiger.templates import Template
            return {i.name for i in Template.core_template(name).metadata.interface if i.role == "input" and (
                getattr(i, "optional", False) or re.match(r"optional\b", i.description or ""))}
        except Exception:
            return set()
    for m in templates.OWN_TEMPLATE.finditer(code):
        if m.group(2) == name:
            return set(OPTIONAL.findall(m.group(3)))
    return set(OPTIONAL.findall(templates.library_templates(node).get(name) or ""))


def endless(program: str) -> list[str]:
    """Recursive rules whose numbers grow with nothing in the rule to bound them: grounding never ends if the
    recursion can go round a cycle (lint cannot tell; one that cannot, as a walk to the edge of a grid, ends). Of an
    incremental program, its base part only (a step's rules are grounded once per horizon)."""
    found = lint.unbounded_recursion(program)
    if not found:
        return []
    return ["Grounding may never end: " + "; ".join(found) + ". It ends only if the recursion can never go round "
            "a cycle; if it can, bound the number in the rule (`L <= D`, with D given), or derive it from a finite "
            "domain (`step(N)`); for a shortest distance, compute it with a bound, or reach the targets with a "
            "recursion that carries no number."]


def empty_template_inputs(node: Node, program: str) -> list[str]:
    """Template calls that map a predicate the template reads to one that nothing defines with that arity (not the
    program, not the node's input, not another call): the template then reads nothing there. Two common mistakes:
    a mapping (A, B) read backwards, and a tuple written with one pair of parentheses too many (p(((R,C),V)) is
    p/1, not p/2)."""
    try:
        found = templates.calls(program)
        heads = lint.defined_and_used(program)[0]
    except Exception:
        return []
    given = {(n, int(a)) for n, _, a in (s.partition("/") for s in node.inputs) if a.isdigit()}
    roles = [(name, pairs, template_roles(node, name or "")) for name, pairs in found]
    made = {(b, role[a][1]) for _, pairs, role in roles for a, b in pairs if a and b and a in role
            and role[a][0] == "output"}
    defined = set(heads) | given | made
    said = []
    for name, pairs, role in roles:
        if not role:
            continue
        def signature(p: str) -> str:
            return f"{p}/{role[p][1]}"
        if unknown := sorted({a for a, _ in pairs if a and a not in role}):
            backwards = [(a, b) for a, b in pairs if a in unknown and b in role]  # in strawberry_vanilla, written
            # backwards four times after the rule alone was said
            said.append(f"`{name}` has no predicate {', '.join(unknown)}: its predicates are "
                        + ", ".join(f"{signature(p)} ({role[p][0]})" for p in sorted(role))
                        + ". In a mapping (A, B), A is the template's predicate and B the program's"
                        + (": " + "; ".join(f"write ({b}, {a}), not ({a}, {b})" for a, b in backwards)
                           if backwards else "") + ".")
        mapped = {a for a, _ in pairs if a}
        optional = optional_inputs(node, name or "", program)
        for a in sorted(p for p in role if role[p][0] == "input" and p not in mapped and p not in optional
                        and (p, role[p][1]) not in defined):
            said.append(f"`{name}` reads {signature(a)}, which the call does not map and nothing defines: the "
                        f"template gets no {a}. Map it, ({a}, your_predicate).")
        for a, b in pairs:
            if not (a and b and a in role and role[a][0] == "input"):
                continue
            arity = role[a][1]
            if (b, arity) in defined:
                continue
            other = sorted(n for p, n in defined if p == b)
            if other:
                said.append(f"`{name}` reads its {a}/{arity} from {b}/{arity}, but the program defines {b} with arity "
                            f"{', '.join(map(str, other))}: the template gets no {a}. A tuple is one argument: "
                            f"p((R,C),V) is p/2, p(((R,C),V)) is p/1.")
            else:
                said.append(f"`{name}` reads its {a} from {b}, which nothing defines: the template gets no {a}. In a "
                            f"mapping (A, B), A is the template's predicate and B the program's that gives it"
                            + (f"; the program defines {a} itself: map ({a}, {a}), or leave {a} out of the call"
                               if any(p == a for p, _ in heads) else "") + ".")
    return said


def run_errors(node: Node, code: str, outcomes: list[checks.Outcome]) -> list[str]:
    """What keeps code from running: clingo's errors (once each), template errors, lint errors of a solution, with
    the lines they point at and advice for a known mistake."""
    clingo = []
    for o in outcomes:
        if o.status == checks.ERROR:
            text = "\n".join([o.reason, *o.details])
            if text not in clingo:
                clingo.append(text)
    found = [i.text for i in lint.solution_errors(node, code)]
    if clingo or found:
        try:
            expanded = templates.expand(node, code)
        except Exception:
            expanded = None
        messages = "\n".join(clingo + found)
        lines = checks.quoted(messages, code, expanded)
        explained = checks.explain(messages, code, expanded)
        if explained:  # one item per line, the error in plain words: not clingo's messages as they are
            unlocated = [m for m in clingo if not checks.ERROR_LINE.search(m)]
            return (unlocated + [f for f in found if not checks.ERROR_LINE.search(f)] + explained
                    + [h for h in checks.hints(messages, lines, code) if not h.startswith("hint: safety")])
        found = clingo + found + lines + checks.hints(messages, lines, code)
    return found


def roles(node: Node, code: str, name: str) -> dict[str, tuple[str, int]] | None:
    """The predicates of the template name, by name: ("input" or "output", arity): a template of the program in code
    (what it declares), one of dumbo-asp or of a subproblem (template_roles), or of the shared library (what its
    definition declares). {} for a template whose predicates are not known; None when there is no such template."""
    for m in templates.OWN_TEMPLATE.finditer(code):
        if m.group(2) == name:
            declared = templates.declared(m.group(3))
            return ({p: ("input", a) for p, a in declared["input"]}
                    | {p: ("output", a) for p, a in declared["output"]})
    if found := template_roles(node, name):
        return found
    if (text := templates.library_templates(node).get(name)) is not None:
        declared = templates.declared(text)
        return {p: ("input", a) for p, a in declared["input"]} | {p: ("output", a) for p, a in declared["output"]}
    if name in templates.all_names(node):
        return {}
    return None


def apply_call(node: Node, code: str, name: str, mapping: list[tuple[str, str]]) -> tuple[str, list[str]]:
    """The call of the template name with mapping (the template's predicate, code's predicate: "name" or
    "name/arity"), for code: its text, and what is wrong with it (a predicate the template does not have, an arity
    that is not the template's, an input that nothing defines with its arity: not code, not the node's input, not
    another call). Pairs that map a predicate to itself are left out of the call."""
    from tiger import testblocks
    role = roles(node, code, name) or {}
    wrong, pairs, refused = [], [], set()
    for a, b in mapping:
        b_name, _, b_arity = b.partition("/")
        a, b_name = a.strip(), b_name.strip()
        refused.add(a)
        if role and a not in role:
            wrong.append(f"`{name}` has no predicate {a}: its predicates are "
                         + ", ".join(f"{p}/{role[p][1]} ({role[p][0]})" for p in sorted(role)))
            continue
        if role and b_arity.strip() and b_arity.strip() != str(role[a][1]):
            wrong.append(f"{a} is {a}/{role[a][1]} in `{name}`, and {b.strip()} has another arity")
            continue
        refused.discard(a)
        if a != b_name:
            pairs.append((a, b_name))
    try:
        program = templates.localized(testblocks.strip(code))
        heads = lint.defined_and_used(program)[0]
        calls = templates.calls(program)
    except Exception:  # code that does not parse: said by its results
        heads, calls = set(), []
    defined = set(heads) | {(n, int(k)) for n, _, k in (s.partition("/") for s in node.inputs) if k.isdigit()}
    for called, called_pairs in calls:
        if called == name:
            continue
        r = roles(node, code, called or "") or {}
        given = dict(called_pairs)
        defined |= {(given.get(p) or p, r[p][1]) for p in r if r[p][0] == "output"}
    mapped = dict(pairs)
    optional = optional_inputs(node, name, code) - {a.strip() for a, _ in mapping}  # left out of the call: the template
    # works without them
    for p in sorted(p for p in role if role[p][0] == "input" and p not in refused and p not in optional):
        target, arity = mapped.get(p, p), role[p][1]
        if (target, arity) in defined:
            continue
        other = sorted(k for n, k in defined if n == target)
        wrong.append(f"`{name}` reads {p}/{arity} from {target}/{arity}, which "
                     + (f"the program defines with arity {', '.join(map(str, other))} only" if other else
                        "nothing defines (not the program, not the input, not another template call)"))
    text = f'__apply_template__("{name}"' + "".join(f", ({a}, {b})" for a, b in pairs) + ")."
    return text, wrong
