"""python agent.py FOLDER: tigerASP v4, the agent on the folder of a problem (problem.md, instances/), up to a final
encoding. Every message of the LLM is one JSON object under a schema the server enforces as a grammar (the classes
below): the call of a tool or the answer, each with "next_step", the step the model wants next. The code runs the call
(execute); the next step is the one the model proposed, corrected by the code when a run says otherwise (corrected);
decide gives the model what to do in that step: its task and its procedure, written in its message.

The steps of a piece of code (the direct encoding, a subtask, the final encoding):
    ANALYZE    read the folder: commands only (no think), next_step ANALYZE to stay, PLAN to move on (the model decides;
               after TOOL_CALLS calls the code moves it)
    PLAN       answer the plan: PLANS plans go on from the one analysis, each with its seed and each different from
               the one before it, and a vote chooses the best, which the code writes in notes/<where>.md; the history
               is then reset to the plan, and never back to ANALYZE
    WRITE      write the code (write-encoding; apply-templates for the final encoding)
    FIX        a clingo error (fix-clingo-errors, apply-templates): not an attempt (ERROR_FIXES in a row at most)
    DEBUG      wrong results (debug-wrong-results): an attempt
    GROUND     too large or too slow (reduce-grounding): an attempt
    DECOMPOSE  the decomposition (core/decomposition.py): the subtasks as tested templates, then the final encoding
               (the plan of the final encoding is the decomposition: it starts in WRITE)
    DONE       right
    STOP       out of attempts: the best encoding is kept
Two levels, both written as tables below (MOVES, AFTER_RUN). In a conversation, a tool call whose next_step is another
step it may name (MOVES) moves the conversation to it. An answer ends the conversation: its code runs, and the run
moves the piece of code on the state machine (core/fsm.py): a code that does not run goes to FIX, a right one to DONE,
a wrong one (an attempt) to DEBUG or GROUND; after DIRECT_ATTEMPTS failed attempts the direct encoding goes to
DECOMPOSE. FIX, DEBUG and GROUND start a new conversation from the folder, each with a seed of its own (the seed + the
number of the code's earlier conversations). The round ends with the best encoding: the one right on the most
instances (keep_best).

Everything configurable is an environment variable (the LLM: core/llm.py).
"""

# ---------------------------------------------------------------- imports

import json
import re
import sys
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path
from typing import Literal, get_args

from pydantic import BaseModel, Field, ValidationError

from functools import partial

from core import decomposition
from core.fsm import FSM, State
from support import progress, runner
from core.asp import run_limited, shorten, strip_think
from core.folder import FRAMEWORK, INPUTS, Folder
from core.library import load_library
from core.llm import LLM, ROOT, env, prompt
from core.template_search import DESCRIPTION as SEARCH, Search
from core.templater import applied_templates, expand, located, unwrapped
from core.vote import VOTES, choose
from support.workers import Workers

TOOL_CALLS = int(env("TOOL_CALLS", "12"))  # tool calls in one step (ANALYZE, PLAN, ...); then it moves on, or only the answer can be written
MAX_ATTEMPTS = int(env("MAX_ATTEMPTS", "5"))  # attempts (runs with wrong results) of a subtask and of the final encoding
DIRECT_ATTEMPTS = int(env("DIRECT_ATTEMPTS", "3"))  # attempts of the direct encoding, then DECOMPOSE (v3m: 4 runs spent 3.5 h on 5)
ERROR_FIXES = int(env("ERROR_FIXES", "3"))  # fixes of clingo errors in a row; then the code counts as an attempt
RESULT_CHARS = int(env("RESULT_CHARS", "6000"))  # a tool result longer than this is cut (not cat's)
CAT_CHARS = int(env("CAT_CHARS", "20000"))  # cat gives a file whole up to this; the rest is read with grep
TOOL_GROUND = int(env("TOOL_GROUND", "30"))  # seconds of grounding of a run of the tools
TOOL_SOLVE = int(env("TOOL_SOLVE", "30"))  # seconds of solving of a run of the tools
MAX_CHARS = int(env("MAX_CHARS", "2048"))  # the most characters of a text field of a message (the schema's maxLength)
PLANS = int(env("PLANS", "3"))  # plans written from one analysis, each with its seed; a vote chooses the best
MODELS, ATOMS = 3, 80  # answer sets shown by the tool clingo, atoms shown of each
LIBRARY = ROOT / "core" / "library" / "templates.yaml"
WORK = ("ANALYZE", "PLAN", "WRITE", "FIX", "DEBUG", "GROUND")  # the steps a tool call can move to (steps: which, where)
CODE = ("WRITE", "FIX", "DEBUG", "GROUND")  # the steps that write code

# The moves. In a conversation: the steps a message may name, from the step it is in (steps). DEBUG and GROUND only
# once the code has a failed attempt: before, there is nothing wrong to debug (on 2026-12-09 gemma4 moved
# WRITE -> DEBUG -> WRITE -> DEBUG on ball_sort without writing an encoding).
MOVES = {"ANALYZE": ("ANALYZE", "PLAN"),
         "PLAN": ("PLAN",),  # its answer ends it, and never back to ANALYZE
         "CODE": ("WRITE", "FIX", "DONE"),
         "CODE AFTER A FAILURE": ("WRITE", "FIX", "DEBUG", "GROUND", "DONE")}
# After the run of the code of a step (the state machine, core/fsm.py): another step on the code, or an end.
AFTER_RUN = CODE + ("DONE", "DECOMPOSE", "STOP")
ENDS = ("DONE", "DECOMPOSE", "STOP")  # right; decomposed (the direct encoding); out of attempts
ACT = {"WRITE": "Write the code now, following your analysis",  # what each step asks, before its procedure
       "FIX": "Fix the error, changing only what it needs",
       "DEBUG": "Find the rule at fault and fix it: the code must be right on every case",
       "GROUND": "Make its grounding smaller, and fix what is wrong: it must be right, and in time, on every case"}
ENCODING = {"it": "your encoding", "whole": "the whole encoding"}  # the answer of a step that writes an encoding
LAST = 'You reached the limit of tool calls: answer now, with "tool": "answer", with what you have.'
UNREAD = "Your message could not be read as one JSON object (it was cut): nothing ran. Write it again, shorter."
NO_CODE = "your answer has no code"
SAME = ("Not run: you made this same call before (and no file changed since), so its result is the same as above. "
        "Change the code or the arguments, or answer.")
ADAPT = ("\n\nA template whose predicates have other arguments than yours (a pair (R,C) where you have R,C, a size where "
         "you have another number) still applies: rename its predicates to predicates of your own and write rules around "
         "the application that convert, before it (given((R,C),V) :- clue(R,C,V).) and after it (out(R,C,V) :- "
         "cell((R,C),V).). Try it with clingo before you write the code it already has.")
INSTANCE = "the name of an instance (e.g. c1 for instances/c1.lp), or empty for none"

# ---------------------------------------------------------------- the tool calls

Step = Literal["ANALYZE", "PLAN", "WRITE", "FIX", "DEBUG", "GROUND", "DONE"]


class Call(BaseModel):
    """A message of the LLM: a tool, its arguments, and the step after it."""
    tool: str
    next_step: Step = Field(description="the step after this message: the one you are in, or the one to move to")


class Ls(Call):
    """List the files of the problem folder, with their size."""
    tool: Literal["ls"]
    path: str = Field("", description="a folder in it (default: all)")


class Cat(Call):
    tool: Literal["cat"]
    path: str = Field(description="its path in the folder")


Cat.__doc__ = f"Read a whole file of the problem folder (a file longer than {CAT_CHARS} characters is cut: read the rest with grep)."


class Grep(Call):
    """Search the files of the folder for a regular expression; the matching lines."""
    tool: Literal["grep"]
    pattern: str = Field(description="a Python regular expression")
    path: str = Field("", description="a file or folder in it (default: all)")


class Echo(Call):
    """Write a file in the folder (created or replaced): notes, facts to try. Never problem.md, instances/ or a file of
    the framework (encodings/, runs/, subtasks/, templates/, votes/, failures.json, analysis.json)."""
    tool: Literal["echo"]
    path: str = Field(description="its path in the folder")
    text: str = Field(description="the whole content")


class Time(Call):
    """Measure a run of an encoding file on an instance: seconds of grounding and of solving, ground rules."""
    tool: Literal["time"]
    path: str = Field(description="the encoding file, e.g. encodings/encoding_2.lp")
    instance: str = Field("", description=INSTANCE)


class Clingo(Call):
    """Run ASP code with clingo on an instance (templates applied with __apply_template__ are expanded by dumbo-asp
    first): status, answer sets, errors, seconds, ground rules."""
    tool: Literal["clingo"]
    code: str = Field("", description="the ASP code")
    path: str = Field("", description="or a file of the folder with the code")
    instance: str = Field("", description=INSTANCE)


class SearchTemplates(Call):
    tool: Literal["search_templates"]
    keywords: str = Field(description="keywords of the piece you need, comma separated")


SearchTemplates.__doc__ = SEARCH


class Think(Call):
    """Reason step by step on a question, with all the time you need: your answers are written without reasoning, so
    call this when something needs thought (the choice of a strategy, why an encoding fails, a hard rule). The result
    is your conclusions; your reasoning itself is not kept. Before you call it again, read the result of your last
    think: it may already hold the whole solution."""
    tool: Literal["think"]
    question: str = Field(description="what to reason about")


class Answer(Call):
    """Your answer, which ends the step."""
    tool: Literal["answer"]


class Planned(Answer):
    """Your answer, which ends the step: the plan."""
    plan: str = Field(description="your plan, in the sections the task asks for")


class Code(Answer):
    """Your answer, which ends the step: the code."""
    strategy: str = Field(description="what the code does, in one line")
    code: str = Field(description="the whole code, as clingo reads it (without ``` marks)")


class Test(BaseModel):
    """A test of a subtask: facts of its In and every answer set on its Visible."""
    case: str
    facts: str
    answers: list[str]


TOOLS = [Ls, Cat, Grep, Echo, Time, Clingo, SearchTemplates, Think]
ANALYZE_TOOLS = [t for t in TOOLS if t is not Think]  # ANALYZE reads, without reasoning: on 2026-12-09 (v3h) both
# models called think in ANALYZE and worked out the whole encoding in it, cut at MAX_TOKENS, before any plan


def name_of(call: type[Call]) -> str:
    """The name of a tool (the constant of its "tool")."""
    return get_args(call.model_fields["tool"].annotation)[0]


def schema_of(classes: list[type[Call]], steps: tuple[str, ...] | None = None) -> dict:
    """The JSON schema of a message: one of the classes (anyOf), each an object with its "tool" constant; its
    "next_step" one of the steps (all when None); every text field at most MAX_CHARS characters (a grammar cuts a
    message that would run on, and closes it)."""
    def limited(node):
        if isinstance(node, dict):
            node = {k: limited(v) for k, v in node.items()}
            if node.get("type") == "string" and "const" not in node and "enum" not in node:
                node["maxLength"] = MAX_CHARS
            return node
        return [limited(v) for v in node] if isinstance(node, list) else node
    schemas = [limited(inlined(c.model_json_schema())) for c in classes]
    if steps:
        for schema in schemas:
            schema["properties"]["next_step"]["enum"] = list(steps)
    return {"anyOf": schemas}


def inlined(schema: dict) -> dict:
    """A schema with its $defs written in place of their $ref (the grammar of the server needs no references)."""
    defs = schema.pop("$defs", {})

    def filled(node):
        if isinstance(node, dict):
            return filled(defs[node["$ref"].rsplit("/", 1)[-1]]) if "$ref" in node else {k: filled(v) for k, v in node.items()}
        return [filled(v) for v in node] if isinstance(node, list) else node
    return filled(schema)


def read(text: str, classes: list[type[Call]]) -> Call | None:
    """The call of a message; None when it is not one JSON object of the classes (a message cut by the timeout)."""
    try:
        found = json.loads(strip_think(text).strip().strip("`").removeprefix("json"))
    except json.JSONDecodeError:
        return None
    by_name = {name_of(c): c for c in classes}
    try:
        return by_name[found["tool"]].model_validate(found)
    except (KeyError, TypeError, ValidationError):
        return None


def listed(classes: list[type[Call]]) -> str:
    """The tools as the system prompt lists them: name, description, arguments."""
    lines = []
    for c in classes:
        arguments = [f'"{n}"{"" if f.is_required() else " (optional)"}: {f.description}' for n, f in c.model_fields.items()
                     if n not in ("tool", "next_step")]
        lines.append(f"- {name_of(c)}: {' '.join((c.__doc__ or '').split())} Arguments: {', '.join(arguments) or 'none'}.")
    return "\n".join(lines)


# ---------------------------------------------------------------- the agent


@dataclass
class Agent:
    """The agent on one folder: its LLM, the workers for the subtasks, the votes of a decision; the clingo errors in a
    row, per piece of code."""

    folder: Folder
    llm: LLM
    workers: Workers = field(default_factory=Workers)
    votes: int = VOTES
    errors: dict = field(default_factory=dict)
    since: dict = field(default_factory=dict)  # per piece of code, the failures before its last plan (not shown)

    @cached_property
    def library(self) -> list:
        """The templates of the library (search_templates, and the tests of a library template)."""
        return load_library(LIBRARY)

    @cached_property
    def search(self) -> Search:
        return Search(self.library, self.llm)

    # ------------------------------------------------------------ the commands (run.py)

    def solve(self) -> int | None:
        """A whole round, up to a final encoding (also wrong): its number (None when there is none)."""
        self.folder.event("command", "solve")
        return self.direct()

    def decompose(self):
        """Only the decomposition of problem.md (subtasks/)."""
        return decomposition.decompose(self)

    def code(self) -> int | None:
        """The final encoding, once (its clingo errors fixed): from the decomposition when there is one, else direct."""
        if self.folder.decomposition() is None:
            return self.once("direct")
        decomposition.implement_chosen(self, self.folder.decomposition(), only_missing=True)
        return self.once("final")

    def run(self, k: int | None = None) -> dict:
        """Run encoding k (default the last one) on the instances."""
        found = self.folder.encodings()
        if not found:
            raise ValueError("there is no encoding yet")
        k = k or found[-1]
        if k not in found:
            raise ValueError(f"there is no encoding {k} (encodings 1..{found[-1]})")
        return runner.run_encoding(self.folder, k)

    # ------------------------------------------------------------ the main loop: the steps on the code (state machine)

    def direct(self) -> int | None:
        """The direct encoding: PLAN (ANALYZE, PLANS plans, the vote on the best; skipped when it has a plan), then the
        steps on its code until it is right (DONE) or DIRECT_ATTEMPTS attempts failed (DECOMPOSE)."""
        def plan() -> str:
            self.planned("direct", self.subject("direct", "ANALYZE"))
            return self.start_state("direct")

        def attempted(k: int, result: dict) -> str | None:
            self.failed(k, result, "direct")
            if len(self.folder.failures("direct")) < DIRECT_ATTEMPTS:
                return None
            self.folder.event("decision", f"{DIRECT_ATTEMPTS} attempts failed: decompose")
            return "DECOMPOSE"

        end, k = self.coding("direct", attempted, None if self.plan("direct") else plan)
        return decomposition.decomposed(self) if end == "DECOMPOSE" else k

    def once(self, where: str) -> int | None:
        """An encoding of where (direct, final) written once, from its plan (made first when there is none, without
        a vote): until it runs, right or wrong."""
        if not self.plan(where):
            self.planned(where, self.subject(where, "ANALYZE"))
        return self.coding(where, lambda k, result: "STOP")[1]

    def coding(self, where: str, attempted, plan=None) -> tuple[str, int | None]:
        """The steps on a piece of code (direct, final) on the state machine: from PLAN when plan is given (it plans
        and names the first step), else from the step after its last run. Each step writes the code and runs it
        (encoded), and moves where the run says (corrected, AFTER_RUN); after a failed attempt, where attempted(k,
        result) says (None: where the run says). The end it stops in (ENDS) and the last encoding."""
        last = None

        def step(state: str) -> str:
            nonlocal last
            last, result, proposed = self.encoded(where, state)
            following, attempt = self.corrected(where, proposed, last, result)
            return (attempted(last, result) or following) if attempt else following

        fsm = FSM().add_states([State(s, partial(step, s), AFTER_RUN) for s in CODE] + [State(e) for e in ENDS])
        if plan:
            fsm.add_state(State("PLAN", plan, CODE))
        end = fsm.run("PLAN" if plan else self.start_state(where))
        if end != "STOP":
            self.state(where, end)
        return end, last

    def encoded(self, where: str, state: str) -> tuple[int | None, dict | None, str]:
        """One step on an encoding (direct, final): the conversation, then the code of its answer saved (encodings/)
        and run on the instances (runs/); a final encoding starts with the wiring of the decomposition
        (core/decomposition.py wired), and one whose own rules define again what the wiring defines is not run: it
        is an error to fix (redefined). The encoding, its run and the step the model proposed. Each conversation
        has a seed of its own, the seed + the number of the encodings of where written before (an answer without
        code is one too): every fix, and an answer asked again, is sampled anew."""
        with seeded(self.llm, len(self.written(where))):
            answer, state, path = self.step(where, state, self.subject(where, state), Code)
        code = answer.code.strip() if answer else ""
        clash = decomposition.redefined(self, code) if where == "final" and code else ""
        code = decomposition.wired(self, code) if where == "final" else code  # the decomposer's wiring at its head
        wrote = state
        info = {"step": ("code" if where == "direct" else "final") + ("_error" if wrote == "FIX" else ""), "phase": where,
                "state": wrote, "strategy": answer.strategy if answer else "", "conversation": path, "templates": applied_templates(code)}
        k = self.folder.add_encoding(code or f"% {NO_CODE}", info)
        self.folder.event("encoding", f"encoding {k} ({where}, {wrote}): {info['strategy'] or '-'}", encoding=k, phase=where, state=wrote)
        if code and not clash:
            with self.llm.tagged(where=where, state=wrote), self.llm.timed("run"):
                result = runner.run_encoding(self.folder, k)
        else:
            result = {"encoding": k, "status": "error", "error": clash or NO_CODE, "instances": {}, "by_origin": {}}
            self.folder.save_run(k, result)
        self.keep_best(k, result)
        return k, result, answer.next_step if answer else state

    def keep_best(self, k: int, result: dict) -> None:
        """The round ends with the best encoding: k is kept when it is right on as many instances as the one kept, or
        more (on 2026-12-10, v3p, buttons_and_scissors ended with its last final encoding, 0 of 3 right, after a direct
        one with 2 of 3: 0/10 on the benchmark)."""
        kept = self.folder.kept()
        if kept is None or kept == k or runner.right(result) >= runner.right(self.folder.run(kept)):
            self.folder.keep(k)

    def corrected(self, where: str, proposed: str, k: int | None, result: dict | None) -> tuple[str, bool]:
        """The step after an answer: the one the model proposed, corrected by the run of its code; and whether the run
        is a failed attempt. Right: DONE. A clingo error: FIX (an answer without code: WRITE), ERROR_FIXES times in a
        row, then an attempt. Wrong results: an attempt, DEBUG (GROUND when an instance is too large or too slow)."""
        if result is None:
            return proposed, False
        if result["status"] == "correct":
            self.errors[where] = 0
            return "DONE", False
        if result["status"] == "error" and self.errors.get(where, 0) < ERROR_FIXES:
            self.errors[where] = self.errors.get(where, 0) + 1
            no_code = result["error"] == NO_CODE
            self.folder.event("error", f"encoding {k} " + ("has no code: written again" if no_code else "does not run: fixed") +
                              " (not an attempt)", encoding=k)
            return ("WRITE" if no_code else "FIX"), False
        self.errors[where] = 0
        return state_of(run_procedures(result), "WRITE"), True

    def start_state(self, where: str) -> str:
        """The step the code of a piece starts in, after its plan: DEBUG or GROUND after a wrong run, else WRITE."""
        return state_of(run_procedures(self.last_run(where)), "WRITE")

    def planned(self, where: str, subject: str, llm: LLM | None = None) -> str:
        """ANALYZE once, then PLANS plans: the model reads what it needs (the history fills with it) and moves to PLAN;
        from there each plan goes on in a conversation of its own (<where>_plan_<n>), with the seed + n - 1; each plan
        after the first is given the plan before it and asked for a different one (plan_other): on 2026-12-09, with the
        seed alone, under the JSON grammar two of the three plans came out the same in every run, and all three once.
        An answer without a plan does not count: another seed is asked, PLANS + ERROR_FIXES
        conversations at most. With more than one plan a vote chooses the best (best_plan). The plan is written in
        notes/<where>.md: from then on every step on that code starts from it, with a new history. The failures shown
        from then on are those after this plan."""
        llm = llm or self.llm
        history, plans, n = self.analyzed(where, subject, llm), [], 0
        while len(plans) < PLANS and n < PLANS + ERROR_FIXES:
            n += 1
            if n > 1:  # the first plan goes on in the PLAN the analysis moved to
                self.state(where, "PLAN", f"plan {n}")
            messages = list(history)
            if plans:  # the plan before, and a different one asked
                messages.append({"role": "user", "content": prompt("agent", "plan_other", previous=plans[-1])})
            with seeded(llm, n - 1):
                answer, _ = self.converse(where, "PLAN", messages, Planned, llm)
            self.folder.save_conversation(f"{where}_plan_{n}", messages)
            if answer and answer.plan.strip():
                plans.append(answer.plan.strip())
            else:
                self.folder.event("error", f"{where}: plan {n} has no plan: another one is asked")
        plan = self.best_plan(where, subject, plans, llm) if len(plans) > 1 else (plans or [""])[0]
        if plan:
            self.folder.write(notes_of(where), plan)
        self.since[where] = len(self.failures_of(where))
        self.folder.event("step", f"{where}: " + (f"the plan is written in {notes_of(where)}" if plan else "no plan"))
        return plan

    def analyzed(self, where: str, subject: str, llm: LLM) -> list[dict]:
        """ANALYZE: the conversation, up to the message that asks the plan (the model moved to PLAN, or the code after
        TOOL_CALLS calls)."""
        self.state(where, "ANALYZE")
        messages = self.opening(where, "ANALYZE", subject, None, None)
        self.converse(where, "ANALYZE", messages, Planned, llm, until="PLAN")
        return messages

    def best_plan(self, where: str, subject: str, plans: list[str], llm: LLM) -> str:
        """The vote among the plans of a piece of code: the task (problem.md for the direct encoding) and the plans,
        numbered; the plan with the most votes (the first of them on a tie)."""
        task = self.folder.problem() if where == "direct" else subject
        shown = "\n\n".join(f"### Plan {i}\n{p}" for i, p in enumerate(plans, 1))
        question = prompt("agent", "vote_best_plan", task=task, count=str(len(plans)), plans=shown)
        with llm.tagged(where=where, state="VOTE"):
            found = choose(llm, self.system(), question, "best", len(plans), self.votes)
        n = self.folder.add_vote(found | {"after": "plans", "where": where, "plans": plans})
        self.folder.event("vote", f"vote {n}: {where}, plan {found['decision']} of {len(plans)} ({found['answers']})")
        return plans[found["decision"] - 1]

    def failed(self, k: int, result: dict, phase: str, subtask: str | None = None) -> None:
        """Record encoding k (wrong results, or clingo errors left) as a failed attempt."""
        strategy = self.folder.encoding_info(k).get("strategy") or "-"
        self.folder.add_failure(f"encoding {k}, {strategy} -> {runner.summary(result)}", phase, k, subtask)

    def state(self, where: str, state: str, why: str = "") -> None:
        """A step of a piece of code: an event (the page shows it)."""
        self.folder.event("state", f"{where}: {state}" + (f" ({why})" if why else ""), state=state, where=where)

    # ------------------------------------------------------------ what the model does in a step

    def subject(self, where: str, state: str) -> str:
        """What a step on an encoding is about: the error of the last one (FIX), with the earlier encodings that had
        the same error at the same line (repeated), else the task of the direct or of the final encoding."""
        if state == "FIX" and (run := self.last_run(where)):
            k = run["encoding"]
            code = self.folder.encoding(k)
            earlier = self.same_error(where, run)
            return prompt("agent", "error", path=f"encodings/encoding_{k}.lp", clingo_error=run["error"],
                          from_template=bool(run.get("templates")), names=", ".join(run.get("templates", [])),
                          repeated=bool(earlier), count=str(len(earlier)),
                          earlier=", ".join(f"encodings/encoding_{e}.lp" for e in earlier[-3:]),
                          lines="\n".join(error_lines(run["error"], code)) or "(the error names no line)")
        return self.code_text(state) if where == "direct" else decomposition.final_text(self)

    def decide(self, where: str, state: str, procedures: list[str] | None = None, answer: dict | None = None) -> str:
        """What the model does in a step: ANALYZE, read and move to PLAN; PLAN, the plan to answer, in sections; the
        other steps, what they ask and their procedure, written in the message of the step (procedures, else those
        of the step: of the last run for FIX, DEBUG and GROUND). answer: the fields of the answer of a subtask
        (answer_wrong_test, answer_tests)."""
        if state == "ANALYZE":
            return prompt("agent", "state_analyze")
        if state == "PLAN":
            return prompt("agent", "state_plan", notes=notes_of(where))
        names = procedures if procedures is not None else self.procedures_of(where, state)
        procedure = {"procedure": bool(names), "text": procedure_text(names)}
        return prompt("agent", "state", act=ACT[state], **procedure, **(answer or ENCODING))

    def procedures_of(self, where: str, state: str) -> list[str]:
        """The procedures of a step (core/prompts/agent/step_<name>.md): WRITE write (templates for the final
        encoding); FIX those of the error of the last run; DEBUG and GROUND those of the last run."""
        if state == "WRITE":
            return ["templates" if where == "final" else "write"]
        run = self.last_run(where) or {}
        if state == "FIX":
            return error_procedures(run) if run.get("status") == "error" else ["fix"]
        return run_procedures(run) or (["ground"] if state == "GROUND" else ["debug"])

    def code_text(self, state: str) -> str:
        """The task of the direct encoding: the attempts done, the last encoding when it ran with wrong results; ANALYZE
        searches the library, the later steps are told not to search again what gave nothing (searched)."""
        keywords = self.searched("direct") if state != "ANALYZE" else []
        return prompt("agent", "code", attempts=self.attempts("direct"), search=state == "ANALYZE", searched=bool(keywords),
                      keywords="; ".join(keywords), **self.last_fields("direct"))

    def same_error(self, where: str, run: dict) -> list[int]:
        """The earlier encodings of a phase whose run had the same clingo error as run, at the same lines (error_key).
        On 2026-12-09 (v3k, centered_door) qwen3.8 wrote 18 final encodings in 11 minutes, 10 of them with the same
        unsafe rule, node(X) :- entrance_chips(Ne), X < Ne., each fix starting again as if it were new."""
        key = error_key(run["error"], self.folder.encoding(run["encoding"]))
        found = []
        for k in self.written(where):
            other = self.folder.run(k) if k != run["encoding"] else None
            if other and other.get("status") == "error" and error_key(other.get("error", ""), self.folder.encoding(k)) == key:
                found.append(k)
        return found

    def written(self, where: str) -> list[int]:
        """The encodings of a phase (direct, final)."""
        return [k for k in self.folder.encodings() if self.folder.encoding_info(k).get("phase") == where]

    def last_run(self, where: str) -> dict | None:
        """The run of the last encoding of a phase (None when there is none)."""
        mine = self.written(where)
        return self.folder.run(mine[-1]) if mine else None

    def last_fields(self, where: str) -> dict:
        """The fields of last.md: the last encoding of a phase, when it ran with wrong results (else none)."""
        run = self.last_run(where)
        if not run or run["status"] != "wrong":
            return {"last": False}
        k = run["encoding"]
        return {"last": True, "path": f"encodings/encoding_{k}.lp", "run_path": f"runs/encoding_{k}.json", "report": runner.report(run)}

    def searched(self, where: str) -> list[str]:
        """The keywords of the searches of the library of a phase, when none of its encodings applies a template of the
        library (else none: the search found something)."""
        mine = [self.folder.encoding_info(k) for k in self.folder.encodings()]
        mine = [i for i in mine if i.get("phase") == where]
        if any(t.startswith("@dumbo/") for i in mine for t in i.get("templates", [])):
            return []
        calls = [read(m.get("content") or "", [SearchTemplates]) for i in mine if i.get("conversation")
                 for m in self.folder.read(i["conversation"]) or [] if m.get("role") == "assistant"]
        return list(dict.fromkeys(c.keywords.strip() for c in calls if c and c.keywords.strip()))

    def system(self) -> str:
        """The system prompt, with the tools and their arguments."""
        return prompt("agent", tools=listed(TOOLS), max_chars=MAX_CHARS)

    # ------------------------------------------------------------ the conversation of a step

    def step(self, where: str, state: str | None, subject: str, answer: type[Answer], llm: LLM | None = None,
             procedures: list[str] | None = None, fields: dict | None = None) -> tuple[Answer | None, str | None, str]:
        """One conversation, on a piece of code (where) from a step (None: a decision, with no steps): its opening and
        its turns (converse). The answer (None when there is none), the step it ended in, the path of the saved
        conversation."""
        llm = llm or self.llm
        if state:
            self.state(where, state)
        messages = self.opening(where, state, subject, procedures, fields)
        call, state = self.converse(where, state, messages, answer, llm, fields)
        return call, state, self.folder.save_conversation(where, messages)

    def converse(self, where: str, state: str | None, messages: list[dict], answer: type[Answer], llm: LLM,
                 fields: dict | None = None, until: str | None = None) -> tuple[Answer | None, str | None]:
        """The turns of the LLM on messages (they grow) until it answers, TOOL_CALLS tool calls at most in each step
        (then only the answer can be written); until: the step at which the conversation stops, before its turns (no
        answer). A tool call whose next_step is another step of work it allows (steps) moves the conversation to it
        (decide gives what it asks, with the procedure of that step). In ANALYZE every message is a command (no answer)
        whose next_step is ANALYZE or PLAN: the model stays in ANALYZE as long as it names it, and moves to PLAN when it
        says so (after TOOL_CALLS calls the code moves it); PLAN counts its calls again. In ANALYZE and PLAN the history
        fills with what the model reads; the plan they answer (planned) is the start of every later step on that code,
        with a new history, and the model never goes back to ANALYZE (on 2026-12-09, going back, gemma4 rewrote its
        plan every few minutes and never wrote the code). The answer (None when there is none) and the step it ended in."""
        done: dict[str, str] = {}  # the calls since the last echo: a call made again is not run
        calls = 0
        while True:
            if calls >= TOOL_CALLS and state == "ANALYZE":  # enough reading: the plan
                state, calls = "PLAN", 0
                self.state(where, state, f"{TOOL_CALLS} calls of analysis")
                messages.append({"role": "user", "content": self.decide(where, state)})
                if state == until:
                    return None, state
            last = calls >= TOOL_CALLS
            if last:
                messages.append({"role": "user", "content": LAST})
            classes = ANALYZE_TOOLS if state == "ANALYZE" else ([] if last else TOOLS) + [answer]  # ANALYZE: commands, no think
            with llm.tagged(where=where, state=state or "DECIDE"):  # the usage of the turn (support/stats.py)
                call = self.turn(llm, messages, classes, "last (answer only)" if last else str(calls + 1), self.steps(where, state))
            if isinstance(call, Answer) or (call is None and last):
                return call, state
            calls += 1
            if call is None:
                messages.append({"role": "user", "content": UNREAD})
                continue
            with llm.tagged(where=where, state=state or "DECIDE"):
                result, kept = self.execute(call, llm, messages, done)
            messages.append({"role": "user", "content": f"Result of {call.tool}:\n{result}"} | kept)
            moved = self.moved(where, state, call.next_step)
            if moved != state:  # PLAN counts its calls again; the other moves go on counting
                state, calls = moved, 0 if moved == "PLAN" else calls
                self.state(where, state, "the model moved")
                messages.append({"role": "user", "content": self.decide(where, state, None, fields)})
                if state == until:
                    return None, state

    def opening(self, where: str, state: str | None, subject: str, procedures: list[str] | None, fields: dict | None) -> list[dict]:
        """The history a step starts from: the system prompt and one message with the files of the folder, the subject
        of the step, the plan (notes/<where>.md, when written: it stays until the code is written) and what the step
        asks."""
        plan = self.plan(where) if state and state not in ("ANALYZE", "PLAN") else ""
        text = (f"The files of the problem folder (your memory):\n{self.folder.listing()}\n\n{subject}\n" +
                (prompt("agent", "plan", notes=notes_of(where), written_plan=plan) if plan else "") +
                (self.decide(where, state, procedures, fields) if state else ""))
        return [{"role": "system", "content": self.system()}, {"role": "user", "content": text}]

    def attempts(self, where: str) -> str:
        """The attempts of a piece of code and its failures since its last plan."""
        phase, subtask = (where, None) if where in ("direct", "final") else ("subtask", where)
        return self.folder.attempts_text(phase, subtask, self.since.get(where, 0))

    def failures_of(self, where: str) -> list[dict]:
        return self.folder.failures(where) if where in ("direct", "final") else self.folder.failures("subtask", where)

    def plan(self, where: str) -> str:
        """The plan of a piece of code: its analysis, notes/<where>.md, as the model wrote it; for the final encoding,
        until it writes one, the decomposition, which takes the place of the plan of the direct encoding ("" when
        there is none)."""
        file = self.folder.path / notes_of(where)
        if file.exists():
            return file.read_text(encoding="utf-8").strip()
        found = self.folder.decomposition() if where == "final" else None
        return decomposition.decomposition_text(found) if found else ""

    def steps(self, where: str, state: str | None) -> tuple[str, ...] | None:
        """The steps a message can name in a step (the schema's enum), from MOVES; a decision has none (None)."""
        if state is None:
            return None
        if state in MOVES:
            return MOVES[state]
        return MOVES["CODE AFTER A FAILURE" if state in ("DEBUG", "GROUND") or self.failures_of(where) else "CODE"]

    def moved(self, where: str, state: str | None, proposed: str) -> str | None:
        """The step a tool call moves to: the one the model proposed, when the step allows it (steps) and it is a step
        of work; DONE needs a right run, so a tool call does not move to it. A decision has no steps."""
        if state is None:
            return None
        return proposed if proposed in self.steps(where, state) and proposed in WORK else state

    def turn(self, llm: LLM, messages: list[dict], classes: list[type[Call]], label: str,
             steps: tuple[str, ...] | None = None) -> Call | None:
        """One message of the LLM, under the schema of the classes (its next_step one of the steps), without reasoning:
        its call (None when unreadable)."""
        progress.step("llm", f"turn {label}: waiting for the LLM", status="waiting", turn=label)
        progress.bind()  # the events of the streamed answer (core/llm.py) are of this run
        start, tokens = time.time(), getattr(llm, "tokens", 0)
        message = llm.chat(messages, [], think="false", schema=schema_of(classes, steps))
        messages.append(message)
        call = read(message.get("content") or "", classes)
        progress.step("llm", f"turn {label}: answered ({call.tool if call else 'unreadable'}, next step {call.next_step if call else '-'})",
                      status="answered", turn=label, tokens=getattr(llm, "tokens", 0) - tokens, seconds=progress.since(start))
        return call

    # ------------------------------------------------------------ the execution of a tool call

    def execute(self, call: Call, llm: LLM, messages: list[dict], done: dict) -> tuple[str, dict]:
        """The result of a tool call, and what is kept on it without being sent again (the reasoning of think). A call
        made before, with no file written since, is not run again."""
        args = call.model_dump(exclude={"tool", "next_step"})
        key = f"{call.tool} {json.dumps(args, sort_keys=True)}"
        progress.step("tool", f"{call.tool}: {args.get('code') or args.get('keywords') or json.dumps(args)}", tool=call.tool)
        kept = {}
        if key in done:
            result = SAME
        elif isinstance(call, Think):
            result, kept = self.think(llm, messages[:-1], call.question)
        else:
            with llm.timed("tool", tool=call.tool):
                result = self.tool(call.tool, args)
        if isinstance(call, Echo):
            done.clear()  # a file changed: the same call may give another result
        elif result != SAME:
            done[key] = result
        progress.step("result", f"{call.tool}: {result}", tool=call.tool)
        self.folder.event("tool", f"{call.tool} {json.dumps(args, ensure_ascii=False)[:300]}", tool=call.tool, result=result[:500], echo=False)
        return result, kept

    def tool(self, name: str, args: dict) -> str:
        """The text result of a tool (not think); errors are results too."""
        try:
            text = getattr(self, f"tool_{name}")(**args)
        except (OSError, ValueError, re.error) as e:
            return f"error: {e}"
        return text if len(text) <= RESULT_CHARS or name == "cat" else text[:RESULT_CHARS] + "\n... (cut)"

    def think(self, llm: LLM, before: list[dict], question: str) -> tuple[str, dict]:
        """The think tool: the conversation before the call and the question, in a call with reasoning (THINK) and
        without a schema; the result is its conclusions (the end of its reasoning when it gave none: when MAX_TOKENS
        cut it, the result says so), the reasoning is kept on the result for the page, never sent again. On
        2026-12-09, without a limit, gemma4 repeated the same checks for 48k tokens (30 minutes, then the timeout) and
        qwen3.8 reasoned 92k characters in circles: the limit stops them, and what they reasoned is not lost."""
        asked = before + [{"role": "user", "content": prompt("agent", "think", question=question)}]
        level = getattr(llm, "think", "")
        reply = llm.chat(asked, [], think=level if level in ("false", "low", "medium", "high") else "true")
        conclusions = strip_think(reply.get("content") or "").strip()
        reasoning = reply.get("thinking") or reply.get("reasoning_content") or ""
        if not conclusions:
            head = (f"(your reasoning was cut at {llm.max_tokens} tokens, before its conclusions; its end:)" if getattr(llm, "cut", False)
                    else "(no conclusions written; the end of the reasoning:)")
            conclusions = f"{head}\n...{reasoning[-RESULT_CHARS:]}" if reasoning else "(no answer)"
        cut = conclusions if len(conclusions) <= RESULT_CHARS else conclusions[:RESULT_CHARS] + "\n... (cut)"
        return cut, ({"thinking": reasoning} if reasoning else {})

    def tool_ls(self, path: str = "") -> str:
        lines = self.folder.listing().splitlines()
        return "\n".join(line for line in lines if line.startswith(path.strip("./"))) or f"nothing in {path}"

    def shown(self, file: Path) -> str:
        """A file as cat and grep show it: a template of templates/ without its wrapping, which the framework adds."""
        text = file.read_text(encoding="utf-8", errors="replace")
        in_templates = file.relative_to(self.folder.path).parts[0] == "templates" and file.suffix == ".lp"
        return unwrapped(text) if in_templates else text

    def tool_cat(self, path: str) -> str:
        file = self.folder.inside(path)
        if not file.is_file() or not self.folder.visible(file):
            return f"there is no file {path} (see ls)"
        text = self.shown(file)
        if len(text) <= CAT_CHARS:
            return text
        shown = text[:CAT_CHARS].rpartition("\n")[0] or text[:CAT_CHARS]
        return (f"{shown}\n... (cut: the file has {len(text.splitlines())} lines and {len(text)} characters, these are the "
                f"first {len(shown.splitlines())}; read the rest with grep)")

    def tool_grep(self, pattern: str, path: str = "") -> str:
        found, regex = [], re.compile(pattern)
        root = self.folder.inside(path or ".")
        files = [root] if root.is_file() else sorted(f for f in root.rglob("*") if f.is_file() and self.folder.visible(f))
        for f in files:
            found += [f"{f.relative_to(self.folder.path)}:{n}: {line}" for n, line in enumerate(self.shown(f).splitlines(), 1) if regex.search(line)]
        return "\n".join(found) or "no match"

    def tool_echo(self, path: str, text: str) -> str:
        relative = self.folder.inside(path).relative_to(self.folder.path)
        if relative.parts[0] in INPUTS:
            return f"{path} is an input of the problem: it cannot be written"
        if not self.folder.visible(self.folder.inside(path)) or relative.parts[0] in FRAMEWORK:
            return (f"{path} is written by the framework, it cannot be written: your answer gives the code, and the framework "
                    "saves it; write your own files elsewhere (e.g. notes/)")
        self.folder.write(str(relative), text)
        return f"written {relative} ({len(text)} characters)"

    def tool_time(self, path: str, instance: str = "") -> str:
        code = self.tool_cat(path)
        if code.startswith("there is no file"):
            return code
        result = self.clingo_run(code, instance)
        if isinstance(result, str):
            return result
        times = result.get("times", {})
        return (f"{result['status']}: grounding {times.get('ground', '-')} s, solving {times.get('solve', '-')} s, "
                f"{result.get('rules', 0)} ground rules" + (f"; {located(result['error'], code, self.folder.templates())[0]}" if result["error"] else ""))

    def tool_clingo(self, code: str = "", path: str = "", instance: str = "") -> str:
        code = code or (self.tool_cat(path) if path else "")
        if not code.strip():
            return "give the code, or the path of a file with it"
        result = self.clingo_run(code, instance)
        if isinstance(result, str):
            return result
        lines = [f"status: {result['status']}", f"seconds: {json.dumps(result.get('times', {}))}, ground rules: {result.get('rules', 0)}"]
        lines += [f"error: {located(result['error'], code, self.folder.templates())[0]}"] if result["error"] else []
        lines += [f"clingo says: {m}" for m in result["messages"][:10]]
        lines += [f"answer sets (at most {MODELS}, the optimal ones when it optimizes):\n{shorten(result['answers'][-MODELS:], ATOMS)}"] if result["answers"] else []
        return "\n".join(lines)

    def clingo_run(self, code: str, instance: str) -> dict | str:
        """clingo on code with its templates expanded and the facts of an instance; a text when it cannot run."""
        program, error, _ = expand(code, self.folder.templates())
        if error:
            return error
        facts = ""
        if instance.strip():
            instances = self.folder.instances()
            name = instance.strip().removesuffix(".lp")
            if name not in instances:
                return f"there is no instance {instance} (the instances: {', '.join(instances)})"
            facts = instances[name]
        optimize = "#minimize" in program or "#maximize" in program or ":~" in program
        return run_limited(program + "\n" + facts, models=0 if optimize else MODELS, timeout=TOOL_SOLVE, ground_limit=TOOL_GROUND)

    def tool_search_templates(self, keywords: str) -> str:
        found = self.search(keywords)
        return re.sub(r'^- "', '- "@dumbo/', found, flags=re.M) + ADAPT if found.startswith("- ") else found


# ---------------------------------------------------------------- the procedures of a step


@contextmanager
def seeded(llm: LLM, n: int):
    """The LLM with its seed + n for a while (a conversation), then its seed again."""
    seed = llm.seed
    llm.seed = seed + n
    try:
        yield llm
    finally:
        llm.seed = seed


def procedure_text(names: list[str]) -> str:
    """The procedures of a step, written in its message: core/prompts/agent/step_<name>.md ("" for none)."""
    return "\n\n".join(prompt("agent", f"step_{n}").strip() for n in dict.fromkeys(names))


def error_lines(error: str, code: str) -> list[str]:
    """The lines of the code a clingo error names (line N), as they are written."""
    lines = code.splitlines()
    found = [int(n) for n in re.findall(r"line (\d+)", error)]
    return list(dict.fromkeys(lines[n - 1].strip() for n in found if 0 < n <= len(lines)))


def error_key(error: str, code: str) -> str:
    """A clingo error without its positions, with the lines it names: two encodings with the same key have the same
    error in the same rule, wherever it is."""
    return re.sub(r"line \d+(:\d+(-\d+)?)?", "line", error).strip() + "\n" + "\n".join(error_lines(error, code))


def notes_of(where: str) -> str:
    """The file of the analysis of a piece of code (direct, final, a subtask)."""
    return f"notes/{where}.md"


def state_of(procedures: list[str], otherwise: str) -> str:
    """The step of the procedures of a wrong run: GROUND when a run is too large or too slow, DEBUG when it is wrong
    otherwise, else otherwise."""
    return "GROUND" if "ground" in procedures else "DEBUG" if "debug" in procedures else otherwise


def run_procedures(run: dict | None) -> list[str]:
    """The procedures of an encoding that ran with wrong results: ground when an instance is too large or too slow,
    debug when one is wrong otherwise; none for a run that is right or did not run."""
    if not run or run.get("status") != "wrong":
        return []
    errors = [e for i in run.get("instances", {}).values() for e in i.get("errors", [])]
    slow = [e for e in errors if "takes more than" in e]
    return (["ground"] if slow else []) + (["debug"] if len(slow) < len(errors) else [])


def error_procedures(result: dict) -> list[str]:
    """The procedures of an encoding that does not run: templates for an error of a template call, else fix (and
    templates when the error is in the rules of a template)."""
    error = result.get("error", "")
    if re.search(r"dumbo-asp cannot expand|__apply_template__ calls are not ended|there is no template", error):
        return ["templates"]
    return ["fix"] + (["templates"] if result.get("templates") else [])


# ---------------------------------------------------------------- main


def main() -> None:
    """python agent.py FOLDER: a whole round on the folder (the commands one by one: run.py)."""
    from run import execute, setup, setup_logging, parser_with, COMMON_OPTIONS
    args = parser_with(__doc__, [(("folder",), {"type": Path, "help": "the folder of the problem"})] + COMMON_OPTIONS).parse_args()
    setup_logging(threads=False)
    llm, workers = setup(args)
    found = execute(Folder(args.folder), "solve", llm, workers, args.votes)
    print(json.dumps({k: v for k, v in found.items() if k != "report"}), found.get("report", ""), sep="\n", flush=True)


if __name__ == "__main__":
    sys.exit(main())
