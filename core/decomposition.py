"""The decomposition of tigerASP v4 (the step DECOMPOSE of agent.py): the problem split into subtasks by the decomposer
of tigerASP v1 with its checker (core/decomposer.py); the agent chooses the subtasks worth a template; each one gets
its tests (those of its library template, else the template test generator) and is implemented in the steps of
agent.py on its tests: its check and the tests correct the step the model proposed (an error that keeps it from being
used: FIX; failing tests: an attempt, DEBUG or GROUND; passing: DONE). Then the final encoding: it starts with the
wiring the decomposer wrote and the code checked (each subtask's adapters and the call of its template, renamed onto
the problem's predicates; wiring), put there by the framework, and the model writes the rest;
when it runs with wrong results the failure is put on a subtask (the one that makes most of the ground rules of a run
too large or too slow, else the one the agent names), which is implemented again from its last code with that run and
a test of its own for the case its tests miss, and the final encoding is written again: MAX_ATTEMPTS attempts, then
the best encoding is kept. A subtask and the final encoding move between their steps on the state machine of agent.py
(core/fsm.py). The functions take the agent (agent.py), whose loop runs every conversation."""

import re
from functools import partial

from pydantic import Field, create_model

from support import runner
from core.asp import analyze, run_limited
from core.decomposer import Decomposition, Subtask, decompose as split, target
from core.fsm import FSM, State
from core.llm import env, prompt
from core.template_test_generator import generate, read_answer, recheck as checked_again
from core.templater import CALL, applied_templates, expand, template_text, unwrapped
from core.validate import check_subtask, declared, run_test, runnable_tests, test_text

CODE = {"it": "your code", "whole": "the code"}  # the answer of a step that implements a subtask
WIRING = "% the wiring of the decomposition (the framework writes it)"
END_WIRING = "% end of the wiring"


def decompose(agent) -> Decomposition:
    """The decomposition of problem.md (decomposer and checker), saved in subtasks/."""
    agent.folder.event("step", "decompose: the problem split into subtasks (decomposer and its checker)")
    retries = int(env("DECOMPOSER_RETRIES", "3"))  # new decompositions when one cannot be read or its wiring has issues
    reviews = int(env("DECOMPOSER_REVIEWS", "3"))  # review rounds of the checker on a decomposition (0: none)
    with agent.llm.tagged(where="decompose", state="DECOMPOSE"):
        found = split(agent.llm.ask, agent.folder.problem() + earlier_plan(agent), retries, reviews, tools=agent.llm,
                      templates=agent.library, instance=instance_predicates(agent))
    agent.folder.save_decomposition(found)
    agent.folder.save_conversation("decompose", found.exchanges)
    agent.folder.event("decomposition", f"{len(found.subtasks)} subtasks: " + "; ".join(f"{s.id} {s.goal}" for s in found.subtasks),
                       reviews=found.reviews, issues=found.issues or None)
    if found.issues:
        agent.folder.event("error", f"the wiring still has issues after {retries} retries; the wiring of {', '.join(broken(found)) or 'no subtask'} "
                           "is left to the final encoding: " + "; ".join(found.issues)[:600])
    return found


def broken(found: Decomposition) -> list[str]:
    """The subtasks named by the issues of the wiring left after the decomposer's retries: their wiring is not put at
    the head of the final encoding, which applies them itself (on 2026-12-10, v3o, hashi kept adapters with unsafe
    variables after its one retry, and every final encoding had them)."""
    named = {m for issue in found.issues for m in re.findall(r"\bS\d+\b", issue)}
    return [s.id for s in found.subtasks if s.id in named or s.reuse in named]


def instance_predicates(agent) -> list[str]:
    """The predicates the instances of the folder give (name/arity): what the wiring of the decomposition starts from."""
    return sorted(set().union(*(analyze(facts).heads for facts in agent.folder.instances().values())))


def earlier_plan(agent) -> str:
    """What the decomposition starts from: the plan of the direct encoding and its failures since that plan ("" when
    there are neither)."""
    plan, failures = agent.plan("direct"), agent.failures_of("direct")
    if not plan and not failures:
        return ""
    return prompt("agent", "earlier_plan", notes="notes/direct.md", written_plan=plan or "(none)", attempts=agent.attempts("direct"))


def decomposition_text(found: Decomposition) -> str:
    """The decomposition as a plan: after it, it takes the place of the plan of the direct encoding (the choice of the
    subtasks, the final encoding)."""
    lines = [f"The decomposition (subtasks/), output {', '.join(found.output) or '-'}:"]
    for s in found.subtasks:
        applied = ", ".join(f"{sig} -> {target(s, sig)}" for sig in s.inputs + s.outputs) or "none"
        head = f"- {s.id}: applies the template of {s.reuse} again." if s.reuse else \
            f"- {s.id}: {s.goal}. {s.description} In: {', '.join(s.inputs) or 'none'}. Visible: {', '.join(s.outputs) or 'none'}."
        lines.append(head + f" Applied on: {applied}." + (f" Adapters: {' '.join(s.adapters.split())}" if s.adapters else "") +
                     (f" Library templates: {', '.join(s.templates)}." if s.templates and not s.reuse else ""))
    return "\n".join(lines)


def decomposed(agent) -> int | None:
    """DECOMPOSE: the decomposition (made if not yet), the subtasks chosen and implemented, the final encoding."""
    found = agent.folder.decomposition() or decompose(agent)
    if not found.subtasks:
        agent.folder.event("error", "the decomposition has no subtask: no final encoding")
        return None
    implement_chosen(agent, found)
    return final(agent, found)


# ---------------------------------------------------------------- the subtasks


def implement_chosen(agent, found: Decomposition, only_missing: bool = False) -> None:
    """The subtasks the agent chooses (subtasks/chosen.json; with only_missing, the saved choice and only those
    without a template), implemented: on all the workers at once with their strategy subtasks."""
    chosen = agent.folder.read("subtasks/chosen.json") if only_missing else None
    chosen = chosen if chosen is not None else choose(agent, found)
    todo = [s for s in found.subtasks if s.id in chosen and not s.reuse and not (only_missing and f"tiger/{s.id}" in agent.folder.templates())]
    if agent.workers.strategy == "subtasks" and len(agent.workers.llms) > 1 and len(todo) > 1:
        agent.folder.event("step", f"implementing {', '.join(s.id for s in todo)} on {len(agent.workers.llms)} workers")
        agent.workers.map(todo, lambda s, llm: implement(agent, s, llm))
    else:
        for s in todo:
            implement(agent, s, agent.llm)


def choose(agent, found: Decomposition) -> list[str]:
    """The subtasks the agent chooses to implement as templates (its answer: "implement", their ids); a subtask that
    reuses another one is never implemented (its template is the other's)."""
    ids = [s.id for s in found.subtasks if not s.reuse]
    Chosen = create_model("Chosen", __base__=agent_module().Answer, __doc__="Your answer, which ends the step.",
                          implement=(list[str], Field(description="the ids of the subtasks to implement as templates")))
    answer, _, _ = agent.step("choose", None, prompt("agent", "choose", **direct_fields(agent)) + "\n" + decomposition_text(found), Chosen)
    chosen = [i for i in answer.implement if i in ids] if answer else ids
    agent.folder.write_json("subtasks/chosen.json", chosen)
    agent.folder.event("decision", f"subtasks to implement: {', '.join(chosen) or 'none'}")
    return chosen


def implement(agent, subtask: Subtask, llm, blamed: dict | None = None, procedures: list[str] = ()) -> bool:
    """A subtask implemented as a template on its tests, on the state machine: True when they pass (DONE). It starts in
    ANALYZE and PLAN (planned; WRITE when its plan exists); blamed (blamed_fields): the final encoding whose failure was
    put on it, and it starts in DEBUG or GROUND (procedures: those of that run) from its last code, adding a test of its
    own for the case its tests miss. Each conversation has the seed + its number (0, 1, ...): every fix is sampled anew.
    After each answer: FIX when the code cannot be used (WRITE when it has none; after ERROR_FIXES in a row, STOP),
    DEBUG or GROUND when its tests fail (an attempt; after MAX_ATTEMPTS, STOP), DONE when they pass. A test it says is
    wrong ("wrong_test") is checked again by the template test generator."""
    a = agent_module()
    subtask.tests = tests_of(agent, subtask, llm)
    agent.folder.event("subtask", f"{subtask.id}: implementing ({subtask.goal})", subtask=subtask.id, status="running")
    last = (subtask.applied or unwrapped(agent.folder.templates().get(f"tiger/{subtask.id}", ""))).strip() if blamed else ""
    fields = CODE | {"answer_wrong_test": not library_tests(agent, subtask), "answer_tests": bool(blamed)}
    answer_class = code_answer(fields)
    problems, errors, attempts, n = "", 0, 0, 0
    reading = list(procedures or ["debug"]) if blamed else None
    if not blamed and not (agent.folder.path / a.notes_of(subtask.id)).exists():  # first its plan (ANALYZE, PLAN)
        agent.planned(subtask.id, implement_text(agent, subtask, last, problems, blamed), llm)

    def step(state: str) -> str:
        """One step on the code of the subtask: the conversation, the check of the code, its tests; the next step."""
        nonlocal problems, errors, attempts, n, reading, last
        with a.seeded(llm, n):
            answer, _, _ = agent.step(subtask.id, state, implement_text(agent, subtask, last, problems, blamed), answer_class, llm, reading, fields)
        n += 1
        strategy = (answer.strategy if answer else "") or "-"
        if blamed and answer and answer.tests:
            added_tests(agent, subtask, answer.tests)
        found = checked(subtask, answer.code.strip() if answer else "")
        last = subtask.applied
        if found:  # it does not run or breaks its interface: FIX, not an attempt; no code: WRITE again
            errors += 1
            problems = "It cannot be used:\n" + "\n".join(f"- {e}" for e in found)
            reading = None if found == [a.NO_CODE] else subtask_error_procedures(found)
            if errors > a.ERROR_FIXES:
                agent.folder.add_failure(f"{strategy} -> it cannot be used: {found[0][:300]}", "subtask", None, subtask.id)
                return "STOP"
            return "WRITE" if found == [a.NO_CODE] else "FIX"
        with llm.tagged(where=subtask.id, state=state), llm.timed("run"):
            errors, failure, said = 0, run_test(subtask), ""
        if failure and not library_tests(agent, subtask) and (objection := getattr(answer, "wrong_test", "").strip()):
            said = recheck(agent, subtask, objection, llm)
            with llm.tagged(where=subtask.id, state=state), llm.timed("run"):
                failure = run_test(subtask)  # on the tests as they are now
        with llm.tagged(where=subtask.id, state=state), llm.timed("run"):
            measured = report(subtask, strategy, failure)
        agent.folder.save_template(subtask, template_text(subtask), measured)
        if not failure:
            return "DONE"
        attempts += 1
        agent.folder.add_failure(f"{strategy} -> its tests fail: {failure[:600]}", "subtask", None, subtask.id)
        if attempts >= a.MAX_ATTEMPTS:
            return "STOP"
        problems = f"Its tests fail: {failure}" + (f"\nYou said a test is wrong; {said}" if said else "")
        reading = (["ground"] if "takes more than" in failure else []) + \
                  (["debug"] if re.search(r"the test fails|clingo error", failure) else [])
        return a.state_of(reading, "DEBUG")

    fsm = FSM().add_states([State(s, partial(step, s), a.CODE + ("DONE", "STOP")) for s in a.CODE] + [State("DONE"), State("STOP")])
    end = fsm.run(a.state_of(reading, "DEBUG") if blamed else "WRITE")
    return done(agent, subtask, end == "DONE")


def code_answer(fields: dict):
    """The answer of a subtask: the code, with "wrong_test" (unless its tests come from the library) and "tests"
    (when it is blamed)."""
    a = agent_module()
    extra = {"wrong_test": (str, Field(description='"" when every test is right; else the wrong test and why'))} if fields["answer_wrong_test"] else {}
    extra |= {"tests": (list[a.Test], Field(description="the tests of the case your tests miss"))} if fields["answer_tests"] else {}
    return create_model("SubtaskCode", __base__=a.Code, __doc__=a.Code.__doc__, **extra)


def implement_text(agent, subtask: Subtask, last: str, problems: str, blamed: dict | None = None) -> str:
    """What a step on a subtask is about: its interface, library templates, tests, attempts and last code; the final
    encoding whose failure was put on it (blamed); how to say a test is wrong (not for library tests)."""
    library = {"library": bool(subtask.templates), "names": ", ".join(subtask.templates)}
    tests = "\n".join(f"- {test_text(t)}" for t in runnable_tests(subtask)[0] or subtask.tests) or "(none)"
    return prompt("agent", "implement", id=subtask.id, goal=subtask.goal, description=subtask.description,
                  inputs=", ".join(subtask.inputs) or "none", outputs=", ".join(subtask.outputs) or "none (a constraint)",
                  tests=tests, attempts=agent.attempts(subtask.id),
                  implement_last=bool(last or problems), source=last or "(no code)", problems=problems,
                  wrong_test=not library_tests(agent, subtask), blamed=bool(blamed), **(blamed or {}), **library)


def checked(subtask: Subtask, written: str) -> list[str]:
    """The code of a subtask set (applied: as written, code: its library templates expanded) and why it cannot be
    used: no code, dumbo-asp or clingo errors, its interface broken (core/validate.py check_subtask)."""
    subtask.applied = written
    if not written:
        return [agent_module().NO_CODE]
    subtask.code, error, _ = expand(written, {})
    return [error] if error else check_subtask(subtask)


def tests_of(agent, subtask: Subtask, llm) -> list[dict]:
    """The tests of a subtask: those saved, else those of its library template (when it applies exactly one that has
    tests), else written by the template test generator; saved in templates/S1.tests.yaml."""
    saved = agent.folder.tests(subtask.id)
    if saved is not None:
        return saved
    if library_tests(agent, subtask):
        subtask.tests = next(t for t in agent.library if t.name in subtask.templates).tests
    else:
        agent.folder.event("step", f"{subtask.id}: the template test generator writes its tests", subtask=subtask.id)
        with llm.tagged(where=subtask.id, state="TESTS"):
            subtask.tests, conversation = generate(llm.ask, subtask, llm)
        agent.folder.save_conversation(f"tests_{subtask.id}", conversation)
    agent.folder.save_tests(subtask)
    return subtask.tests


def library_tests(agent, subtask: Subtask) -> bool:
    """Whether the tests of a subtask are those of its library template (it applies exactly one that has tests)."""
    library = [t for t in agent.library if t.name in subtask.templates]
    return len(subtask.templates) == 1 and bool(library) and bool(library[0].tests)


def recheck(agent, subtask: Subtask, objection: str, llm) -> str:
    """A test the implementer says is wrong, checked again by the template test generator, which corrects the tests or
    keeps them; what it said, as the implementer reads it."""
    agent.folder.event("step", f"{subtask.id}: a test is said to be wrong, the template test generator checks it", subtask=subtask.id)
    with llm.tagged(where=subtask.id, state="TESTS"):
        tests, conversation, said = checked_again(llm.ask, subtask, objection, llm)
    agent.folder.save_conversation(f"tests_{subtask.id}_check", conversation)
    if tests is not subtask.tests:
        subtask.tests = tests
        agent.folder.save_tests(subtask)
    agent.folder.event("decision", f"{subtask.id}: {said}", subtask=subtask.id)
    return said


def added_tests(agent, subtask: Subtask, tests: list) -> None:
    """The tests a blamed subtask writes for the case its tests miss, added to its tests when usable."""
    import json
    found, issues = read_answer(f"<tests>{json.dumps([t.model_dump() for t in tests])}</tests>", subtask)
    new = [t for t in found if t not in subtask.tests]
    if new:
        subtask.tests = subtask.tests + new
        agent.folder.save_tests(subtask)
    agent.folder.event("subtask", f"{subtask.id}: {len(new)} tests of its own added" + (f" ({'; '.join(issues)[:300]})" if issues else ""), subtask=subtask.id)


def report(subtask: Subtask, strategy: str, failure: str) -> dict:
    """The results of the tests of a subtask's template and its measurements on each test (seconds, ground rules)."""
    measured = []
    for test in runnable_tests(subtask)[0]:
        result = run_limited(f"{declared(subtask.inputs)}\n{subtask.code}\n{test['facts']}", models=1, timeout=10)
        measured.append({"case": test.get("case", ""), "ground_s": result.get("times", {}).get("ground"),
                         "solve_s": result.get("times", {}).get("solve"), "rules": result.get("rules", 0)})
    return {"subtask": subtask.id, "strategy": strategy, "passed": not failure, "failure": failure, "tests": len(subtask.tests),
            "measured": measured, "inputs": subtask.inputs, "outputs": subtask.outputs}


def done(agent, subtask: Subtask, passed: bool) -> bool:
    """The end of a subtask. One that ends without a template leaves the templates to use (subtasks/chosen.json)."""
    agent.folder.event("subtask", f"{subtask.id}: {'tests pass' if passed else 'stopped, its tests do not pass'}",
                       subtask=subtask.id, status="passed" if passed else "failed")
    if passed:
        agent.state(subtask.id, "DONE")
    if not passed and f"tiger/{subtask.id}" not in agent.folder.templates():
        chosen = agent.folder.read("subtasks/chosen.json") or []
        agent.folder.write_json("subtasks/chosen.json", [i for i in chosen if i != subtask.id])
        agent.folder.event("decision", f"{subtask.id}: no template could be written, it leaves the templates to use", subtask=subtask.id)
    return passed


def subtask_error_procedures(found: list[str]) -> list[str]:
    """The procedures for the code of a subtask that cannot be used: fix for a clingo error, templates
    for an error of a template call; none for a broken interface."""
    text = " ".join(found)
    return ((["fix"] if re.search(r"clingo|parse|unsafe|syntax", text) else []) +
            (["templates"] if re.search(r"dumbo-asp|__apply_template__|there is no template", text) else []))


# ---------------------------------------------------------------- the final encoding


def final(agent, found: Decomposition) -> int:
    """The final encoding from the templates, in the steps of agent.py (coding); a wrong one is put on a subtask, which
    is implemented again, up to MAX_ATTEMPTS attempts (STOP: the best encoding is kept)."""
    a = agent_module()

    def attempted(k: int, result: dict) -> str | None:
        if result["status"] == "error":  # clingo errors left: the encoding is at fault, it is written again
            agent.folder.event("decision", f"encoding {k} does not run: no subtask is blamed, the final encoding is written again")
            blamed, why = None, ""
        else:
            blamed, why = blame(agent, k, result)
        agent.failed(k, result, "final", blamed)
        if len(agent.folder.failures("final")) >= a.MAX_ATTEMPTS:
            return "STOP"
        subtask = next((s for s in found.subtasks if s.id == blamed), None)
        if subtask:
            implement(agent, subtask, agent.llm, blamed_fields(agent, k, result, subtask, why), a.run_procedures(result))
        return None

    end, k = agent.coding("final", attempted)
    return k if end == "DONE" else kept(agent)


def final_text(agent) -> str:
    """The task of the final encoding: the wiring the framework puts at its head, the subtasks it must write itself
    (without a template whose tests pass), those it wires itself (their wiring has issues), the direct encoding that
    failed, the attempts, the last final encoding."""
    return prompt("agent", "final", wiring=wiring(agent) or "(none)", missing=missing(agent) or "none",
                  unwired=unwired(agent), attempts=agent.attempts("final"), **direct_fields(agent), **agent.last_fields("final"))


def wired_template(agent, s: Subtask) -> str | None:
    """The template a subtask's wiring applies (its own, or that of the subtask it reuses), when its tests pass."""
    sid = s.reuse or s.id
    report = agent.folder.read(f"templates/{sid}.json") or {}
    return f"tiger/{sid}" if f"tiger/{sid}" in agent.folder.templates() and report.get("passed") else None


def wiring(agent) -> str:
    """The wiring of the decomposition, as it heads every final encoding: for each subtask its adapters, then the call of
    its template with every in and visible renamed as the decomposer wrote (only for a template whose tests pass; the
    adapters of the others are kept: the encoding writes their rules on the same predicates). A subtask whose wiring
    still has issues (broken) is left out: the encoding wires it. "" without a decomposition."""
    found = agent.folder.decomposition()
    if not found:
        return ""
    lines, left = [WIRING], set(broken(found))
    for s in found.subtasks:
        if s.id in left:
            continue
        template = wired_template(agent, s)
        lines.append(f"% {s.id}: {' '.join(s.goal.split())}" + ("" if template else " (no template: the encoding writes its rules)"))
        lines += [s.adapters.strip()] if s.adapters.strip() else []
        if template:
            pairs = ", ".join(f"({name}, {s.rename.get(name, name)})" for name in dict.fromkeys(sig.rsplit("/", 1)[0] for sig in s.inputs + s.outputs))
            lines.append(f'__apply_template__("{template}"{", " + pairs if pairs else ""}).')
    return "\n".join(lines + [END_WIRING])


def missing(agent) -> str:
    """The subtasks the final encoding writes itself (no template whose tests pass), on the predicates of the wiring."""
    found = agent.folder.decomposition()
    lines, left = [], set(broken(found)) if found else set()
    for s in (found.subtasks if found else []):
        if not wired_template(agent, s) and s.id not in left:
            reads = ", ".join(target(s, i) for i in s.inputs) or "nothing"
            defines = ", ".join(target(s, o) for o in s.outputs) or "nothing (a constraint)"
            lines.append(f"- {s.id}: {' '.join(s.goal.split())} It reads {reads}; it defines {defines}.")
    return "\n".join(lines)


def unwired(agent) -> str:
    """The subtasks whose wiring still has issues, which the final encoding wires itself: the issues, and for each one
    its template (when its tests pass) and the renaming and adapters the decomposer meant ("" when there are none)."""
    found = agent.folder.decomposition()
    left = broken(found) if found else []
    if not left:
        return ""
    lines = ["The wiring of these subtasks has issues the decomposer did not fix, so it is not in the wiring above: you "
             "apply them yourself, with __apply_template__ and the rules that adapt your predicates to their in and visible:"]
    for s in (x for x in found.subtasks if x.id in left):
        template = wired_template(agent, s)
        meant = ", ".join(f"{sig} -> {target(s, sig)}" for sig in s.inputs + s.outputs) or "none"
        lines.append(f"- {s.id}: {' '.join(s.goal.split())} " + (f"Template {template}." if template else "No template whose tests pass: write its rules.") +
                     f" Meant: {meant}." + (f" Adapters meant: {' '.join(s.adapters.split())}" if s.adapters else ""))
    return "\n".join(lines + ["The issues:"] + [f"- {i}" for i in found.issues])


def defined_by_wiring(agent) -> dict[str, str]:
    """The predicates the wiring defines (name/arity -> what defines it): the renamed visible of each template it applies
    and the heads of its adapters."""
    found = agent.folder.decomposition()
    if not found:
        return {}
    defined, left = {}, set(broken(found))
    for s in (x for x in found.subtasks if x.id not in left):
        if s.adapters.strip():
            defined |= {h: f"the adapters of {s.id}" for h in analyze(s.adapters).heads}
        if wired_template(agent, s):
            defined |= {target(s, o): f"the template of {s.id}" for o in s.outputs}
    return defined


def redefined(agent, code: str) -> str:
    """Why the model's own rules of a final encoding cannot be used ("" when they can): they define a predicate that
    the wiring defines (on 2026-12-10, v3o, crazy_frog's final encodings wrote the whole solution again under the
    wiring, with jump/3 defined by the template and by their own rules). code: the encoding as the model wrote it."""
    pattern = re.compile(re.escape(WIRING) + r".*?" + re.escape(END_WIRING), re.S)
    own, wired_ones = analyze(pattern.sub("", code)), defined_by_wiring(agent)
    clash = sorted(h for h in own.heads if h in wired_ones)
    if own.error or not clash:
        return ""
    return ("your rules define " + "; ".join(f"{h}, defined by {wired_ones[h]} in the wiring" for h in clash) +
            ". The wiring at the head of the encoding is fixed: never define its predicates again, read them. Drop "
            "those rules (and what only they need) and write only what the wiring does not give.")


def wired(agent, code: str) -> str:
    """A final encoding with the wiring at its head: a wiring block the model wrote again is dropped, the framework's
    is put first."""
    block = wiring(agent)
    if not block or not code.strip():
        return code
    pattern = re.compile(re.escape(WIRING) + r".*?" + re.escape(END_WIRING) + r"[ \t]*\n?", re.S)
    return block + "\n\n" + pattern.sub("", code).strip() + "\n"


def direct_fields(agent) -> dict:
    """The fields of direct.md: the last direct encoding, when there is one that failed."""
    mine = [k for k in agent.folder.encodings() if agent.folder.encoding_info(k).get("phase") == "direct"]
    return {"direct": True, "direct_path": f"encodings/encoding_{mine[-1]}.lp", "direct_run": f"runs/encoding_{mine[-1]}.json"} if mine else {"direct": False}


def blame(agent, k: int, result: dict) -> tuple[str | None, str]:
    """The subtask that makes final encoding k (wrong results) fail, and why: the one that makes most of the ground
    rules when the run is too large or too slow, else the one the agent names; None for the encoding's own rules."""
    applied = [n.removeprefix("tiger/") for n in applied_templates(agent.folder.encoding(k)) if n.startswith("tiger/")]
    if not applied:
        return None, ""
    if heavy := heaviest(result, applied):
        agent.folder.event("decision", f"encoding {k}: its failure is put on {heavy}, which makes most of the ground rules")
        return heavy, "it makes most of the ground rules of the runs that are too large or too slow"
    Culprit = create_model("Culprit", __base__=agent_module().Answer, __doc__="Your answer, which ends the step.",
                           subtask=(str, Field(description='the subtask whose template is wrong, or "none"')))
    text = prompt("agent", "blame", path=f"encodings/encoding_{k}.lp", report=runner.report(result), source=agent.folder.encoding(k),
                  applied=", ".join(applied))
    answer, _, _ = agent.step("blame", None, text, Culprit)
    named = answer.subtask if answer else None
    agent.folder.event("decision", f"encoding {k}: the agent puts its failure on {named or 'none'}")
    return (named, "the agent, reading the run, put it on this subtask") if named in applied else (None, "")


def blamed_fields(agent, k: int, result: dict, subtask: Subtask, why: str) -> dict:
    """The fields of blamed.md: the final encoding k whose failure was put on the subtask, its call, why, the run."""
    call = next((m.group(0) for m in CALL.finditer(agent.folder.encoding(k)) if m.group(1) == f"tiger/{subtask.id}"), "")
    return {"final_path": f"encodings/encoding_{k}.lp", "call": " ".join(call.split()), "why": why, "report": runner.report(result)}


def heaviest(result: dict, applied: list[str]) -> str | None:
    """The subtask that makes at least half of the ground rules on the instances too large or too slow (None when no
    instance is, or no subtask does)."""
    slow = [i for i in result["instances"].values() if any(re.search(r"takes more than", e) for e in i["errors"])]
    totals: dict[str, int] = {}
    for i in slow:
        for origin, n in i.get("by_origin", {}).items():
            totals[origin] = totals.get(origin, 0) + n
    best = max(applied, key=lambda s: totals.get(s, 0))
    return best if totals and totals.get(best, 0) * 2 >= sum(totals.values()) else None


def kept(agent) -> int | None:
    """The encoding kept after MAX_ATTEMPTS failed final encodings: the best one (agent.py keep_best)."""
    chosen = agent.folder.kept()
    agent.folder.event("decision", f"{agent_module().MAX_ATTEMPTS} final encodings failed: the best one is kept, encoding {chosen}",
                       encoding=chosen)
    return chosen


def agent_module():
    """agent.py (the loop, its classes and settings): imported when used, since agent.py imports this file."""
    import agent
    return agent
