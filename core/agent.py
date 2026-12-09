"""The agent of tigerASP v2: one LLM with tools, working in the folder of a problem (core/folder.py), the only state it
has: every step is a new conversation that starts from the list of the folder's files and a task
(core/prompts/agent/), and every artifact is saved in the folder. The commands (run.py, the terminal of the debugger):

    solve      a whole round, up to a final encoding (also wrong)
    decompose  only the decomposition of problem.md
    code       the final encoding, from the decomposition when there is one, else from problem.md
    run        the instances on an encoding (core/runner.py)

solve:
1. analysis: the agent reads the problem and the instances and chooses (a JSON answer, analysis.json): the encoding
   directly (A) or the decomposition first (B).
2. A, direct: it finds the templates it needs (search_templates, the k closest), applies them and writes the rest; the
   encoding runs on the instances. clingo errors (syntax, grounding) are fixed at once (ERROR_FIXES in a row at most)
   and are not attempts. An encoding that runs with wrong results is an attempt: a failure "F<n>: strategy -> what went
   wrong" in failures.json, which every new attempt gets with the number of attempts done. Then a decision by vote
   (core/vote.py, VOTES times {"continue_fixing": bool}, majority): fix again, or decompose; after MAX_ATTEMPTS
   attempts it decomposes anyway.
3. B, decomposition: the decomposer of tigerASP v1 (core/decomposer.py, with its checker) writes subtasks/; the agent
   reads them and chooses the subtasks worth implementing (a JSON answer, subtasks/chosen.json); each one is implemented
   (implement): its tests first (those of its library template when it applies exactly one that has tests, else the
   template test generator), then its code, checked, made a template (templates/S1.lp) and run on its tests, with the
   seconds and ground rules measured; failing tests are attempts of that subtask (MAX_ATTEMPTS). With the strategy
   subtasks of the workers, the subtasks are implemented on all the workers at the same time.
4. Final encoding: the agent chooses which templates to apply (all, some, adding rules of its own; the direct encoding
   that failed is in the folder) and writes it. When it runs with wrong results, the failure is put on a subtask: the
   one whose rules make most of the grounding when the run is too large or too slow (the statistics split by subtask
   with the AST, core/templater.py origins), else the subtask the agent names (a JSON answer); that subtask is
   implemented again, from its last code, with the run it was blamed for and a test of its own for the case its tests
   miss, and the final encoding written again, up to MAX_ATTEMPTS attempts. A final encoding that does not run (clingo
   errors left) blames no subtask: it is written again.
The JSON answers of the decisions (analysis, choice, blame) reason as THINK says; the turns before them do not.

Every step that writes code (the direct encoding, each subtask, the final encoding) is a state of a state machine,
which the code chooses from the folder and the runs; each transition is an event (state):
    ANALYZE  the agent navigates the folder and answers with its analysis in SECTIONS, saved in notes/<where>.md
    WRITE    in the same conversation: the code, with the whole procedure of write-encoding (apply-templates for the
             final encoding) in the task; WRITE alone, from the notes, when the analysis exists
    FIX      a clingo error: fix-clingo-errors (apply-templates for a template call), not an attempt
    DEBUG    wrong results: debug-wrong-results, an attempt
    GROUND   too large or too slow: reduce-grounding, an attempt
    DONE     right
FIX, DEBUG and GROUND are new conversations, from the code, its run and the notes.
"""

import time
import json
import re
from dataclasses import dataclass, field
from functools import cached_property

from core import progress, runner
from core.asp import extract_code, run_limited, strip_think
from core.decomposer import Decomposition, Subtask, decompose, tag
from core.folder import Folder
from core.library import load_library
from core.llm import LLM, ROOT, env, prompt, skills
from core.template_test_generator import generate, read_answer, recheck
from core.templater import CALL, applied_templates, expand, template_text, unwrapped
from core.tools import RESULT_CHARS, Tools
from core.validate import check_subtask, declared, run_test, runnable_tests, test_text
from core.vote import VOTES, vote
from core.workers import Workers

MAX_ATTEMPTS = 5  # attempts (runs with wrong results) of one phase before the agent moves on
ERROR_FIXES = 3  # fixes of clingo errors in a row (they are not attempts); then the encoding counts as a failed attempt
LIBRARY = ROOT / "core" / "library" / "templates.yaml"
TOOL_CALLS = int(env("TOOL_CALLS", "12"))  # calls of tools in one part of a step; then only the answer can be written
LAST = 'You reached the limit of tool calls: answer now, with "tool": "answer", with what you have.'
UNREAD = "Your message could not be read as one JSON object (it was cut): nothing ran. Write it again, shorter."
NO_CODE = "your answer has no code"
SAME = ("Not run: you made this same call before (and no file changed since), so its result is the same as above. "
        "Change the code or the arguments, or answer.")
SECTIONS = ("Input", "Output", "Choices", "Derived", "Conditions", "Plan")  # of the analysis (ANALYZE), saved in notes/
ACT = {"WRITE": "Write the code now, following your analysis",  # what each state asks, before its procedure
       "FIX": "Fix the error, changing only what it needs",
       "DEBUG": "Find the rule at fault and fix it: the code must be right on every case",
       "GROUND": "Make its grounding smaller, and fix what is wrong: it must be right, and in time, on every case"}
ENCODING = {"it": "your encoding", "whole": "the whole encoding"}  # the answer of a step that writes an encoding
CODE = {"it": "your code", "whole": "the code"}  # the answer of a step that implements a subtask
TEST = {"type": "object", "properties": {"case": {"type": "string"}, "facts": {"type": "string"},
                                         "answers": {"type": "array", "items": {"type": "string"}}},
        "required": ["case", "facts", "answers"]}


@dataclass
class Agent:
    """The agent on one folder: its LLM, the workers for the subtasks, the votes of a decision."""

    folder: Folder
    llm: LLM
    workers: Workers = field(default_factory=Workers)
    votes: int = VOTES

    @cached_property
    def library(self) -> list:
        """The templates of the library (search_templates, and the tests of a library template)."""
        return load_library(LIBRARY)

    # ---------------------------------------------------------------- commands

    def solve(self) -> int | None:
        """A whole round, up to a final encoding (also wrong): its number (None when there is none)."""
        self.folder.event("command", "solve")
        choice = self.analyze()
        return self.decomposed() if choice.get("decompose") else self.direct()

    def decompose(self) -> Decomposition:
        """The decomposition of problem.md, saved in subtasks/."""
        self.folder.event("step", "decompose: the problem split into subtasks (decomposer and its checker)")
        retries, reviews = int(env("DECOMPOSER_RETRIES", "1")), int(env("DECOMPOSER_REVIEWS", "3"))
        found = decompose(self.llm.ask, self.folder.problem(), retries, reviews, tools=self.llm, templates=self.library)
        self.folder.save_decomposition(found)
        self.folder.save_conversation("decompose", found.exchanges)
        self.folder.event("decomposition", f"{len(found.subtasks)} subtasks: " + "; ".join(f"{s.id} {s.goal}" for s in found.subtasks),
                          reviews=found.reviews)
        return found

    def code(self) -> int | None:
        """The final encoding, once: from the decomposition (its chosen subtasks implemented, those not yet) or, without
        one, written directly from problem.md; clingo errors fixed."""
        decomposition = self.folder.decomposition()
        if decomposition is None:
            return self.written("direct")[0]
        self.implement_chosen(decomposition, only_missing=True)
        return self.written("final")[0]

    def run(self, k: int | None = None) -> dict:
        """Run encoding k (default the last one) on the instances."""
        found = self.folder.encodings()
        if not found:
            raise ValueError("there is no encoding yet")
        k = k or found[-1]
        if k not in found:
            raise ValueError(f"there is no encoding {k} (encodings 1..{found[-1]})")
        return runner.run_encoding(self.folder, k)

    # ---------------------------------------------------------------- 1. analysis

    def analyze(self) -> dict:
        """The first choice: decompose or not (analysis.json)."""
        schema = {"type": "object", "properties": {"decompose": {"type": "boolean"}, "why": {"type": "string"}}, "required": ["decompose", "why"]}
        choice = self.decide("analyze", prompt("agent", "analyze"), prompt("agent", "choice"), schema) or {"decompose": False, "why": "no choice could be read"}
        self.folder.write_json("analysis.json", choice)
        self.folder.event("decision", f"analysis: {'decompose' if choice.get('decompose') else 'direct encoding'} ({choice.get('why', '')})")
        return choice

    # ---------------------------------------------------------------- 2. direct encoding

    def direct(self) -> int | None:
        """Branch A: encodings written directly, fixed while the vote says so, then the decomposition."""
        while True:
            k, result = self.written("direct")
            if result["status"] == "correct":
                self.state("direct", "DONE")
                return k
            self.failed(k, result, "direct")
            if len(self.folder.failures("direct")) >= MAX_ATTEMPTS:
                self.folder.event("decision", f"{MAX_ATTEMPTS} attempts failed: decompose")
                break
            if not self.keep_fixing(k, result):
                break
        return self.decomposed()

    def code_text(self, state: str) -> str:
        """What a step of the direct encoding is about: the attempts done, and the last encoding when it ran with wrong
        results. ANALYZE searches the library; the later states, when the earlier steps searched it and none of its
        templates was applied, are told not to search again (searched: those keywords)."""
        keywords = self.searched("direct") if state != "ANALYZE" else []
        return prompt("agent", "code", attempts=self.folder.attempts_text("direct"), search=state == "ANALYZE", searched=bool(keywords),
                      keywords="; ".join(keywords), **self.last_fields("direct"))

    def last_run(self, phase: str) -> dict | None:
        """The run of the last encoding of a phase (None when there is none)."""
        mine = [k for k in self.folder.encodings() if self.folder.encoding_info(k).get("phase") == phase]
        return self.folder.run(mine[-1]) if mine else None

    def searched(self, phase: str) -> list[str]:
        """The keywords of the searches of the library made by the steps of a phase, when none of its encodings applies a
        template of the library (else none: the search found something)."""
        mine = [self.folder.encoding_info(k) for k in self.folder.encodings()]
        mine = [i for i in mine if i.get("phase") == phase]
        if any(t.startswith("@dumbo/") for i in mine for t in i.get("templates", [])):
            return []
        found = []
        messages = [m for i in mine if i.get("conversation") for m in self.folder.read(i["conversation"]) or []]
        for m in messages:
            call = read_json(m.get("content") or "") if m.get("role") == "assistant" else None
            if call and call.get("tool") == "search_templates" and str(call.get("keywords", "")).strip():
                found.append(str(call["keywords"]).strip())
        return list(dict.fromkeys(found))

    def last_fields(self, phase: str) -> dict:
        """The fields of last.md: the last encoding of a phase, when it ran with wrong results (else none)."""
        mine = [k for k in self.folder.encodings() if self.folder.encoding_info(k).get("phase") == phase]
        run = self.folder.run(mine[-1]) if mine else None
        if not run or run["status"] != "wrong":
            return {"last": False}
        return {"last": True, "path": f"encodings/encoding_{mine[-1]}.lp", "run_path": f"runs/encoding_{mine[-1]}.json", "report": runner.report(run)}

    def keep_fixing(self, k: int, result: dict) -> bool:
        """The vote after a wrong direct encoding: continue fixing it (True) or decompose."""
        question = prompt("agent", "vote", attempts=self.folder.attempts_text("direct"), path=f"encodings/encoding_{k}.lp",
                          report=runner.report(result), source=self.folder.encoding(k))
        found = vote(self.llm, self.system(Tools(self.folder, self.llm, self.library)), question, "continue_fixing", self.votes)
        n = self.folder.add_vote(found | {"encoding": k})
        self.folder.event("vote", f"vote {n}: continue fixing with probability {found['p']} ({found['answers']}): "
                          f"{'continue fixing' if found['decision'] else 'decompose'}", p=found["p"])
        return found["decision"]

    def written(self, phase: str) -> tuple[int, dict]:
        """An encoding of a phase (direct, final) written in the state the folder gives (start_state), and run; its
        clingo errors fixed (FIX), ERROR_FIXES at most in a row: they are not attempts. An answer without code is
        written again from the analysis (WRITE), not fixed as an error: the fix of an empty encoding loses the task (on
        sudoku the final encoding from the templates became a direct one written again from scratch). It is asked with
        another seed (again)."""
        k, result = self.encode(phase, self.start_state(phase))
        for n in range(1, ERROR_FIXES + 1):
            if result["status"] != "error":
                break
            if result["error"] == NO_CODE:
                self.folder.event("error", f"encoding {k} has no code: written again from the analysis (not an attempt)", encoding=k)
                k, result = self.again(phase, n)
                continue
            self.folder.event("error", f"encoding {k} does not run: fixed (not an attempt)", encoding=k)
            k, result = self.encode(phase, "FIX", (k, result))
        return k, result

    def start_state(self, phase: str) -> str:
        """The state a phase starts a new encoding in: ANALYZE (then WRITE) when it has no analysis yet (notes/), DEBUG
        or GROUND when its last encoding ran with wrong results (GROUND when an instance is too large or too slow),
        else WRITE from the analysis (its last encoding did not run)."""
        if not (self.folder.path / notes_of(phase)).exists():
            return "ANALYZE"
        return state_of(run_skills(self.last_run(phase)), "WRITE")

    def again(self, phase: str, n: int) -> tuple[int, dict]:
        """The encoding written again from the analysis with another seed (the seed + 100 n): with the same seed the
        same conversation can give the same empty answer."""
        seed = self.llm.seed
        self.llm.seed = seed + 100 * n
        try:
            return self.encode(phase, "WRITE")
        finally:
            self.llm.seed = seed

    def encode(self, phase: str, state: str, error: tuple[int, dict] | None = None) -> tuple[int, dict]:
        """One step of a phase (direct, final) that writes an encoding, in a state; error: for FIX, the encoding that
        does not run and its run. The encoding saved (encodings/), then run on the instances (runs/)."""
        step = ("code" if phase == "direct" else "final") + ("_error" if state == "FIX" else "")
        if state == "FIX":
            k, result = error
            subject = prompt("agent", "error", path=f"encodings/encoding_{k}.lp", clingo_error=result["error"],
                             from_template=bool(result.get("templates")), names=", ".join(result.get("templates", [])))
        else:
            subject = self.code_text(state) if phase == "direct" else self.final_text()
        skills = (error_skills(error[1]) if state == "FIX" else run_skills(self.last_run(phase)) if state in ("DEBUG", "GROUND")
                  else ["write-encoding" if phase == "direct" else "apply-templates"])
        answer, path = self.coded(step, phase, state, subject, skills, ENCODING)
        code = extract_code(answer) if "```" in answer else ""
        state = "WRITE" if state == "ANALYZE" else state  # the state that wrote the code
        info = {"step": step, "phase": phase, "state": state, "strategy": tag(strip_think(answer), "strategy"), "conversation": path,
                "templates": applied_templates(code)}
        k = self.folder.add_encoding(code or f"% {NO_CODE}", info)
        self.folder.event("encoding", f"encoding {k} ({phase}, {state}): {info['strategy'] or '-'}", encoding=k, phase=phase, state=state)
        if code:
            return k, runner.run_encoding(self.folder, k)
        result = {"encoding": k, "status": "error", "error": NO_CODE, "instances": {}, "by_origin": {}}
        self.folder.save_run(k, result)
        return k, result

    def failed(self, k: int, result: dict, phase: str, subtask: str | None = None) -> None:
        """Record encoding k, which ran with wrong results (or never ran: clingo errors left), as a failed attempt."""
        strategy = self.folder.encoding_info(k).get("strategy") or "-"
        self.folder.add_failure(f"encoding {k}, {strategy} -> {runner.summary(result)}", phase, k, subtask)

    # ---------------------------------------------------------------- 3. decomposition and subtasks

    def decomposed(self) -> int | None:
        """Branch B: the decomposition (made if not yet), the subtasks chosen and implemented, the final encoding."""
        decomposition = self.folder.decomposition() or self.decompose()
        if not decomposition.subtasks:
            self.folder.event("error", "the decomposition has no subtask: no final encoding")
            return None
        self.implement_chosen(decomposition)
        return self.final(decomposition)

    def implement_chosen(self, decomposition: Decomposition, only_missing: bool = False) -> None:
        """The agent chooses the subtasks worth implementing (subtasks/chosen.json, chosen again unless only_missing and
        already chosen), and they are implemented (with only_missing, those without a template)."""
        chosen = self.folder.read("subtasks/chosen.json") if only_missing else None
        chosen = chosen if chosen is not None else self.choose(decomposition)
        todo = [s for s in decomposition.subtasks if s.id in chosen and not (only_missing and f"tiger/{s.id}" in self.folder.templates())]
        if self.workers.strategy == "subtasks" and len(self.workers.llms) > 1 and len(todo) > 1:
            self.folder.event("step", f"implementing {', '.join(s.id for s in todo)} on {len(self.workers.llms)} workers")
            self.workers.map(todo, lambda s, llm: self.implement(s, llm))
        else:
            for s in todo:
                self.implement(s, self.llm)

    def choose(self, decomposition: Decomposition) -> list[str]:
        """The subtasks the agent chooses to implement as templates."""
        ids = [s.id for s in decomposition.subtasks]
        schema = {"type": "object", "properties": {"implement": {"type": "array", "items": {"type": "string", "enum": ids}}}, "required": ["implement"]}
        found = self.decide("choose", prompt("agent", "choose", **self.direct_fields()), prompt("agent", "chosen"), schema)
        chosen = [i for i in (found or {}).get("implement", ids) if i in ids] if found else ids
        self.folder.write_json("subtasks/chosen.json", chosen)
        self.folder.event("decision", f"subtasks to implement: {', '.join(chosen) or 'none'}")
        return chosen

    def direct_fields(self) -> dict:
        """The fields of direct.md: the last direct encoding, when there is one that failed."""
        mine = [k for k in self.folder.encodings() if self.folder.encoding_info(k).get("phase") == "direct"]
        return {"direct": True, "direct_path": f"encodings/encoding_{mine[-1]}.lp", "direct_run": f"runs/encoding_{mine[-1]}.json"} if mine else {"direct": False}

    def implement(self, subtask: Subtask, llm: LLM, blamed: dict | None = None, skills: list[str] = ()) -> bool:
        """A subtask implemented as a template, on its tests: True when they pass. Its states: ANALYZE then WRITE (WRITE
        from its analysis when it has one), FIX for clingo errors and checks (ERROR_FIXES in a row, not attempts),
        DEBUG (GROUND when a test takes too long) for failing tests, which are attempts (MAX_ATTEMPTS). blamed: the
        final encoding whose failure was put on it (blamed_fields), skills: those of its run (run_skills): it starts in
        DEBUG or GROUND from its last code, with that run, and adds the case its tests miss as a test of its own. A test
        it says is wrong (<wrong_test>) is checked again by the template test generator."""
        subtask.tests = self.tests_of(subtask, llm)
        self.folder.event("subtask", f"{subtask.id}: implementing ({subtask.goal})", subtask=subtask.id, status="running")
        last = (subtask.applied or unwrapped(self.folder.templates().get(f"tiger/{subtask.id}", ""))).strip() if blamed else ""
        problems, errors, attempts = "", 0, 0
        if blamed:  # DEBUG, or GROUND when the run it was blamed for is too large or too slow
            reading = list(skills or ["debug-wrong-results"])
            state = state_of(reading, "DEBUG")
        else:
            reading = ["write-encoding"]
            state = "WRITE" if (self.folder.path / notes_of(subtask.id)).exists() else "ANALYZE"
        while True:
            answer, _ = self.coded(f"implement_{subtask.id}", subtask.id, state, self.implement_text(subtask, last, problems, blamed),
                                   reading, CODE | {"answer_wrong_test": not self.library_tests(subtask), "answer_tests": bool(blamed)}, llm)
            strategy = tag(strip_think(answer), "strategy") or "-"
            if blamed:
                self.added_tests(subtask, answer)
            found = self.checked(subtask, extract_code(answer) if "```" in answer else "")
            last = subtask.applied
            if found:  # it does not run or breaks its interface: fixed (FIX), not an attempt; no code: WRITE again
                errors += 1
                problems = "It cannot be used:\n" + "\n".join(f"- {e}" for e in found)
                if found == [NO_CODE]:
                    state, reading = "WRITE", ["write-encoding"]
                else:
                    state, reading = "FIX", subtask_error_skills(found)
                if errors > ERROR_FIXES:
                    self.folder.add_failure(f"{strategy} -> it cannot be used: {found[0][:300]}", "subtask", None, subtask.id)
                    return self.done(subtask, False)
                continue
            errors, failure, said = 0, run_test(subtask), ""
            if failure and not self.library_tests(subtask) and (objection := tag(strip_think(answer), "wrong_test")):
                said = self.recheck(subtask, objection, llm)
                failure = run_test(subtask)  # on the tests as they are now
            self.folder.save_template(subtask, template_text(subtask), self.report(subtask, strategy, failure))
            if not failure:
                return self.done(subtask, True)
            attempts += 1
            self.folder.add_failure(f"{strategy} -> its tests fail: {failure[:600]}", "subtask", None, subtask.id)
            if attempts >= MAX_ATTEMPTS:
                return self.done(subtask, False)
            problems = f"Its tests fail: {failure}" + (f"\nYou said a test is wrong; {said}" if said else "")
            reading = (["reduce-grounding"] if "takes more than" in failure else []) + \
                      (["debug-wrong-results"] if re.search(r"the test fails|clingo error", failure) else [])
            state = state_of(reading, "DEBUG")

    def recheck(self, subtask: Subtask, objection: str, llm: LLM) -> str:
        """A test the implementer says is wrong, checked again by the template test generator, which corrects the tests
        or keeps them; what it said, as the implementer reads it."""
        self.folder.event("step", f"{subtask.id}: a test is said to be wrong, the template test generator checks it", subtask=subtask.id)
        tests, conversation, said = recheck(llm.ask, subtask, objection, llm)
        self.folder.save_conversation(f"tests_{subtask.id}_check", conversation)
        if tests is not subtask.tests:
            subtask.tests = tests
            self.folder.save_tests(subtask)
        self.folder.event("decision", f"{subtask.id}: {said}", subtask=subtask.id)
        return said

    def added_tests(self, subtask: Subtask, answer: str) -> None:
        """The tests a blamed subtask writes for the case its tests miss (<tests>), added to its tests when usable."""
        if not tag(strip_think(answer), "tests"):
            return
        found, issues = read_answer(answer, subtask)
        new = [t for t in found if t not in subtask.tests]
        if new:
            subtask.tests = subtask.tests + new
            self.folder.save_tests(subtask)
        self.folder.event("subtask", f"{subtask.id}: {len(new)} tests of its own added" + (f" ({'; '.join(issues)[:300]})" if issues else ""), subtask=subtask.id)

    def implement_text(self, subtask: Subtask, last: str, problems: str, blamed: dict | None = None) -> str:
        """What a step of implementing a subtask is about: its interface, library templates, tests, attempts and last
        code; the final encoding whose failure was put on it (blamed); how to say a test is wrong (not for library
        tests)."""
        library = {"library": bool(subtask.templates), "names": ", ".join(subtask.templates)}
        tests = "\n".join(f"- {test_text(t)}" for t in runnable_tests(subtask)[0] or subtask.tests) or "(none)"
        return prompt("agent", "implement", id=subtask.id, goal=subtask.goal, description=subtask.description,
                      inputs=", ".join(subtask.inputs) or "none", outputs=", ".join(subtask.outputs) or "none (a constraint)",
                      tests=tests, attempts=self.folder.attempts_text("subtask", subtask.id),
                      implement_last=bool(last or problems), source=last or "(no code)", problems=problems,
                      wrong_test=not self.library_tests(subtask), blamed=bool(blamed),
                      **(blamed or {}), **library)

    def checked(self, subtask: Subtask, written: str) -> list[str]:
        """The code of a subtask set (applied: as written, code: its library templates expanded) and why it cannot be
        used: no code, dumbo-asp or clingo errors, its interface broken (core/validate.py check_subtask)."""
        subtask.applied = written
        if not written:
            return [NO_CODE]
        subtask.code, error, _ = expand(written, {})
        return [error] if error else check_subtask(subtask)

    def tests_of(self, subtask: Subtask, llm: LLM) -> list[dict]:
        """The tests of a subtask: those saved, else those of its library template (when it applies exactly one that has
        tests), else written by the template test generator; saved in templates/S1.tests.yaml."""
        saved = self.folder.tests(subtask.id)
        if saved is not None:
            return saved
        if self.library_tests(subtask):
            subtask.tests = next(t for t in self.library if t.name in subtask.templates).tests
        else:
            self.folder.event("step", f"{subtask.id}: the template test generator writes its tests", subtask=subtask.id)
            subtask.tests, conversation = generate(llm.ask, subtask, llm)
            self.folder.save_conversation(f"tests_{subtask.id}", conversation)
        self.folder.save_tests(subtask)
        return subtask.tests

    def library_tests(self, subtask: Subtask) -> bool:
        """Whether the tests of a subtask are those of its library template (it applies exactly one that has tests)."""
        library = [t for t in self.library if t.name in subtask.templates]
        return len(subtask.templates) == 1 and bool(library) and bool(library[0].tests)

    def report(self, subtask: Subtask, strategy: str, failure: str) -> dict:
        """The results of the tests of a subtask's template and its measurements on each test (seconds, ground rules)."""
        measured = []
        for test in runnable_tests(subtask)[0]:
            result = run_limited(f"{declared(subtask.inputs)}\n{subtask.code}\n{test['facts']}", models=1, timeout=10)
            measured.append({"case": test.get("case", ""), "ground_s": result.get("times", {}).get("ground"),
                             "solve_s": result.get("times", {}).get("solve"), "rules": result.get("rules", 0)})
        return {"subtask": subtask.id, "strategy": strategy, "passed": not failure, "failure": failure, "tests": len(subtask.tests),
                "measured": measured, "inputs": subtask.inputs, "outputs": subtask.outputs}

    def done(self, subtask: Subtask, passed: bool) -> bool:
        """The end of the implementation of a subtask. One that ends without a template (its code could never be used)
        leaves the templates to use (subtasks/chosen.json): the final encoding would apply a template that is not
        there."""
        self.folder.event("subtask", f"{subtask.id}: {'tests pass' if passed else 'stopped, its tests do not pass'}",
                          subtask=subtask.id, status="passed" if passed else "failed")
        if passed:
            self.state(subtask.id, "DONE")
        if not passed and f"tiger/{subtask.id}" not in self.folder.templates():
            chosen = self.folder.read("subtasks/chosen.json") or []
            self.folder.write_json("subtasks/chosen.json", [i for i in chosen if i != subtask.id])
            self.folder.event("decision", f"{subtask.id}: no template could be written, it leaves the templates to use", subtask=subtask.id)
        return passed

    # ---------------------------------------------------------------- 4. final encoding

    def final(self, decomposition: Decomposition) -> int:
        """The final encoding from the templates; a wrong one is put on a subtask, which is implemented again, up to
        MAX_ATTEMPTS attempts."""
        while True:
            k, result = self.written("final")
            if result["status"] == "correct":
                self.state("final", "DONE")
                return k
            if result["status"] == "error":  # clingo errors left: the encoding is at fault, it is written again
                self.folder.event("decision", f"encoding {k} does not run: no subtask is blamed, the final encoding is written again")
                blamed, why = None, ""
            else:
                blamed, why = self.blame(k, result)
            self.failed(k, result, "final", blamed)
            if len(self.folder.failures("final")) >= MAX_ATTEMPTS:
                return self.kept(k)
            subtask = next((s for s in decomposition.subtasks if s.id == blamed), None)
            if subtask:
                self.implement(subtask, self.llm, self.blamed_fields(k, result, subtask, why), run_skills(result))

    def blamed_fields(self, k: int, result: dict, subtask: Subtask, why: str) -> dict:
        """The fields of blamed.md: the final encoding k whose failure was put on the subtask, its call, why, the run."""
        call = next((m.group(0) for m in CALL.finditer(self.folder.encoding(k)) if m.group(1) == f"tiger/{subtask.id}"), "")
        return {"final_path": f"encodings/encoding_{k}.lp", "call": " ".join(call.split()), "why": why, "report": runner.report(result)}

    def kept(self, k: int) -> int:
        """The encoding kept after MAX_ATTEMPTS failed final encodings: the last one that runs (with wrong results), or
        the last one, k, when none before it runs."""
        running = [n for n in self.folder.encodings() if (self.folder.run(n) or {}).get("status", "error") != "error"]
        kept = running[-1] if running else k
        why = "the last one that runs" if running else "none runs, the last one"
        self.folder.event("decision", f"{MAX_ATTEMPTS} final encodings failed: {why} is kept, encoding {kept}", encoding=kept)
        self.folder.keep(kept)
        return kept

    def final_text(self) -> str:
        """What a step of the final encoding is about: the templates there are (only those: a subtask whose template
        could not be written has none), the direct encoding that failed, the attempts, the last final encoding."""
        return prompt("agent", "final", templates=", ".join(self.folder.templates()) or "none", attempts=self.folder.attempts_text("final"),
                      **self.direct_fields(), **self.last_fields("final"))

    def blame(self, k: int, result: dict) -> tuple[str | None, str]:
        """The subtask that makes final encoding k (which runs with wrong results) fail, and why: from the statistics
        when the run is too large or too slow and one subtask makes most of the ground rules, else the one the agent
        names; None for the encoding's own rules."""
        applied = [n.removeprefix("tiger/") for n in applied_templates(self.folder.encoding(k)) if n.startswith("tiger/")]
        if not applied:
            return None, ""
        if heavy := heaviest(result, applied):
            self.folder.event("decision", f"encoding {k}: its failure is put on {heavy}, which makes most of the ground rules")
            return heavy, "it makes most of the ground rules of the runs that are too large or too slow"
        schema = {"type": "object", "properties": {"subtask": {"type": "string", "enum": applied + ["none"]}}, "required": ["subtask"]}
        text = prompt("agent", "blame", path=f"encodings/encoding_{k}.lp", report=runner.report(result), source=self.folder.encoding(k),
                      applied=", ".join(applied))
        found = (self.decide("blame", text, 'Answer now in JSON: {"subtask": "S..."} or {"subtask": "none"}.', schema) or {}).get("subtask")
        self.folder.event("decision", f"encoding {k}: the agent puts its failure on {found or 'none'}")
        return (found, "the agent, reading the run, put it on this subtask") if found in applied else (None, "")

    # ---------------------------------------------------------------- the conversations

    def coded(self, name: str, where: str, state: str, subject: str, skills: list[str], answer: dict,
              llm: LLM | None = None) -> tuple[str, str]:
        """One step of the state machine that writes code, for where (direct, final, a subtask): ANALYZE then WRITE in
        one conversation (the analysis checked for its SECTIONS, asked once more when some lack, and saved in notes/),
        or one other state (WRITE from the analysis, FIX, DEBUG, GROUND) in a new conversation. The task is the subject
        of the step and what the state asks (state.md), with the whole procedure of its skills: in the task, the
        procedure no longer depends on the model reading it (gpt-oss read none of the skills its tasks named). answer:
        what the answer holds (it, whole; answer_wrong_test, answer_tests: its fields for a subtask), asked at the end
        in the form of a JSON schema (answered). The answer and the path of the saved conversation."""
        llm, notes = llm or self.llm, notes_of(where)
        procedure = {"procedure": bool(skills), "names": ", ".join(skills), "text": procedure_text(skills)}
        write = prompt("agent", "state", act=ACT["WRITE" if state == "ANALYZE" else state], notes=notes,
                       from_notes=state != "ANALYZE" and (self.folder.path / notes).exists(), **procedure, **answer)
        self.state(where, state)
        if state != "ANALYZE":
            answer_text, messages = self.talk(name, f"{subject}\n{write}", llm, answer=answer)
            return answer_text, self.folder.save_conversation(name, messages)
        asked = []

        def then(reply: str) -> tuple[str, bool] | None:  # after the analysis: its sections checked, saved; then WRITE (the last part)
            if "WRITE" in asked:
                return None
            missing = [s for s in SECTIONS if not re.search(rf"^\s*#+\s*{s}\b", reply, re.M | re.I)]
            if missing and not asked:
                asked.append("again")
                self.folder.event("state", f"{where}: ANALYZE, the analysis lacks {', '.join(missing)}: asked again", state="ANALYZE", where=where)
                return prompt("agent", "sections", missing=", ".join(missing)), False
            self.folder.write(notes, reply.strip() + "\n")
            asked.append("WRITE")
            self.state(where, "WRITE", f"analysis in {notes}" + (f", without {', '.join(missing)}" if missing else ""))
            return write, True
        answer_text, messages = self.talk(name, f"{subject}\n{prompt('agent', 'state_analyze', notes=notes)}", llm, then, answer)
        return answer_text, self.folder.save_conversation(name, messages)

    def state(self, where: str, state: str, why: str = "") -> None:
        """A transition of the state machine: an event (the page shows the state of each step live)."""
        self.folder.event("state", f"{where}: {state}" + (f" ({why})" if why else ""), state=state, where=where)

    def talk(self, name: str, task: str, llm: LLM, then=None, answer: dict | None = None) -> tuple[str, list[dict]]:
        """The conversation of a step: each message of the LLM is one JSON object, a call of a tool or the answer
        (calls). then(answer), when given, can give the next message of the same conversation and whether it opens its
        last part (ANALYZE, then WRITE), and the conversation goes on. answer (a step that writes code): what the answer
        of its last part holds (answer_fields); every other answer is a text."""
        self.folder.event("step", f"{name}: started")
        tools = Tools(self.folder, llm, self.library)
        text = f"The files of the problem folder (your memory):\n{self.folder.listing()}\n\n{task}"
        messages = [{"role": "system", "content": self.system(tools)}, {"role": "user", "content": text}]

        done: dict[str, str] = {}  # the calls since the last echo, and their results: a call made again is not run

        def use(tool: str, args: dict) -> str | tuple[str, dict]:
            key = f"{tool} {json.dumps(args, sort_keys=True)}"
            if key in done:
                result = SAME
            elif tool == "think":
                result = self.think(llm, messages[:-1], str(args.get("question") or ""))
            else:
                result = tools(tool, args)
            if tool == "echo":
                done.clear()  # a file changed: the same call may give another result
            elif result != SAME:
                done[key] = result[0] if isinstance(result, tuple) else result
            text = result[0] if isinstance(result, tuple) else result
            self.folder.event("tool", f"{tool} {json.dumps(args, ensure_ascii=False)[:300]}", tool=tool, result=text[:500], echo=False)
            return result
        final = then is None
        text = self.calls(llm, use, messages, tools.specs(), answer if answer is not None and final else None)
        while then and (more := then(text)):
            message, final = more
            messages.append({"role": "user", "content": message})
            text = self.calls(llm, use, messages, tools.specs(), answer if answer is not None and final else None)
        self.folder.event("step", f"{name}: answered ({len(text)} characters)")
        return text, messages

    def system(self, tools: Tools) -> str:
        """The system prompt of the agent, with its tools and their arguments."""
        listed = "\n".join(f"- {t['function']['name']}: {t['function']['description']} Arguments: " +
                            (", ".join(f'"{k}"{"" if k in t["function"]["parameters"]["required"] else " (optional)"}: {v["description"]}'
                                       for k, v in t["function"]["parameters"]["properties"].items()) or "none") + "."
                            for t in tools.specs())
        return prompt("agent", tools=listed)

    def calls(self, llm: LLM, use, messages: list[dict], specs: list[dict], answer: dict | None) -> str:
        """The turns of the LLM until it answers: each message is one JSON object under a schema the server enforces
        as a grammar (calls_schema), so it is never a tool call the server cannot read, never empty, and it streams as
        it comes. Without it, Ollama read the tool calls itself, and a call that never closed came back empty after up
        to 70,000 tokens (qwen3.8, gemma4) or as a server error (qwen3.8: "XML syntax error"; gpt-oss: "error parsing
        tool call"). A call runs and its result comes in the next message; after TOOL_CALLS calls only the answer can
        be written. The answer as the steps read it (answer_text)."""
        fields = answer_fields(answer)
        for turn in range(1, TOOL_CALLS + 2):
            last = turn > TOOL_CALLS
            if last:
                messages.append({"role": "user", "content": LAST})
            label = "last (answer only)" if last else str(turn)
            progress.step("llm", f"turn {label}: waiting for the LLM", status="waiting", turn=label)
            progress.bind()  # the events of the streamed answer (core/llm.py) are of this run
            start, tokens = time.time(), getattr(llm, "tokens", 0)
            message = llm.chat(messages, [], think="false", schema=calls_schema([] if last else specs, fields))
            messages.append(message)
            found = read_json(message.get("content") or "")
            tool = found.pop("tool", None) if found else None
            progress.step("llm", f"turn {label}: answered ({tool or 'unreadable'})", status="answered", turn=label,
                          tokens=getattr(llm, "tokens", 0) - tokens, seconds=progress.since(start))
            if tool == "answer":
                return answer_text(found, answer)
            if tool is None:
                if last:
                    return ""
                messages.append({"role": "user", "content": UNREAD})
                continue
            progress.step("tool", f"{tool}: {found.get('code', '') or found.get('keywords', '') or json.dumps(found)}", tool=tool)
            result = use(tool, found)
            result, kept = result if isinstance(result, tuple) else (result, {})  # kept: saved, never sent (the reasoning of think)
            progress.step("result", f"{tool}: {result}", tool=tool)
            messages.append({"role": "user", "content": f"Result of {tool}:\n{result}"} | kept)
        return ""

    def think(self, llm: LLM, before: list[dict], question: str) -> tuple[str, dict]:
        """The think tool: the conversation before the call of think, and the question, in a call with reasoning and
        without a schema; its answer, the conclusions (the end of its reasoning when it gave none), is the result of
        the tool. The reasoning is kept on the result in the saved conversation (the page shows it), never sent again."""
        asked = before + [{"role": "user", "content": prompt("agent", "think", question=question)}]
        level = getattr(llm, "think", "")  # THINK=false: no reasoning at all; low/medium/high: that level
        reply = llm.chat(asked, [], think=level if level in ("false", "low", "medium", "high") else "true")
        conclusions = strip_think(reply.get("content") or "").strip()
        reasoning = reply.get("thinking") or reply.get("reasoning_content") or ""
        if not conclusions:
            conclusions = f"(no conclusions written; the end of the reasoning:)\n...{reasoning[-RESULT_CHARS:]}" if reasoning else "(no answer)"
        cut = conclusions if len(conclusions) <= RESULT_CHARS else conclusions[:RESULT_CHARS] + "\n... (cut)"
        return cut, ({"thinking": reasoning} if reasoning else {})

    def decide(self, name: str, task: str, question: str, schema: dict) -> dict | None:
        """A step that ends with a JSON answer: the conversation with the tools, then the question answered in the form
        of the schema (structured output), with reasoning (the THINK of the LLM: none with THINK=false): the decision
        itself is where the step must think; None when it cannot be read."""
        _, messages = self.talk(name, task, self.llm)
        messages.append({"role": "user", "content": question})
        message = self.llm.chat(messages, [], schema=schema)
        messages.append(message)
        self.folder.save_conversation(name, messages)
        try:
            found = json.loads(strip_think(message.get("content") or "").strip().strip("`").removeprefix("json"))
        except json.JSONDecodeError:
            return None
        return found if isinstance(found, dict) else None


def answer_fields(answer: dict | None) -> dict:
    """The fields of the answer of a step: the strategy and the code of a step that writes code (answer: it, whole;
    answer_wrong_test, answer_tests for a subtask: the test it says is wrong, the tests it adds when blamed), else a
    text."""
    if answer is None:
        return {"text": {"type": "string"}}
    fields = {"strategy": {"type": "string"}, "code": {"type": "string"}}
    fields |= {"wrong_test": {"type": "string"}} if answer.get("answer_wrong_test") else {}
    return fields | ({"tests": {"type": "array", "items": TEST}} if answer.get("answer_tests") else {})


def calls_schema(specs: list[dict], fields: dict) -> dict:
    """The schema of a message of the agent: one of the tools, {"tool": name, its arguments}, or the answer,
    {"tool": "answer", its fields}."""
    options = [{"type": "object", "properties": {"tool": {"const": t["function"]["name"]}} | t["function"]["parameters"]["properties"],
                "required": ["tool", *t["function"]["parameters"]["required"]]} for t in specs]
    options.append({"type": "object", "properties": {"tool": {"const": "answer"}} | fields, "required": ["tool", *fields]})
    return {"anyOf": options}


def read_json(text: str) -> dict | None:
    """The JSON object of a message; None when it cannot be read (a call cut by the timeout)."""
    try:
        found = json.loads(strip_think(text).strip().strip("`").removeprefix("json"))
    except json.JSONDecodeError:
        return None
    return found if isinstance(found, dict) else None


def answer_text(found: dict, answer: dict | None) -> str:
    """The answer as the steps read it: its text; for code, <strategy>, the code in an ```asp block, <wrong_test>,
    <tests>."""
    if answer is None:
        return str(found.get("text") or "")
    text = f"<strategy>{found.get('strategy') or ''}</strategy>\n```asp\n{found.get('code') or ''}\n```"
    text += f"\n<wrong_test>{found['wrong_test']}</wrong_test>" if str(found.get("wrong_test") or "").strip() else ""
    return text + (f"\n<tests>{json.dumps(found['tests'])}</tests>" if found.get("tests") else "")


def procedure_text(names: list[str]) -> str:
    """The whole procedures of skills, for the task of a state ("" for none). The skills are general (for any problem),
    so the state, not the problem, chooses them."""
    known = skills()
    return "\n\n".join(known[n][1] for n in dict.fromkeys(names) if n in known)


def notes_of(where: str) -> str:
    """The file of the analysis of a phase (direct, final) or of a subtask."""
    return f"notes/{where}.md"


def state_of(skills: list[str], otherwise: str) -> str:
    """The state of the skills of a wrong run: GROUND when a run is too large or too slow, DEBUG when it is wrong
    otherwise, else otherwise."""
    return "GROUND" if "reduce-grounding" in skills else "DEBUG" if "debug-wrong-results" in skills else otherwise


def subtask_error_skills(found: list[str]) -> list[str]:
    """The skills for the code of a subtask that cannot be used: fix-clingo-errors for a clingo error, apply-templates
    for an error of a template call; none for a broken interface (what it must define or read)."""
    text = " ".join(found)
    return ((["fix-clingo-errors"] if re.search(r"clingo|parse|unsafe|syntax", text) else []) +
            (["apply-templates"] if re.search(r"dumbo-asp|__apply_template__|there is no template", text) else []))


def run_skills(run: dict | None) -> list[str]:
    """The skills for an encoding that ran with wrong results: reduce-grounding when an instance is too large or too
    slow, debug-wrong-results when one is wrong otherwise; none for a run that is right or did not run."""
    if not run or run.get("status") != "wrong":
        return []
    errors = [e for i in run.get("instances", {}).values() for e in i.get("errors", [])]
    slow = [e for e in errors if "takes more than" in e]
    return (["reduce-grounding"] if slow else []) + (["debug-wrong-results"] if len(slow) < len(errors) else [])


def error_skills(result: dict) -> list[str]:
    """The skills for an encoding that does not run: apply-templates for an error of a template call (dumbo-asp
    cannot expand it, a call without its full stop, a template that is not there), else fix-clingo-errors (and
    apply-templates too when the error is in the rules of a template)."""
    error = result.get("error", "")
    if re.search(r"dumbo-asp cannot expand|__apply_template__ calls are not ended|there is no template", error):
        return ["apply-templates"]
    return ["fix-clingo-errors"] + (["apply-templates"] if result.get("templates") else [])


def heaviest(result: dict, applied: list[str]) -> str | None:
    """The subtask that makes at least half of the ground rules on the instances that are too large or too slow (None
    when no instance is, or no subtask does)."""
    slow = [i for i in result["instances"].values() if any(re.search(r"takes more than", e) for e in i["errors"])]
    totals: dict[str, int] = {}
    for i in slow:
        for origin, n in i.get("by_origin", {}).items():
            totals[origin] = totals.get(origin, 0) + n
    best = max(applied, key=lambda s: totals.get(s, 0))
    return best if totals and totals.get(best, 0) * 2 >= sum(totals.values()) else None
