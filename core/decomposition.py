"""DECOMPOSE (agent.py): the decomposer and its checker split the problem into subtasks with their wiring; the
agent chooses those worth a template; each gets its tests and is implemented on the state machine (core/fsm.py).
Then the final encoding: the framework puts the wiring at its head and the model writes the rest; a wrong one is
blamed on a subtask, implemented again with a test of its own, up to MAX_ATTEMPTS; then the best encoding is kept.
The functions take the agent, whose loop runs every conversation."""

import re
from functools import partial

from pydantic import BaseModel, Field, create_model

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
    """The subtasks named by the wiring issues left after the retries: the final encoding wires them itself."""
    named = {m for issue in found.issues for m in re.findall(r"\bS\d+\b", issue)}
    return [s.id for s in found.subtasks if s.id in named or s.reuse in named]


def instance_predicates(agent) -> list[str]:
    """The predicates the instances give (name/arity)."""
    return sorted(set().union(*(analyze(facts).heads for facts in agent.folder.instances().values())))


def earlier_plan(agent) -> str:
    """The plan of the direct encoding and its failures, for the decomposer ("" when there are none)."""
    plan, failures = agent.plan("direct"), agent.failures_of("direct")
    if not plan and not failures:
        return ""
    return prompt("agent", "earlier_plan", notes="notes/direct.md", written_plan=plan or "(none)", attempts=agent.attempts("direct"))


def used(found: Decomposition, given: str) -> list[str]:
    """The ids of the subtasks given by --use: ids or numbers from 1 in the order of the decomposition, by commas
    (empty: none)."""
    ids, chosen = [s.id for s in found.subtasks], []
    for item in (x.strip() for x in given.split(",") if x.strip()):
        if item.isdigit() and 1 <= int(item) <= len(ids):
            chosen.append(ids[int(item) - 1])
        elif item in ids:
            chosen.append(item)
        else:
            raise ValueError(f"--use: no subtask {item} (subtasks 1..{len(ids)}: {', '.join(ids)})")
    return list(dict.fromkeys(chosen))


def decomposition_text(found: Decomposition) -> str:
    """The decomposition as text: the plan of the choice of the subtasks and of the final encoding."""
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
    """The chosen subtasks implemented on all the workers (only_missing: those without a template yet)."""
    if agent.use is not None:  # given by the command (--use): no choice
        chosen = list(dict.fromkeys(i for s in found.subtasks if s.id in agent.use for i in (s.reuse or s.id,)))
        agent.folder.write_json("subtasks/chosen.json", chosen)
        skipped(agent, found, chosen, {s.id: f"not given by the command (use={','.join(agent.use)})" for s in found.subtasks})
        agent.folder.event("decision", f"subtasks to implement (given): {', '.join(chosen) or 'none'}")
    else:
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
    """The subtasks the agent chooses to implement; a subtask that reuses another is never implemented."""
    ids = [s.id for s in found.subtasks if not s.reuse]
    Chosen = create_model("Chosen", __base__=agent_module().Answer, __doc__="Your answer, which ends the step.",
                          implement=(list[str], Field(description="the ids of the subtasks to implement as templates")),
                          skipped=(list[Skipped], Field(description="each subtask not implemented, with why")))
    answer, _, _ = agent.step("choose", None, prompt("agent", "choose", **direct_fields(agent)) + "\n" + decomposition_text(found), Chosen)
    chosen = [i for i in answer.implement if i in ids] if answer else ids
    agent.folder.write_json("subtasks/chosen.json", chosen)
    why = skipped(agent, found, chosen, {k.id: k.reason for k in answer.skipped} if answer else {})
    agent.folder.event("decision", f"subtasks to implement: {', '.join(chosen) or 'none'}" +
                       "".join(f"; {i} not implemented: {r}" for i, r in why.items()))
    return chosen


class Skipped(BaseModel):
    """A subtask not implemented as a template, and why."""
    id: str = Field(description="the id of the subtask")
    reason: str = Field(description="why it is not implemented as a template, in one line")


def skipped(agent, found: Decomposition, chosen: list[str], reasons: dict[str, str]) -> dict[str, str]:
    """Why each subtask not chosen is not implemented (subtasks/skipped.json, id -> reason): a subtask that reuses
    another applies its template; the others take the reason given (else "no reason given")."""
    why = {s.id: f"it applies the template of {s.reuse} again" if s.reuse else " ".join(reasons.get(s.id, "").split()) or "no reason given"
           for s in found.subtasks if s.id not in chosen}
    agent.folder.write_json("subtasks/skipped.json", why)
    return why


def implement(agent, subtask: Subtask, llm, blamed: dict | None = None, procedures: list[str] = ()) -> bool:
    """A subtask implemented as a template on its tests, on the state machine: True when they pass (DONE). It starts
    with its plan, or, when blamed, in DEBUG or GROUND from its last code. A failing check: FIX (STOP after ERROR_FIXES
    in a row); failing tests: an attempt, DEBUG or GROUND (STOP after MAX_ATTEMPTS). A test it calls wrong is checked
    again by the test generator."""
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
        """One step on the subtask's code: the conversation, its check, its tests; the next step."""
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
            rules = agent.broken_rules("\n".join(found), subtask.applied) if found != [a.NO_CODE] else ""
            problems = "It cannot be used:\n" + "\n".join(f"- {e}" for e in found) + \
                       ("\n" + prompt("agent", "broken", broken_rules=rules) if rules else "")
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
    """The answer class of a subtask: the code, with wrong_test (not for library tests) and tests (when blamed)."""
    a = agent_module()
    extra = {"wrong_test": (str, Field(description='"" when every test is right; else the wrong test and why'))} if fields["answer_wrong_test"] else {}
    extra |= {"tests": (list[a.Test], Field(description="the tests of the case your tests miss"))} if fields["answer_tests"] else {}
    return create_model("SubtaskCode", __base__=a.Code, __doc__=a.Code.__doc__, **extra)


def implement_text(agent, subtask: Subtask, last: str, problems: str, blamed: dict | None = None) -> str:
    """The task of a step on a subtask: interface, library templates, tests, attempts, last code, blame."""
    calls = {t.name: t.call for t in agent.library}  # the names as they are applied (@dumbo/..., @lib/...)
    library = {"library": bool(subtask.templates), "names": ", ".join(f'"{calls.get(n, n)}"' for n in subtask.templates)}
    tests = "\n".join(f"- {test_text(t)}" for t in runnable_tests(subtask)[0] or subtask.tests) or "(none)"
    return prompt("agent", "implement", id=subtask.id, goal=subtask.goal, description=subtask.description,
                  inputs=", ".join(subtask.inputs) or "none", outputs=", ".join(subtask.outputs) or "none (a constraint)",
                  tests=tests, attempts=agent.attempts(subtask.id),
                  implement_last=bool(last or problems), source=last or "(no code)", problems=problems,
                  wrong_test=not library_tests(agent, subtask), blamed=bool(blamed), **(blamed or {}), **library)


def checked(subtask: Subtask, written: str) -> list[str]:
    """The code of a subtask set (applied: as written; code: library templates expanded) and why it cannot be used."""
    subtask.applied = written
    if not written:
        return [agent_module().NO_CODE]
    subtask.code, error, _ = expand(written, {})
    return [error] if error else check_subtask(subtask)


def tests_of(agent, subtask: Subtask, llm) -> list[dict]:
    """The tests of a subtask: saved, else its library template's, else written by the test generator."""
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
    """Whether a subtask's tests are those of its library template."""
    library = [t for t in agent.library if t.name in subtask.templates]
    return len(subtask.templates) == 1 and bool(library) and bool(library[0].tests)


def recheck(agent, subtask: Subtask, objection: str, llm) -> str:
    """A test called wrong, checked again by the test generator; what it said."""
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
    """The usable tests a blamed subtask wrote, added to its tests."""
    import json
    found, issues = read_answer(f"<tests>{json.dumps([t.model_dump() for t in tests])}</tests>", subtask)
    new = [t for t in found if t not in subtask.tests]
    if new:
        subtask.tests = subtask.tests + new
        agent.folder.save_tests(subtask)
    agent.folder.event("subtask", f"{subtask.id}: {len(new)} tests of its own added" + (f" ({'; '.join(issues)[:300]})" if issues else ""), subtask=subtask.id)


def report(subtask: Subtask, strategy: str, failure: str) -> dict:
    """The results of a subtask's tests and its measurements on each."""
    measured = []
    for test in runnable_tests(subtask)[0]:
        result = run_limited(f"{declared(subtask.inputs)}\n{subtask.code}\n{test['facts']}", models=1, timeout=10)
        measured.append({"case": test.get("case", ""), "ground_s": result.get("times", {}).get("ground"),
                         "solve_s": result.get("times", {}).get("solve"), "rules": result.get("rules", 0)})
    return {"subtask": subtask.id, "strategy": strategy, "passed": not failure, "failure": failure, "tests": len(subtask.tests),
            "measured": measured, "inputs": subtask.inputs, "outputs": subtask.outputs}


def done(agent, subtask: Subtask, passed: bool) -> bool:
    """The end of a subtask; one without a template leaves the templates to use."""
    agent.folder.event("subtask", f"{subtask.id}: {'tests pass' if passed else 'stopped, its tests do not pass'}",
                       subtask=subtask.id, status="passed" if passed else "failed")
    if passed:
        agent.state(subtask.id, "DONE")
    if not passed and f"tiger/{subtask.id}" not in agent.folder.templates():
        chosen = agent.folder.read("subtasks/chosen.json") or []
        agent.folder.write_json("subtasks/chosen.json", [i for i in chosen if i != subtask.id])
        agent.folder.write_json("subtasks/skipped.json", (agent.folder.read("subtasks/skipped.json") or {}) |
                                {subtask.id: "its tests do not pass and no template could be written: the final encoding writes its rules"})
        agent.folder.event("decision", f"{subtask.id}: no template could be written, it leaves the templates to use", subtask=subtask.id)
    return passed


def subtask_error_procedures(found: list[str]) -> list[str]:
    """The procedures for subtask code that cannot be used: fix, templates for a template call; none for a
    broken interface."""
    text = " ".join(found)
    return ((["fix"] if re.search(r"clingo|parse|unsafe|syntax", text) else []) +
            (["templates"] if re.search(r"dumbo-asp|__apply_template__|there is no template", text) else []))


# ---------------------------------------------------------------- the final encoding


def final(agent, found: Decomposition) -> int:
    """The final encoding (agent.py coding); a wrong one is blamed on a subtask, implemented again, up to
    MAX_ATTEMPTS (STOP: the best encoding is kept)."""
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
    """The task of the final encoding: the wiring, the subtasks it writes or wires itself, the failed direct
    encoding, the attempts, the last final encoding."""
    return prompt("agent", "final", wiring=wiring(agent) or "(none)", missing=missing(agent) or "none",
                  unwired=unwired(agent), attempts=agent.attempts("final"), **direct_fields(agent), **agent.last_fields("final"))


def wired_template(agent, s: Subtask) -> str | None:
    """The template a subtask's wiring applies (its own or the reused one's), when its tests pass and, with --use,
    the subtask is one given."""
    if agent.use is not None and s.id not in agent.use:
        return None
    sid = s.reuse or s.id
    report = agent.folder.read(f"templates/{sid}.json") or {}
    return f"tiger/{sid}" if f"tiger/{sid}" in agent.folder.templates() and report.get("passed") else None


def wiring(agent) -> str:
    """The wiring at the head of every final encoding: each subtask's adapters and the renamed call of its template
    (only when its tests pass); broken subtasks are left out. "" without a decomposition."""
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
    """The subtasks the final encoding writes itself (no template whose tests pass)."""
    found = agent.folder.decomposition()
    lines, left = [], set(broken(found)) if found else set()
    for s in (found.subtasks if found else []):
        if not wired_template(agent, s) and s.id not in left:
            reads = ", ".join(target(s, i) for i in s.inputs) or "nothing"
            defines = ", ".join(target(s, o) for o in s.outputs) or "nothing (a constraint)"
            lines.append(f"- {s.id}: {' '.join(s.goal.split())} It reads {reads}; it defines {defines}.")
    return "\n".join(lines)


def unwired(agent) -> str:
    """The subtasks the final encoding wires itself, with their issues, template, renaming and adapters."""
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
    """The predicates the wiring defines (name/arity -> what defines it)."""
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
    """Why the model's rules of a final encoding cannot be used: they define what the wiring defines ("" when they can)."""
    pattern = re.compile(re.escape(WIRING) + r".*?" + re.escape(END_WIRING), re.S)
    own, wired_ones = analyze(pattern.sub("", code)), defined_by_wiring(agent)
    clash = sorted(h for h in own.heads if h in wired_ones)
    if own.error or not clash:
        return ""
    return ("your rules define " + "; ".join(f"{h}, defined by {wired_ones[h]} in the wiring" for h in clash) +
            ". The wiring at the head of the encoding is fixed: never define its predicates again, read them. Drop "
            "those rules (and what only they need) and write only what the wiring does not give.")


def wired(agent, code: str) -> str:
    """A final encoding with the framework's wiring at its head (a copy written by the model is dropped)."""
    block = wiring(agent)
    if not block or not code.strip():
        return code
    pattern = re.compile(re.escape(WIRING) + r".*?" + re.escape(END_WIRING) + r"[ \t]*\n?", re.S)
    return block + "\n\n" + pattern.sub("", code).strip() + "\n"


def direct_fields(agent) -> dict:
    """The fields of direct.md: the last failed direct encoding."""
    mine = [k for k in agent.folder.encodings() if agent.folder.encoding_info(k).get("phase") == "direct"]
    return {"direct": True, "direct_path": f"encodings/encoding_{mine[-1]}.lp", "direct_run": f"runs/encoding_{mine[-1]}.json"} if mine else {"direct": False}


def blame(agent, k: int, result: dict) -> tuple[str | None, str]:
    """The subtask that makes final encoding k fail, and why: the heaviest when the run is too large or too slow,
    else the one the agent names; None for the encoding's own rules."""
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
    """The fields of blamed.md: the final encoding blamed on the subtask, its call, why, the run."""
    call = next((m.group(0) for m in CALL.finditer(agent.folder.encoding(k)) if m.group(1) == f"tiger/{subtask.id}"), "")
    return {"final_path": f"encodings/encoding_{k}.lp", "call": " ".join(call.split()), "why": why, "report": runner.report(result)}


def heaviest(result: dict, applied: list[str]) -> str | None:
    """The subtask making at least half of the ground rules on the instances too large or too slow (or None)."""
    slow = [i for i in result["instances"].values() if any(re.search(r"takes more than", e) for e in i["errors"])]
    totals: dict[str, int] = {}
    for i in slow:
        for origin, n in i.get("by_origin", {}).items():
            totals[origin] = totals.get(origin, 0) + n
    best = max(applied, key=lambda s: totals.get(s, 0))
    return best if totals and totals.get(best, 0) * 2 >= sum(totals.values()) else None


def kept(agent) -> int | None:
    """The encoding the round ends with after MAX_ATTEMPTS: the best one (agent.py keep_best)."""
    chosen = agent.folder.kept()
    agent.folder.event("decision", f"{agent_module().MAX_ATTEMPTS} final encodings failed: the best one is kept, encoding {chosen}",
                       encoding=chosen)
    return chosen


def agent_module():
    """agent.py, imported when used (it imports this file)."""
    import agent
    return agent
