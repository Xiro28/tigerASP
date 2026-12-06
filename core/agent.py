"""Agent (writer): writes the ASP code of one subtask; the checks and its tests decide whether it is accepted
(those of its library template, made in dumbo-asp, else those of the template designer).

The writer decides how to write the subtask (the decomposer never says): its answer gives how its code works in
<how> (saved in subtask.how, for debugging) and the code. Its system prompt is core/prompts/writer/system.md with its pieces
(system()):
- own: written from nothing, with plain helper names;
- templates: when the decomposer named templates of the library for the subtask (one or more), the writer applies
  them with dumbo-asp: __apply_template__("@dumbo/name", (template_predicate, new_name), ...) for each, plus adapter
  rules over helper predicates of plain names that connect in/visible and the templates to each other (the templater
  makes them local: the writer is never told about __); dumbo-asp expands them
  (Template.expand_program). Its errors are fixed in the renamings and the adapters;
- run: tools(system, text, local, history) is the writer's conversation with tools (core/conversation.py), in place
  of one call: with run_code it runs on its code what decides whether the code is accepted (the checks, the
  subtask's tests), so it fixes its code before answering; None: one call, no tools;
- mcp (--mcp): it also has the MCP solver and, applying templates, expand_template.
The answer goes through the same run once more: that decides. Code that passes the checks becomes a stateless
dumbo-asp template (core/templater.py), saved in templates/<id>.lp.
The writer works in one conversation across its attempts (history, kept by the caller for the whole run): after
each attempt it gets what the checks found (errors, or its tests) and analyzes it itself; it stops when the checks
and the tests pass. fix() continues that conversation when the composer, on the assembled program, finds problems in the
subtask, so the writer knows what it did before.
"""

import json
import re
from collections.abc import Callable
from dataclasses import replace

from core import progress
from core.asp import analyze, bullets, extract_code, names, rename, strip_think
from core.decomposer import Subtask, tag, target
from core.dumbo import SymbolicProgram, Template as DumboTemplate
from core.library import Template
from core.llm import prompt
from core.conversation import converse
from core.templater import make
from core.validate import PAIR, check_subtask, renamed_test, run_test, runnable_tests, test_text

TOO_BIG = ("grounds for more than", "the grounding takes more than", "the solving takes more than")  # in what the
# checks say (pipeline size_check on the largest instance, composer too_big and too_slow on the examples): the code of
# the subtask grounds too much, or its search is too large
LAST_SIZE = ("This was the last measurement of its size: answer now with your best code as it is, in the required "
             "format.")  # to a writer whose code was measured too big TOO_BIG_TRIES times (Subtask.stuck)
HISTORY = 120_000  # characters of a writer's conversation (answers, tool calls and results) beyond which it starts again
RUN = ("Run your code as it will be checked: the syntax and interface checks, the grounding and the test of the "
       "subtask, then the grounding on the largest instance of the problem. Returns what they found.")
EXPAND = "Expand your code (__apply_template__ calls and adapter rules) with dumbo-asp: the expanded code to add to the model, or the errors."
HOW = re.compile(r"<how>.*?</how>", re.S | re.I)  # the writer's account of its code, before the code


def solve(subtask: Subtask, templates: list[Template], ask: Callable[[str, str], str], attempts: int,
          tools: Callable | None = None, mcp: bool = False, history: list[dict] | None = None, size: Callable | None = None,
          specific: Callable | None = None) -> None:
    """Fill code, how, source, attempts and errors of the subtask: with the templates the decomposer named, else from
    nothing. size(subtask): "" when the code grounds in time on the largest instance of the problem, else why
    (checked after its test). specific(subtask, why): when its code grounds too much or solves too slowly, the message
    that makes it specific to the problem (go_specific), "" when it cannot be; None: it stays neutral."""
    subtask.source = "template" if templates else "agent"
    task = template_task(subtask, templates) if templates else message(subtask)
    write(ask, subtask, task, attempts, templates, tools, mcp, history, size, specific)


def system(templates: list[Template], tools: bool, mcp: bool) -> str:
    """The writer's system prompt: core/prompts/writer/system.md with its pieces."""
    return prompt("writer", own=not templates, templates=bool(templates), run=tools, mcp=tools and mcp)


def template_task(subtask: Subtask, templates: list[Template]) -> str:
    """The message for a writer that applies templates: the subtask, then each template."""
    return message(subtask) + "".join(template_text(t, len(templates) == 1) for t in templates)


def template_text(t: Template, tested: bool) -> str:
    """One template for its writer: name, description, predicates, code and (tested: the subtask runs them) its tests."""
    tests = "".join(f"\n- {test_text(test)}" for test in t.tests) if tested else ""
    tests = (f"\nIts tests, made with it in dumbo-asp, on its own predicates: they are run on your code with its predicates "
             f"renamed as your __apply_template__ call renames them (not a test whose predicates an adapter connects):{tests}") if tests else ""
    return (f"\n\nTemplate to apply: \"@dumbo/{t.name}\": {t.description}\n"
            f"Its predicates: reads {', '.join(t.inputs) or 'nothing'}; defines {', '.join(t.outputs) or 'nothing'}.\n"
            f"Its code (inserted for you, renamed; do not copy it; its other predicates are internal: never rename or "
            f"read them):\n{re.sub(r'(?<![\\w@])__(?=[a-z])', '', t.code.strip())}{tests}")


def message(subtask: Subtask) -> str:
    """The subtask as the writer gets it."""
    lines = [f"Subtask: {subtask.goal}", f"Description: {subtask.description}"]
    lines += [f"In: {', '.join(subtask.inputs) or 'nothing'}", f"Visible: {', '.join(subtask.outputs) or 'nothing (a constraint)'}"]
    return "\n".join(lines)


def write(ask, subtask: Subtask, task: str, attempts: int, templates: list[Template] | None = None,
          tools: Callable | None = None, mcp: bool = False, history: list[dict] | None = None, size: Callable | None = None,
          specific: Callable | None = None) -> None:
    """The writer: one conversation across the attempts (history), with what the checks found after each one; it
    stops when the checks and the test pass. At the last attempt, code that passed the checks is kept even if its
    test fails. With templates the writer only renames and adapts, and dumbo-asp expands its code.
    history: the conversation so far (kept by the caller), continued.
    When its code grounds too much (TOO_BIG) and specific is given, the subtask stops being neutral: its template is
    set aside and it is written again, from a new conversation, for this problem only (go_specific), with attempts
    of its own. Once its code was measured too big TOO_BIG_TRIES times (Subtask.stuck) the writer stops: its code is
    kept, and the decomposer rethinks the subtask when the program fails."""
    history, templates = [] if history is None else history, templates or []
    text, measure = task, measured(subtask, size)
    for attempt in range(1, attempts + 1):
        progress.step("attempt", f"{subtask.id}: attempt {attempt} of {attempts}", node=subtask.id, attempt=attempt)
        write_once(ask, subtask, text, attempt, templates, tools, history, mcp, measure)
        found = checks(subtask, measure)
        progress.step("result", f"{subtask.id}, checks of attempt {attempt}: {found}", node=subtask.id,
                      ok=not subtask.errors and subtask.test_result in ("passed", "no test"))
        if not subtask.errors and subtask.test_result in ("passed", "no test"):
            return
        if not subtask.errors and grounds_too_much(subtask.test_result) and subtask.stuck:
            progress.step("activity", f"{subtask.id}: its code was measured too big {subtask.too_big} times: kept as it is, "
                          "for the decomposer to rethink", node=subtask.id)
            return
        if specific and not subtask.errors and grounds_too_much(subtask.test_result) and (again := go_specific(subtask, found, specific)):
            history.clear()  # a new conversation: the names and the aim changed
            return write(ask, subtask, again, attempts, [], tools, mcp, history, size)
        if not subtask.errors:  # the test failed: say so in the record of this attempt (it said "validate: ok")
            subtask.exchanges[-1]["result"] = [f"test: {subtask.test_result}"]
        if not subtask.errors and attempt == attempts:
            return
        subtask.errors = subtask.errors or [f"test: {subtask.test_result}"]
        text = (f"What the checks found on your code:\n{found}\n\nAnalyze what is wrong in your code (the constraints, "
                "the test, what it gives on the example) and write the corrected code.")


def measured(subtask: Subtask, size: Callable | None) -> Callable | None:
    """size for the writer of the subtask: the same code is measured once (the run_code of its writer, then the
    checks of its answer); every code measured too big counts on the subtask (subtask.too_big, Subtask.stuck)."""
    if size is None:
        return None
    seen: dict[str, str] = {}

    def measure(trial: Subtask) -> str:
        if trial.code not in seen:
            seen[trial.code] = size(trial)
            subtask.too_big += bool(seen[trial.code])
        return seen[trial.code]
    return measure


def checks(subtask: Subtask, size: Callable | None = None) -> str:
    """What the checks found on the code of a subtask, or, when they passed, its test; when the test passed too, its
    grounding on the largest instance (size: a failure is kept as the test's, so the code is kept at the last attempt)."""
    if subtask.errors:
        return "The checks failed (syntax, interface or clingo):\n" + bullets(subtask.errors)
    text = f"The code passed the syntax and interface checks.\n{tested(subtask)}"
    if size and subtask.test_result in ("passed", "no test") and (big := size(subtask)):
        subtask.test_result = big
        return f"{text}\nBut {big}"
    return text


def tested(subtask: Subtask) -> str:
    """Run the subtask's tests on its code (subtask.test_result) and say how it went."""
    tests, notes = runnable_tests(subtask)
    skipped = "".join(f"\n{n[0].upper()}{n[1:]}." for n in notes)
    if not tests:
        subtask.test_result = "no test"
        return "The subtask has no test to run." + skipped
    subtask.test_result = run_test(subtask) or "passed"
    cases = "\n".join(f"Test {k}: {test_text(t)}." for k, t in enumerate(tests, 1))
    outcome = "The tests passed." if subtask.test_result == "passed" else f"{subtask.test_result[0].upper()}{subtask.test_result[1:]}."
    return f"{cases}\n{outcome}{skipped}"


KEPT = ("applied", "code", "how", "made", "errors", "test_result", "inputs", "outputs", "rename", "tests",
        "source", "templates", "specific")  # what a fix that fails the checks gives back


def fix(subtask: Subtask, problems: list[str], ask, attempts: int, templates: list[Template], tools: Callable | None,
        mcp: bool, history: list[dict], size: Callable | None = None, specific: Callable | None = None) -> str:
    """The writer fixes its subtask for the problems the composer found in the assembled program, continuing its
    conversation (history); its code goes through the checks and the test again. When the new code fails the checks,
    the subtask keeps its code. When a problem is that its code grounds too much or solves too slowly on an example (TOO_BIG) and specific
    is given, it is written again for this problem only (go_specific). What happened."""
    saved, attempts_before = {k: getattr(subtask, k) for k in KEPT}, subtask.attempts
    if specific and not subtask.specific and any(grounds_too_much(p) for p in problems) and (again := go_specific(subtask, bullets(problems), specific)):
        write(ask, subtask, again, attempts, [], tools, mcp, history.clear() or history, size)
        return kept(subtask, saved, attempts_before, "written again for this problem only (its code grounded too much or solved too slowly)")
    text = ("The program assembled from all the subtasks was run on the instances of the problem, and the validator of "
            f"the whole program found these problems in your subtask:\n{bullets(problems)}\n\nYour current code:\n"
            f"{(subtask.applied or subtask.code).strip()}\n\nFix your code for each of these problems, one by one, as it says "
            "(change the method when it tells you to): your test passing is not enough, it does not cover these cases. "
            "Keep your In and Visible.")
    write(ask, subtask, text, attempts, templates, tools, mcp, history, size, specific)
    return kept(subtask, saved, attempts_before, "fixed by its writer")


def kept(subtask: Subtask, saved: dict, attempts_before: int, done: str) -> str:
    """After a fix: the subtask as before when the new code fails the checks; what happened."""
    subtask.attempts += attempts_before
    if subtask.errors:
        errors = subtask.errors
        for name, value in saved.items():
            setattr(subtask, name, value)
        return f"{subtask.id}: its writer's fix failed the checks, the code is kept as before: {'; '.join(errors)}"
    return f"{subtask.id}: {done} (its test: {subtask.test_result or '-'})"


def grounds_too_much(said: str) -> bool:
    """What the checks said means that the code grounds too much or its search is too large (TOO_BIG)."""
    return any(marker in (said or "") for marker in TOO_BIG)


def go_specific(subtask: Subtask, why: str, specific: Callable) -> str:
    """Make the subtask specific to the problem (specific(subtask, why): the message for its writer, "" when it
    cannot be); the message, "" when it stays neutral."""
    if subtask.specific:
        return ""
    again = specific(subtask, why)
    if again:
        progress.step("activity", f"{subtask.id}: its code grounds too much or solves too slowly: template set aside, written again for this problem only",
                      node=subtask.id)
    return again


def specialize(subtask: Subtask) -> dict[str, str]:
    """The subtask on the problem's own predicates: its in, out and tests renamed by its renaming, which is then
    empty (its template is applied as it is); the renaming (neutral name -> the problem's). The tests of a library
    template are first renamed as its writer applied the template (those an adapter connects are dropped)."""
    mapping = {n: subtask.rename[n] for n in names(subtask.inputs + subtask.outputs) if subtask.rename.get(n, n) != n}
    tests = runnable_tests(subtask)[0]
    subtask.inputs, subtask.outputs = [target(subtask, i) for i in subtask.inputs], [target(subtask, o) for o in subtask.outputs]
    subtask.tests, subtask.rename = [renamed_test(t, mapping) for t in tests], {}
    return mapping


def specific_task(subtask: Subtask, problem: str, mapping: dict[str, str]) -> str:
    """The message of a writer that writes a subtask for this problem only: core/prompts/writer/specific.md
    with the problem text, the subtask, and the names its goal and description use for the problem's predicates."""
    used = "".join(f"\n- {neutral} is {name}" for neutral, name in mapping.items())
    used = f"\nIn the goal and the description, written for a reusable piece:{used}" if used else ""
    return prompt("writer", "specific", problem=problem.strip()).rstrip() + "\n\nYour subtask:\n" + message(subtask) + used


def made_specific(subtask: Subtask, problem: str, why: str) -> str:
    """Make the subtask specific to the problem: its template set aside (source "specific"), its in, out and test on
    the problem's predicates; the message for its writer: the problem, the subtask, its code so far (renamed) and why."""
    code = subtask.code if subtask.source == "template" else (subtask.applied or subtask.code)
    mapping = specialize(subtask)
    code = rename(code, mapping) if mapping and code.strip() else code
    subtask.source, subtask.templates, subtask.specific = "specific", [], " ".join(why.split())[:500]
    return (f"{specific_task(subtask, problem, mapping)}\n\nThe code written so far, general, on the problem's predicates:\n"
            f"{code.strip() or '(none)'}\n\nWhy it must change: {why}\nWrite it again for this problem only, so that it "
            "grounds far fewer rules and clingo solves it fast on the instances of this problem (use what the problem text says "
            "about them).")


def write_once(ask, subtask: Subtask, text: str, attempt: int, templates: list[Template],
               tools: Callable | None, history: list[dict], mcp: bool = False, size: Callable | None = None) -> None:
    """One attempt of the writer: its how, its code (expanded, with templates) and the errors of the checks. Code that
    passes the checks becomes a template (subtask.made), and the writer's code its expansion. With tools the writer
    runs its code (run_code, and the MCP solver with mcp) before answering. history: the conversation so far,
    continued by this attempt and updated with it; over HISTORY characters it starts again (shortened)."""
    subtask.attempts = attempt
    text = shortened(subtask, history, text)
    prompt_ = system(templates, tools is not None, mcp)
    local = runner(subtask, templates, size) | (expander(templates) if templates and mcp else {})
    if tools:
        answer, exchange = tools(prompt_, text, local, history)
    else:  # no LLM with tools (the fake LLMs of the tests): the same turn, the earlier ones written in the message
        answer, exchange = converse(ask, None, prompt_, history, text)
    subtask.how = tag(strip_think(answer), "how") or subtask.how
    take(subtask, extract_code(HOW.sub("", answer)), templates)
    subtask.exchanges.append(exchange | {"result": subtask.errors or ["validate: ok"]})


def shortened(subtask: Subtask, history: list[dict], text: str) -> str:
    """When the writer's conversation is over HISTORY characters, it starts again: the history is emptied and the
    message gets the first one of the conversation (the task), the code so far and text."""
    if sum(len(str(m.get("content") or "")) + len(json.dumps(m.get("tool_calls") or [])) for m in history) <= HISTORY:
        return text
    first = next((m["content"] for m in history if m.get("role") == "user"), "")
    history.clear()
    progress.step("activity", f"{subtask.id}: conversation over {HISTORY} characters: started again with the task and the code", node=subtask.id)
    return (f"{first}\n\nYour earlier conversation on this subtask was long and was dropped. Your code so far:\n"
            f"{(subtask.applied or subtask.code).strip() or '(none)'}\n\n{text}")


def take(subtask: Subtask, written: str, templates: list[Template]) -> None:
    """The code the writer wrote into the subtask (expanded, with templates), the errors of the checks, and the
    template made of it when they pass (subtask.made)."""
    subtask.applied = written
    subtask.code, subtask.errors = apply_template(written, templates) if templates else (written, [])
    subtask.errors = subtask.errors or check_subtask(subtask) or make(subtask)


def runner(subtask: Subtask, templates: list[Template], size: Callable | None = None) -> dict:
    """The local tool run_code of every writer: on a copy of the subtask, what decides whether its code is accepted."""
    def run_code(code: str) -> str:
        trial = replace(subtask, exchanges=[])
        take(trial, code, templates)
        said = checks(trial, size)
        return f"{said}\n{LAST_SIZE}" if subtask.stuck and grounds_too_much(trial.test_result) else said
    return {"run_code": (RUN, run_code)}


def expander(templates: list[Template]) -> dict:
    """The local tool of a writer that applies templates: {name: (description, function of the code)}."""
    def expand_template(code: str) -> str:
        expanded, errors = apply_template(code, templates)
        return f"errors:\n{bullets(errors)}" if errors else f"expanded code:\n{expanded}"
    return {"expand_template": (EXPAND, expand_template)}


def apply_template(written: str, templates: list[Template]) -> tuple[str, list[str]]:
    """The writer's code expanded by dumbo-asp (Template.expand_program), and the errors.

    The writer applies each template with __apply_template__("@dumbo/<name>", (old, new), ...) and may add adapter
    rules, with helper predicates of plain names, to connect the subtask's in/visible to the templates' arguments and
    the templates to each other (they may not define an in: core/validate.py interface_errors). dumbo-asp renames the
    templates' predicates and gives their local predicates a UUID; the __debug__ rules it adds are dropped. The
    templater then makes the helpers local and expands the subtask again, inside its own template (core/templater.py).
    """
    written = full_names(written, [t.name for t in templates])
    program, error = parse_program(written)
    if error:
        return written, [error]
    if errors := call_errors(program, [f"@dumbo/{t.name}" for t in templates]):
        return written, errors
    return expand(program, written)


def full_names(code: str, names_: list[str]) -> str:
    """The code with each template named by its full name (@dumbo/<name>), as dumbo-asp knows it."""
    for name in names_:
        code = code.replace(f'"{name}"', f'"@dumbo/{name}"')
    return code


def parse_program(written: str) -> tuple[SymbolicProgram | None, str]:
    """The writer's code as a dumbo-asp program, and why it does not parse ("" when it does)."""
    try:
        return SymbolicProgram.parse(written), ""
    except Exception as e:  # dumbo-asp reports a single syntax error well, several badly: clingo lists them
        return None, f"the code does not parse: {analyze(written).error or e}"


def call_errors(program: SymbolicProgram, given: list[str]) -> list[str]:
    """Errors of the __apply_template__ calls: none, a template not given, or renaming predicates the template lacks."""
    calls = template_calls(program)
    if not calls:
        return [f'no __apply_template__("{given[0]}", (old, new), ...) found']
    public = {name: {p.name for p in DumboTemplate.core_template(name).predicates()} for name in given}
    return next((errors for c in calls if (errors := call_error(c, public))), [])


def template_calls(program: SymbolicProgram) -> list[str]:
    """The __apply_template__ rules of a program."""
    return [str(r) for r in program if r.is_normal_rule and r.head_atom.predicate_name == "__apply_template__"]


def call_error(call: str, public: dict[str, set[str]]) -> list[str]:
    """Errors of one __apply_template__ call (public: the predicates of each template given)."""
    if (used := call.split('"')[1]) not in public:
        return [f'unknown template "{used}": apply {" or ".join(f"{chr(34)}{n}{chr(34)}" for n in public)}']
    unknown = sorted({old for old, _ in PAIR.findall(call)} - public[used])
    return [f"{', '.join(unknown)}: not predicates of the template {used} (it has {', '.join(sorted(public[used]))})"] if unknown else []


def expand(program: SymbolicProgram, written: str) -> tuple[str, list[str]]:
    """The program expanded by dumbo-asp without its __debug__ rules, and the errors."""
    try:
        expanded = DumboTemplate.expand_program(program)
    except Exception as e:
        return written, [f"dumbo-asp could not expand the template: {e}"]
    return "\n".join(str(r) for r in expanded if not str(r).startswith("__debug__(")), []
