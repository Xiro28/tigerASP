"""A program written a step at a time: each step of a plan is a piece of the program (what it does, the predicates it
defines, the template that does it, or a template of the program's own), and what a step derives can be seen before
the program is whole. The core of tiger's plan and next_step (tiger/tools.py), with no agent in it."""

import re

from tiger import asp, context, running, templates
from tiger.node import Node
from tiger.running import RUN_TIMEOUT

STEP_HORIZON = 2  # the steps an incremental draft is solved at while it has no goal yet (what its step rules derive)
STEP_ATOMS = 12  # atoms of each predicate a step defines, shown on the smallest example


def step_of(part: dict) -> dict:
    """A part of a plan as a step: its name, what it does, the predicates it defines, its template ("" for none)."""
    defines = part.get("defines") or []
    defines = [defines] if isinstance(defines, str) else defines
    template = " ".join(str(part.get("template") or "").split()).strip('"')
    return {"name": " ".join(str(part["name"]).split()), "does": " ".join(str(part.get("does", "")).split()),
            "defines": [" ".join(str(d).split()) for d in defines if str(d).strip()],
            "template": "" if template.lower() in ("", "none", "no", "-") or template.lower().startswith("none")
            else template}


def template_name(st: dict) -> str:
    """The name of the template of the program a step with no planned template is written as: the step's name."""
    return " ".join(str(st["name"]).replace('"', "").replace("\\", "").split()).lower() or "step"


def skeleton(st: dict) -> str:
    """How a step with no planned template is written: a template of the program, with its interface, applied once
    (dumbo-asp's syntax); its predicates stay global, the helpers only it uses start with __."""
    name = template_name(st)
    outputs = []
    for sig in st["defines"]:
        pred, arity = signature_of(sig)
        outputs.append(f'    __output__({pred}, {arity if arity is not None else "N"}, "what it holds").')
    doc = " ".join(str(st["does"]).replace('"', "'").split())
    return ("Write the step as a template of the program, with its interface, and apply it right after:\n"
            f'__template__("{name}").\n'
            f'    __doc__("{doc}").\n'
            '    __input__(p, N, "what it reads: an input of the problem, or what another step defines").\n'
            + "\n".join(outputs or ['    __output__(q, N, "what it defines").']) + "\n"
            "    % its rules\n"
            "__end__.\n"
            f'__apply_template__("{name}").\n'
            "What it declares (__input__, __output__) is shared with the rest of the program, under the same names; "
            "every other predicate in it is its own, as in a subproblem. What it reads from another step, earlier "
            "or later, is an __input__. (A template that does the step instead: apply it, and no template of your "
            "own is needed.)")


def signature_of(text: str) -> tuple[str, int | None]:
    """name/arity, or a bare name (any arity)."""
    name, _, arity = text.strip().partition("/")
    return name.strip(), int(arity) if arity.strip().isdigit() else None


def partial(program: str) -> "asp.Result":
    """A draft not complete yet, solved for what its steps derive: an incremental one that has an answer set at
    0 steps (no goal yet: its step rules never run) at STEP_HORIZON steps instead, when it has one there."""
    result = asp.solve(program, 1, RUN_TIMEOUT)
    if asp.incremental(program) and result.status == "SAT" and result.horizon == 0 and STEP_HORIZON:
        fixed = asp.solve(program, 1, RUN_TIMEOUT, horizon=STEP_HORIZON)
        if fixed.status == "SAT" and fixed.models:
            fixed.horizon = STEP_HORIZON
            return fixed
    return result


def view(node: Node, draft: str, steps: list[dict], step: int) -> str:
    """What step (an index of steps) derives in draft on the smallest example of node: the atoms of each predicate
    it defines (some), the assertions that fire. A draft before the last step is not the whole program: this is
    what tells."""
    st = steps[step]
    if not node.examples:
        return ""
    example = min(node.examples, key=lambda e: e.input.stat().st_size)
    try:
        program = templates.expand(node, draft)
    except ValueError as e:
        return f"Step {step + 1} ({st['name']}): the draft does not expand: {e}"
    result = partial(program + "\n" + example.input.read_text())
    head = f"Step {step + 1} of {len(steps)} ({st['name']}), on the smallest example ({example.name})" + (
        f" at {STEP_HORIZON} steps (incremental: the first number of steps with an answer set is 0 while no goal "
        f"asks for more)" if result.horizon == STEP_HORIZON and asp.incremental(program) else "") + ":"
    if result.status == "UNSAT":
        if found := running.rejecting(node, draft, example.name):
            return (head + " no answer set: the rules so far reject every answer there. Without any one of these "
                    "constraints of the draft there is an answer set: " + "; ".join(found) + ". Fix the one that "
                    "is wrong (run, with show, its body's atoms) before going on.")
        return (head + " no answer set: the rules so far reject every answer there. Find the constraint (run, "
                "with show) before going on.")
    if result.status != "SAT" or not result.models:
        return head + f" {result.status.lower()}: " + result.error[:300]
    atoms = result.models[0].atoms
    lines = [head]
    for sig in st["defines"]:
        name, arity = signature_of(sig)
        named = [a for a in atoms if asp.predicate(a)[0] == name]
        found = sorted(a for a in named if arity is None or asp.predicate(a)[1] == arity)
        other = sorted({asp.predicate(a)[1] for a in named} - {arity}) if not found and arity is not None else []
        if other:  # the program defines it with another arity than the plan said: shown as it is
            found = sorted(named)
        shown = " ".join(f"{a}." for a in found[:STEP_ATOMS]) + (f" ... ({len(found)} atoms)"
                                                                  if len(found) > STEP_ATOMS else "")
        said = (f"{sig} (the draft defines {', '.join(f'{name}/{k}' for k in other)}, not /{arity} as planned)"
                if other else sig)
        lines.append(f"- {said}: {shown or 'none'}")
    if fired := [a for a in atoms if a.startswith("__debug__(")]:
        lines.append("- assertions that fire: " + "; ".join(fired[:3]))
    return "\n".join(lines)


def doubts(node: Node, draft: str, st: dict, step_calls: set) -> list[tuple[str, str]]:
    """What may be wrong with step st, written in draft (which runs), before the next step: a predicate it defines
    with no atom on any example, its planned template not applied, a step with no planned template that is no
    template of the program, an assertion that fires. Each (key, text); step_calls: the templates draft applied
    when the step began."""
    doubts = []
    everywhere = set()
    for e in node.examples:
        try:
            result = partial(templates.expand(node, draft) + "\n" + e.input.read_text())
        except ValueError:
            continue
        if result.models:
            everywhere |= set(result.models[0].atoms)
    for sig in st["defines"]:
        name, arity = signature_of(sig)
        if not any(asp.predicate(a)[0] == name for a in everywhere):  # another arity than planned: defined
            doubts.append(("empty " + sig, f"{sig}, which the step defines, has no atom in the first answer set "
                           "of any example: is the rule missing, or does it never fire?"))
    if st["template"] and not context.template_doc(node, st["template"]).startswith("There is no") \
            and st["template"] not in templates.CALLED.findall(draft):
        doubts.append(("template", f"the step planned {st['template']}, and the draft does not apply it"))
    if not st["template"]:
        doubts += template_doubts(draft, st, step_calls)
    if any(a.startswith("__debug__(") for a in everywhere):
        doubts.append(("debug", "an assertion fires on an example (check shows which)"))
    return doubts


def template_doubts(draft: str, st: dict, step_calls: set) -> list[tuple[str, str]]:
    """A step with no planned template is a template of the program (or applies one it found): defined, applied,
    its outputs those the plan says it defines."""
    name = template_name(st)
    applied = set(templates.CALLED.findall(draft))
    block = re.search(r'__template__\(\s*"' + re.escape(name) + r'"\s*\)\s*\.(.*?)__end__\s*\.', draft,
                      re.DOTALL)
    if block is None:
        if applied - step_calls:  # it applies a template of its own choice: the step is that
            return []
        return [("local template", f'the step is not a template of the program: write its rules inside '
                                   f'`__template__("{name}"). ... __end__.` with its interface, and apply it')]
    doubts = []
    if name not in applied:
        doubts.append(("not applied", f'the template "{name}" is defined and never applied: add '
                                      f'`__apply_template__("{name}").`'))
    declared = {(p, int(n)) for p, n in  # the name a constant (dumbo-asp 0.16) or a string
                re.findall(r'__output__\(\s*"?(\w+)"?\s*,\s*(\d+)', block.group(1))}
    missing = [sig for sig in st["defines"]  # by name: the arity the template declares is its interface
               if not any(d[0] == signature_of(sig)[0] for d in declared)]
    if missing:
        doubts.append(("outputs", f'the template "{name}" declares no `__output__` for {", ".join(missing)}, '
                                  f"which the step defines"))
    return doubts
