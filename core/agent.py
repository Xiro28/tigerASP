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
   implemented again, with its failures, and the final encoding written again, up to MAX_ATTEMPTS attempts.
"""

import asyncio
import json
import re
from dataclasses import dataclass, field
from functools import cached_property

from core import runner
from core.asp import extract_code, run_limited, strip_think
from core.conversation import turns
from core.decomposer import Decomposition, Subtask, decompose, tag
from core.folder import Folder
from core.library import load_library
from core.llm import LLM, ROOT, env, prompt
from core.template_test_generator import generate
from core.templater import applied_templates, expand, template_text
from core.tools import RESULT_CHARS, Tools
from core.validate import check_subtask, declared, run_test, runnable_tests, test_text
from core.vote import VOTES, vote
from core.workers import Workers

MAX_ATTEMPTS = 5  # attempts (runs with wrong results) of one phase before the agent moves on
ERROR_FIXES = 3  # fixes of clingo errors in a row (they are not attempts); then the encoding counts as a failed attempt
LIBRARY = ROOT / "core" / "library" / "templates.yaml"
LAST = ("You reached the limit of tool calls: answer now, in the required format, with what you have.")
EMPTY = "Your answer was empty: everything stayed in your reasoning. Answer now, in the required format."
NO_CODE = "your answer has no ```asp block with the code"
SAME = ("Not run: you made this same call before (and no file changed since), so its result is the same as above. "
        "Change the code or the arguments, or answer.")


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
            return self.written("code", lambda: self.code_text(), "direct")[0]
        self.implement_chosen(decomposition, only_missing=True)
        return self.written("final", lambda: self.final_text(), "final")[0]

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
            k, result = self.written("code", lambda: self.code_text(), "direct")
            if result["status"] == "correct":
                return k
            self.failed(k, result, "direct")
            if len(self.folder.failures("direct")) >= MAX_ATTEMPTS:
                self.folder.event("decision", f"{MAX_ATTEMPTS} attempts failed: decompose")
                break
            if not self.keep_fixing(k, result):
                break
        return self.decomposed()

    def code_text(self) -> str:
        """The task of a direct encoding: the attempts done, and the last encoding when it ran with wrong results."""
        return prompt("agent", "code", attempts=self.folder.attempts_text("direct"), **self.last_fields("direct"))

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
        found = vote(self.llm, prompt("agent"), question, "continue_fixing", self.votes)
        n = self.folder.add_vote(found | {"encoding": k})
        self.folder.event("vote", f"vote {n}: continue fixing with probability {found['p']} ({found['answers']}): "
                          f"{'continue fixing' if found['decision'] else 'decompose'}", p=found["p"])
        return found["decision"]

    def written(self, step: str, text, phase: str, llm: LLM | None = None) -> tuple[int, dict]:
        """An encoding written by a step (text(): its task) and run; its clingo errors fixed, ERROR_FIXES at most in
        a row (they are not attempts). An answer without code is given the same task again, not the fix of an error:
        the fix of an empty encoding loses the task (on sudoku the final encoding from the templates became a direct
        one written again from scratch). It is asked with another seed (again)."""
        task = text()
        k, result = self.encode(step, task, phase)
        for n in range(1, ERROR_FIXES + 1):
            if result["status"] != "error":
                break
            if result["error"] == NO_CODE:
                self.folder.event("error", f"encoding {k} has no code: the same task again (not an attempt)", encoding=k)
                k, result = self.again(step, task, phase, n)
                continue
            self.folder.event("error", f"encoding {k} does not run: fixed (not an attempt)", encoding=k)
            k, result = self.encode(f"{step}_error", prompt("agent", "error", path=f"encodings/encoding_{k}.lp", clingo_error=result["error"]), phase)
        return k, result

    def again(self, step: str, task: str, phase: str, n: int) -> tuple[int, dict]:
        """The same task asked again with another seed (the seed + 100 n): with the same seed the same conversation can
        give the same empty answer."""
        seed = self.llm.seed
        self.llm.seed = seed + 100 * n
        try:
            return self.encode(step, task, phase)
        finally:
            self.llm.seed = seed

    def encode(self, step: str, text: str, phase: str) -> tuple[int, dict]:
        """One step that writes an encoding: saved (encodings/), then run on the instances (runs/)."""
        answer, path = self.step(step, text)
        code = extract_code(answer) if "```" in answer else ""
        info = {"step": step, "phase": phase, "strategy": tag(strip_think(answer), "strategy"), "conversation": path,
                "templates": applied_templates(code)}
        k = self.folder.add_encoding(code or f"% {NO_CODE}", info)
        self.folder.event("encoding", f"encoding {k} ({phase}): {info['strategy'] or '-'}", encoding=k, phase=phase)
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

    def implement(self, subtask: Subtask, llm: LLM) -> bool:
        """A subtask implemented as a template, on its tests: True when they pass. clingo errors and checks are fixed
        (ERROR_FIXES in a row), failing tests are attempts (MAX_ATTEMPTS)."""
        subtask.tests = self.tests_of(subtask, llm)
        self.folder.event("subtask", f"{subtask.id}: implementing ({subtask.goal})", subtask=subtask.id, status="running")
        last, problems, errors, attempts = "", "", 0, 0
        while True:
            answer, _ = self.step(f"implement_{subtask.id}", self.implement_text(subtask, last, problems), llm)
            strategy = tag(strip_think(answer), "strategy") or "-"
            found = self.checked(subtask, extract_code(answer) if "```" in answer else "")
            last = subtask.applied
            if found:  # it does not run or breaks its interface: fixed, not an attempt
                errors += 1
                problems = "It cannot be used:\n" + "\n".join(f"- {e}" for e in found)
                if errors > ERROR_FIXES:
                    self.folder.add_failure(f"{strategy} -> it cannot be used: {found[0][:300]}", "subtask", None, subtask.id)
                    return self.done(subtask, False)
                continue
            errors, failure = 0, run_test(subtask)
            self.folder.save_template(subtask, template_text(subtask), self.report(subtask, strategy, failure))
            if not failure:
                return self.done(subtask, True)
            attempts += 1
            self.folder.add_failure(f"{strategy} -> its tests fail: {failure[:600]}", "subtask", None, subtask.id)
            if attempts >= MAX_ATTEMPTS:
                return self.done(subtask, False)
            problems = f"Its tests fail: {failure}"

    def implement_text(self, subtask: Subtask, last: str, problems: str) -> str:
        """The task of implementing a subtask: its interface, library templates, tests, attempts and last code."""
        library = {"library": bool(subtask.templates), "names": ", ".join(subtask.templates)}
        tests = "\n".join(f"- {test_text(t)}" for t in runnable_tests(subtask)[0] or subtask.tests) or "(none)"
        return prompt("agent", "implement", id=subtask.id, goal=subtask.goal, description=subtask.description,
                      inputs=", ".join(subtask.inputs) or "none", outputs=", ".join(subtask.outputs) or "none (a constraint)",
                      tests=tests, attempts=self.folder.attempts_text("subtask", subtask.id),
                      implement_last=bool(last or problems), source=last or "(no code)", problems=problems, **library)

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
        library = [t for t in self.library if t.name in subtask.templates]
        if len(subtask.templates) == 1 and library and library[0].tests:
            subtask.tests = library[0].tests
        else:
            self.folder.event("step", f"{subtask.id}: the template test generator writes its tests", subtask=subtask.id)
            subtask.tests, conversation = generate(llm.ask, subtask, llm)
            self.folder.save_conversation(f"tests_{subtask.id}", conversation)
        self.folder.save_tests(subtask)
        return subtask.tests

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
            k, result = self.written("final", lambda: self.final_text(), "final")
            if result["status"] == "correct":
                return k
            blamed = self.blame(k, result)
            self.failed(k, result, "final", blamed)
            if len(self.folder.failures("final")) >= MAX_ATTEMPTS:
                return self.kept(k)
            subtask = next((s for s in decomposition.subtasks if s.id == blamed), None)
            if subtask:
                self.implement(subtask, self.llm)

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
        """The task of the final encoding: the templates there are (only those: a subtask whose template could not be
        written has none), the direct encoding that failed, the attempts, the last final encoding."""
        return prompt("agent", "final", templates=", ".join(self.folder.templates()) or "none", attempts=self.folder.attempts_text("final"),
                      **self.direct_fields(), **self.last_fields("final"))

    def blame(self, k: int, result: dict) -> str | None:
        """The subtask that makes final encoding k fail: from the statistics when the run is too large or too slow and
        one subtask makes most of the ground rules, else the one the agent names; None for the encoding's own rules."""
        applied = [n.removeprefix("tiger/") for n in applied_templates(self.folder.encoding(k)) if n.startswith("tiger/")]
        if not applied:
            return None
        if heavy := heaviest(result, applied):
            self.folder.event("decision", f"encoding {k}: its failure is put on {heavy}, which makes most of the ground rules")
            return heavy
        schema = {"type": "object", "properties": {"subtask": {"type": "string", "enum": applied + ["none"]}}, "required": ["subtask"]}
        text = prompt("agent", "blame", path=f"encodings/encoding_{k}.lp", report=runner.report(result), source=self.folder.encoding(k),
                      applied=", ".join(applied))
        found = (self.decide("blame", text, 'Answer now in JSON: {"subtask": "S..."} or {"subtask": "none"}.', schema) or {}).get("subtask")
        self.folder.event("decision", f"encoding {k}: the agent puts its failure on {found or 'none'}")
        return found if found in applied else None

    # ---------------------------------------------------------------- the conversations

    def step(self, name: str, task: str, llm: LLM | None = None) -> tuple[str, str]:
        """One step: a new conversation (the folder's files, then the task) with the tools; the final answer and the
        path of the saved conversation."""
        answer, messages = self.talk(name, task, llm or self.llm)
        return answer, self.folder.save_conversation(name, messages)

    def talk(self, name: str, task: str, llm: LLM) -> tuple[str, list[dict]]:
        """The conversation of a step, until the LLM answers without tool calls."""
        self.folder.event("step", f"{name}: started")
        tools = Tools(self.folder, llm, self.library)
        text = f"The files of the problem folder (your memory):\n{self.folder.listing()}\n\n{task}"
        messages = [{"role": "system", "content": prompt("agent")}, {"role": "user", "content": text}]

        done: dict[str, str] = {}  # the calls since the last echo, and their results: a call made again is not run

        async def use(tool: str, args: dict) -> str:
            key = f"{tool} {json.dumps(args, sort_keys=True)}"
            if key in done and tool != "next_block":  # next_block gives another block at each call
                result = SAME
            elif tool == "think":
                result = await asyncio.to_thread(self.think, llm, messages, str(args.get("question") or ""))
            else:
                result = await asyncio.to_thread(tools, tool, args)
            if tool == "echo":
                done.clear()  # a file changed: the same call may give another result
            elif result != SAME:
                done[key] = result[0] if isinstance(result, tuple) else result
            text = result[0] if isinstance(result, tuple) else result
            self.folder.event("tool", f"{tool} {json.dumps(args, ensure_ascii=False)[:300]}", tool=tool, result=text[:500], echo=False)
            return result
        answer = asyncio.run(turns(llm, use, messages, tools.specs(), LAST, EMPTY, think="false"))
        self.folder.event("step", f"{name}: answered ({len(answer)} characters)")
        return answer, messages

    def think(self, llm: LLM, messages: list[dict], question: str) -> tuple[str, dict]:
        """The think tool: the conversation so far (up to the call of think) and the question, in a call with reasoning
        and without tools; its answer, the conclusions (the end of its reasoning when it gave none), is the result of
        the tool. The reasoning is kept on the result in the saved conversation (the page shows it), never sent again."""
        call = max(i for i, m in enumerate(messages) if m.get("role") == "assistant" and m.get("tool_calls"))
        asked = messages[:call] + [{"role": "user", "content": prompt("agent", "think", question=question)}]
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
        of the schema (structured output); None when it cannot be read."""
        _, messages = self.talk(name, task, self.llm)
        messages.append({"role": "user", "content": question})
        message = self.llm.chat(messages, [], think="false", schema=schema)
        messages.append(message)
        self.folder.save_conversation(name, messages)
        try:
            found = json.loads(strip_think(message.get("content") or "").strip().strip("`").removeprefix("json"))
        except json.JSONDecodeError:
            return None
        return found if isinstance(found, dict) else None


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
