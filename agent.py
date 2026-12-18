"""python agent.py FOLDER: tigerASP v4, the agent on the folder of a problem, up to a final encoding.

Every message of the LLM is one JSON object (the classes below): a tool call or the answer, each with next_step,
the step the model wants next. The steps of a piece of code (direct, a subtask, final):
    ANALYZE    read the folder, commands only; then PLAN
    PLAN       PLANS plans, a vote chooses the best (notes/<where>.md); never back to ANALYZE; for the direct
               encoding a vote on its difficulty: from DECOMPOSE_FROM, DECOMPOSE at once
    WRITE      write the code
    FIX        a clingo error: not an attempt (ERROR_FIXES in a row)
    DEBUG      wrong results: an attempt
    GROUND     too large or too slow: an attempt
    DECOMPOSE  subtasks as tested templates, then the final encoding (core/decomposition.py)
    DONE       right
    STOP       out of attempts: the best encoding is kept
Tables: MOVES (what the model may name in a conversation), AFTER_PLAN and AFTER_RUN (where the state machine of
core/fsm.py goes after the plan and after a run). Settings are environment variables (the LLM's: core/llm.py)."""

# ---------------------------------------------------------------- imports

import json
from collections import Counter
import re
import sys
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path
from typing import Literal, get_args

import httpx
from pydantic import BaseModel, Field, ValidationError

from functools import partial

from core import clingo_rules, decomposition
from core.fsm import FSM, State
from support import progress, runner
from core.asp import run_limited, shorten, strip_think
from core.folder import FRAMEWORK, INPUTS, Folder
from core.library import load_libraries
from core.llm import LLM, ROOT, env, prompt
from core.template_search import DESCRIPTION as SEARCH, PROBLEM, Search, catalogue
from core.templater import applied_templates, expand, located, unwrapped
from core.vote import VOTES, choose
from support.workers import Workers

TOOL_CALLS = int(env("TOOL_CALLS", "12"))  # tool calls in one step; then only the answer
MAX_ATTEMPTS = int(env("MAX_ATTEMPTS", "5"))  # attempts of a subtask and of the final encoding
DIRECT_ATTEMPTS = int(env("DIRECT_ATTEMPTS", "3"))  # attempts of the direct encoding, then DECOMPOSE
ERROR_FIXES = int(env("ERROR_FIXES", "3"))  # clingo-error fixes in a row; then it is an attempt
RESULT_CHARS = int(env("RESULT_CHARS", "6000"))  # a tool result longer than this is cut (not cat's)
CAT_CHARS = int(env("CAT_CHARS", "20000"))  # cat gives a file whole up to this
TOOL_GROUND = int(env("TOOL_GROUND", "30"))  # seconds of grounding of a run of the tools
TOOL_SOLVE = int(env("TOOL_SOLVE", "30"))  # seconds of solving of a run of the tools
PLANS = int(env("PLANS", "3"))  # plans from one analysis; a vote chooses the best
DECOMPOSE_FROM = int(env("DECOMPOSE_FROM", "4"))  # difficulty (1-5) of the direct plan from which it decomposes at once (6: never)
DECOMPOSE = env("DECOMPOSE", "on") != "off"  # "off": never decomposes (no difficulty vote; STOP after DIRECT_ATTEMPTS)
ADAPTIVE = env("ADAPTIVE", "off") == "on"  # "on": every turn may reason (at THINK), as Claude Code's adaptive thinking, without
# MAX_TOKENS; no think tool; ANALYZE and PLAN only read and reason in plain words: a system prompt without ASP, no clingo,
# no templates; ASP (tools, templates, code) comes in the task of a code step
CLINGO_RULES = env("CLINGO_RULES", "on") != "off"  # FIX gets, next to the error, the rules of clingo.md it breaks ("off": none; the whole reminder is in WRITE only)
MODELS, ATOMS = 3, 80  # answer sets shown by the tool clingo, atoms shown of each
LIBRARY = ROOT / "core" / "library" / "templates.yaml"
SUPPLEMENTARY = env("LIBRARY_SUPPLEMENTARY", "on") != "off"  # the supplementary templates (@lib/) too ("off": dumbo-asp's only)
WORK = ("ANALYZE", "PLAN", "WRITE", "FIX", "DEBUG", "GROUND")  # the steps a tool call can move to
CODE = ("WRITE", "FIX", "DEBUG", "GROUND")  # the steps that write code

# The steps a message may name, from the step it is in; DEBUG and GROUND only after a failed attempt.
MOVES = {"ANALYZE": ("ANALYZE", "PLAN"),
         "PLAN": ("PLAN",),  # its answer ends it, and never back to ANALYZE
         "CODE": ("WRITE", "FIX", "DONE"),
         "CODE AFTER A FAILURE": ("WRITE", "FIX", "DEBUG", "GROUND", "DONE")}
# Where the state machine (core/fsm.py) may go after the plan (DECOMPOSE: a hard problem) and after a run.
AFTER_PLAN = CODE + ("DECOMPOSE",)
AFTER_RUN = CODE + ("DONE", "DECOMPOSE", "STOP")
ENDS = ("DONE", "DECOMPOSE", "STOP")  # right; decomposed (the direct encoding); out of attempts
ACT = {"WRITE": "Write the code now, following your plan",  # what each step asks, before its procedure
       "FIX": "Fix the error, changing only what it needs",
       "DEBUG": "Find the rule at fault and fix it: the code must be right on every case",
       "GROUND": "Make its grounding smaller, and fix what is wrong: it must be right, and in time, on every case"}
ENCODING = {"it": "your encoding", "whole": "the whole encoding"}  # the answer of a step that writes an encoding
LAST = 'You reached the limit of tool calls: answer now, with "tool": "answer", with what you have.'
UNREAD = "Your message could not be read as one JSON object (it was cut): nothing ran. Write it again, shorter."
NO_CODE = "your answer has no code"
ADAPT = ("\n\nA template whose predicates have other arguments than yours (a pair (R,C) where you have R,C, a size where "
         "you have another number) still applies: rename its predicates to predicates of your own and write rules around "
         "the application that convert, before it (given((R,C),V) :- clue(R,C,V).) and after it (out(R,C,V) :- "
         "cell((R,C),V).). Try it with clingo before you write the code it already has.")
APPLY = ("\n\nA template is applied, not read: __apply_template__ with its name as above and the renaming of its "
         "predicates onto yours does what it says; its code is not needed (cat and grep do not read it).")
FOUND = re.compile(r'^- "([^"]+)":', re.M)  # the name of a template in a result of search_templates
PLAN_TEMPLATES = int(env("PLAN_TEMPLATES", "8"))  # templates closest to the problem (or subtask) shown in PLAN, besides those its searches found
FILES = {  # what each kind of file of the folder holds, said in the list of the files at the start of a step
    "problem.md": "the problem",
    "instances": "the instances, <name>.lp (facts), and <name>.expected, what an instance must give (UNSAT when it has "
                 "no answer set), when it is known",
    "encodings": "the encodings written so far, encoding_K.lp, numbered; encoding_K.json: what each one tried",
    "runs": "how each encoding ran on the instances, encoding_K.json: per instance the outcome, what went wrong, the "
            "seconds of grounding and solving, the ground rules, the ground rules counted by origin (a subtask, a "
            "template of the library, the encoding's own rules, the instance), and the rules of the encoding that make "
            "the most ground rules, with their lines",
    "failures.json": "the failed attempts (wrong results, or errors not fixed), and what they tried",
    "votes": "the votes on the plans and on the difficulty",
    "subtasks": "the decomposition of the problem, one json per subtask (goal, description, in, visible, the templates "
                "of the library that implement it)",
    "templates": "the template made of each implemented subtask (S1.lp), its tests (S1.tests.yaml) and their results "
                 "with its measurements (S1.json)",
    "notes": "your plan of each piece of code to write (direct.md, final.md, S1.md, ...), in sections: what the later "
             "steps on that code start from",
}
INSTANCE = "the name of an instance (e.g. c1 for instances/c1.lp), or empty for none"

# ---------------------------------------------------------------- the tool calls

Step = Literal["ANALYZE", "PLAN", "WRITE", "FIX", "DEBUG", "GROUND", "DONE"]


class Call(BaseModel):
    """A message of the LLM: a tool, its arguments, and the step after it."""
    tool: str
    next_step: Step = Field(description="the step after this message: the one you are in, or the one to move to")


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
    the framework (encodings/, runs/, subtasks/, templates/, votes/, failures.json)."""
    tool: Literal["echo"]
    path: str = Field(description="its path in the folder")
    text: str = Field(description="the whole content")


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


TOOLS = [Cat, Grep, Echo, Clingo, SearchTemplates, Think]
ANALYZE_TOOLS = [t for t in TOOLS if t is not Think]  # ANALYZE only reads: it reasons in PLAN


READ_TOOLS = [Cat, Grep, Echo]  # ADAPTIVE: the tools of ANALYZE and PLAN, the only ones of the system prompt
ASP_TOOLS = [Clingo, SearchTemplates]  # ADAPTIVE: the tools a code step adds, in its task


def tools(state: str | None) -> list[type["Call"]]:
    """The tools of a step: ANALYZE without think; ADAPTIVE (every turn reasons): no think, ANALYZE and PLAN only read."""
    if ADAPTIVE:
        return READ_TOOLS if state in ("ANALYZE", "PLAN") else READ_TOOLS + ASP_TOOLS
    return ANALYZE_TOOLS if state == "ANALYZE" else TOOLS


def name_of(call: type[Call]) -> str:
    """The name of a tool (the constant of its "tool")."""
    return get_args(call.model_fields["tool"].annotation)[0]


def schema_of(classes: list[type[Call]], steps: tuple[str, ...] | None = None) -> dict:
    """The JSON schema of a message: one of the classes (anyOf), each an object with its "tool" constant; its
    "next_step" one of the steps (all when None). Its text fields have no length bound: a message is bounded by
    MAX_TOKENS (Ollama 0.40.11 ignores a maxLength above 2000, and cuts a string at a smaller one leaving garbage)."""
    schemas = [inlined(c.model_json_schema()) for c in classes]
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


def level_of(llm: LLM) -> str:
    """The reasoning of a call that reasons: THINK when it is a level, else on."""
    level = getattr(llm, "think", "")
    return level if level in ("false", "low", "medium", "high") else "true"


def native_call(message: dict, stay: str = "DONE") -> dict:
    """The message with its call as JSON text: gpt-oss may send it as a native tool call, with no text, even when no
    tool is given; its arguments become the text (tool: the function's name when missing; next_step, which such a call
    often lacks: stay, the step it is in), the tool call is dropped."""
    calls = message.get("tool_calls") or []
    if (message.get("content") or "").strip() or not calls:
        return message
    function = calls[0].get("function") or {}
    args = function.get("arguments") or {}
    try:
        args = json.loads(args) if isinstance(args, str) else args
    except json.JSONDecodeError:
        return message
    if not isinstance(args, dict):
        return message
    text = json.dumps({"tool": function.get("name", ""), "next_step": stay} | args, ensure_ascii=False)
    return {k: v for k, v in message.items() if k != "tool_calls"} | {"content": text}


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
    """The agent on one folder: its LLM, the workers for the subtasks, the clingo errors in a row per piece of code."""

    folder: Folder
    llm: LLM
    workers: Workers = field(default_factory=Workers)
    votes: int = VOTES
    errors: dict = field(default_factory=dict)
    since: dict = field(default_factory=dict)  # per piece of code, the failures before its last plan (not shown)
    histories: dict = field(default_factory=dict)  # per piece of code, the history its code steps share since its plan
    use: list[str] | None = None  # the subtasks given by the command (--use): implemented and wired, no choice

    @cached_property
    def library(self) -> list:
        """The templates of the library."""
        return load_libraries(LIBRARY, SUPPLEMENTARY)

    @cached_property
    def search(self) -> Search:
        return Search(self.library, self.llm)

    @cached_property
    def reminder(self) -> clingo_rules.Reminder:
        return clingo_rules.Reminder(self.llm)

    def broken_rules(self, error: str, code: str) -> str:
        """The rules of clingo.md a clingo error breaks, found in the lines it names ("" when none or CLINGO_RULES off)."""
        names = self.reminder.broken(error, error_lines(error, code)) if CLINGO_RULES else []
        if names:
            self.folder.event("step", f"the rules of clingo the error breaks, given with it: {', '.join(names)}")
        return clingo_rules.text(names)

    # ------------------------------------------------------------ the commands (run.py)

    def solve(self) -> int | None:
        """A whole round, up to a final encoding (also wrong): its number (None when there is none). With the subtasks
        given (--use), from the decomposition: they are implemented, then the final encoding."""
        self.folder.event("command", "solve" if self.use is None else f"solve --use={','.join(self.use)}")
        return self.direct() if self.use is None else decomposition.decomposed(self)

    def decompose(self):
        """Only the decomposition of problem.md (subtasks/)."""
        return decomposition.decompose(self)

    def code(self) -> int | None:
        """The final encoding, once: from the decomposition when there is one, else direct."""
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
        """The direct encoding: its plan, DECOMPOSE at once when the plan is hard (difficulty), else its steps until
        DONE or, after DIRECT_ATTEMPTS failures, DECOMPOSE (with DECOMPOSE=off: no difficulty vote, and STOP)."""
        def plan() -> str:
            self.planned("direct", self.subject("direct", "ANALYZE"))
            return "DECOMPOSE" if DECOMPOSE and self.difficulty() >= DECOMPOSE_FROM else self.start_state("direct")

        def attempted(k: int, result: dict) -> str | None:
            self.failed(k, result, "direct")
            if len(self.folder.failures("direct")) < DIRECT_ATTEMPTS:
                return None
            self.folder.event("decision", f"{DIRECT_ATTEMPTS} attempts failed: " + ("decompose" if DECOMPOSE else "stop (DECOMPOSE=off)"))
            return "DECOMPOSE" if DECOMPOSE else "STOP"

        end, k = self.coding("direct", attempted, None if self.plan("direct") else plan)
        return decomposition.decomposed(self) if end == "DECOMPOSE" else k

    def once(self, where: str) -> int | None:
        """An encoding of where (direct, final) written once, from its plan: until it runs, right or wrong."""
        if not self.plan(where):
            self.planned(where, self.subject(where, "ANALYZE"))
        return self.coding(where, lambda k, result: "STOP")[1]

    def coding(self, where: str, attempted, plan=None) -> tuple[str, int | None]:
        """The steps on a piece of code (direct, final) on the state machine, from PLAN (when plan is given) or from
        the step after its last run. attempted(k, result) chooses where a failed attempt goes (None: where the run says).
        The end it stops in (ENDS) and the last encoding."""
        last = None

        def step(state: str) -> str:
            nonlocal last
            last, result, proposed = self.encoded(where, state)
            following, attempt = self.corrected(where, proposed, last, result)
            return (attempted(last, result) or following) if attempt else following

        fsm = FSM().add_states([State(s, partial(step, s), AFTER_RUN) for s in CODE] + [State(e) for e in ENDS])
        if plan:
            fsm.add_state(State("PLAN", plan, AFTER_PLAN))
        end = fsm.run("PLAN" if plan else self.start_state(where))
        if end != "STOP":
            self.state(where, end)
        return end, last

    def encoded(self, where: str, state: str) -> tuple[int | None, dict | None, str]:
        """One step on an encoding: the conversation, then its code saved and run. A final encoding starts with the
        wiring, and one that defines again what the wiring defines is not run. Each conversation has its own seed.
        The encoding, its run and the step the model proposed."""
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
        """Keep k when it is right on as many instances as the encoding kept, or more."""
        kept = self.folder.kept()
        if kept is None or kept == k or runner.right(result) >= runner.right(self.folder.run(kept)):
            self.folder.keep(k)

    def corrected(self, where: str, proposed: str, k: int | None, result: dict | None) -> tuple[str, bool]:
        """The step after an answer, corrected by its run, and whether it is a failed attempt: right, DONE; a clingo
        error, FIX (no code: WRITE), an attempt after ERROR_FIXES in a row; wrong, an attempt, DEBUG or GROUND."""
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
        """The step a piece of code starts in after its plan: DEBUG or GROUND after a wrong run, else WRITE."""
        return state_of(run_procedures(self.last_run(where)), "WRITE")

    def planned(self, where: str, subject: str, llm: LLM | None = None) -> str:
        """ANALYZE once, then PLANS plans, each in its own conversation with its seed and asked to differ from the one
        before; an answer without a plan does not count (PLANS + ERROR_FIXES tries). A vote chooses the best, written in
        notes/<where>.md; the failures shown from then on are those after it."""
        llm = llm or self.llm
        self.histories.pop(where, None)  # a new plan: its code steps start a new history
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
        """ANALYZE: the conversation, up to the message that asks the plan."""
        self.state(where, "ANALYZE")
        messages = self.opening(where, "ANALYZE", subject, None, None)
        self.converse(where, "ANALYZE", messages, Planned, llm, until="PLAN")
        return messages

    def best_plan(self, where: str, subject: str, plans: list[str], llm: LLM) -> str:
        """The vote among the plans: the one with the most votes (the first on a tie)."""
        task = self.folder.problem() if where == "direct" else subject
        shown = "\n\n".join(f"### Plan {i}\n{p}" for i, p in enumerate(plans, 1))
        question = prompt("agent", "vote_best_plan", task=task, count=str(len(plans)), plans=shown)
        with llm.tagged(where=where, state="VOTE"):
            found = choose(llm, self.voter(), question, "best", len(plans), self.votes)
        n = self.folder.add_vote(found | {"after": "plans", "where": where, "plans": plans})
        self.folder.event("vote", f"vote {n}: {where}, plan {found['decision']} of {len(plans)} ({found['answers']})")
        return plans[found["decision"] - 1]

    def difficulty(self) -> int:
        """The difficulty of the problem (1-5), voted on problem.md and the direct plan; the decision is an event."""
        question = prompt("agent", "difficulty", task=self.folder.problem(), chosen_plan=self.plan("direct"))
        with self.llm.tagged(where="direct", state="VOTE"):
            found = choose(self.llm, self.voter(), question, "difficulty", 5, self.votes)
        n = self.folder.add_vote(found | {"after": "plan", "where": "direct", "decompose_from": DECOMPOSE_FROM})
        hard = found["decision"] >= DECOMPOSE_FROM
        self.folder.event("vote", f"vote {n}: difficulty {found['decision']} of 5 ({found['answers']}): "
                                  + ("decompose" if hard else "write it directly"))
        return found["decision"]

    def failed(self, k: int, result: dict, phase: str, subtask: str | None = None) -> None:
        """Record encoding k as a failed attempt."""
        strategy = self.folder.encoding_info(k).get("strategy") or "-"
        self.folder.add_failure(f"encoding {k}, {strategy} -> {runner.summary(result)}", phase, k, subtask)

    def state(self, where: str, state: str, why: str = "") -> None:
        """A step of a piece of code, as an event for the page."""
        self.folder.event("state", f"{where}: {state}" + (f" ({why})" if why else ""), state=state, where=where)

    # ------------------------------------------------------------ what the model does in a step

    def subject(self, where: str, state: str) -> str:
        """What a step on an encoding is about: the error of the last one (FIX), else the task of the piece."""
        if state == "FIX" and (run := self.last_run(where)):
            k = run["encoding"]
            code = self.folder.encoding(k)
            earlier = self.same_error(where, run)
            rules = self.broken_rules(run["error"], code)
            return prompt("agent", "error", path=f"encodings/encoding_{k}.lp", clingo_error=run["error"],
                          broken=bool(rules), broken_rules=rules,
                          from_template=bool(run.get("templates")), names=", ".join(run.get("templates", [])),
                          repeated=bool(earlier), count=str(len(earlier)),
                          earlier=", ".join(f"encodings/encoding_{e}.lp" for e in earlier[-3:]),
                          lines="\n".join(error_lines(run["error"], code)) or "(the error names no line)")
        return self.code_text(state) if where == "direct" else decomposition.final_text(self)

    def decide(self, where: str, state: str, procedures: list[str] | None = None, answer: dict | None = None,
               messages: list[dict] | None = None) -> str:
        """What the model is asked in a step: ANALYZE and PLAN their own task; the other steps what they ask and their
        procedures. answer: the extra fields of a subtask's answer; messages: the conversation so far (PLAN: the
        templates its searches found)."""
        if state == "ANALYZE":
            return prompt("agent", "state_analyze_adaptive" if ADAPTIVE else "state_analyze")
        if state == "PLAN" and ADAPTIVE:  # in plain words, without templates
            return prompt("agent", "state_plan_adaptive", notes=notes_of(where))
        if state == "PLAN":
            return prompt("agent", "state_plan", notes=notes_of(where), catalogue=self.plan_templates(where, messages or []),
                          adapt=APPLY + ADAPT)
        names = procedures if procedures is not None else self.procedures_of(where, state)
        procedure = {"procedure": bool(names), "text": procedure_text(names)}
        reminder = {"reminder": prompt("agent", "clingo_reminder") + "\n"} if state == "WRITE" else {"reminder": ""}  # the clingo reminder: WRITE only
        asp = {"asp_step": ADAPTIVE, "asp_tools": listed(ASP_TOOLS), "asp": True}  # ADAPTIVE: the ASP the system prompt has not
        return prompt("agent", "state", act=ACT[state], **procedure, **reminder, **asp, **(answer or ENCODING))

    def procedures_of(self, where: str, state: str) -> list[str]:
        """The procedures of a step: WRITE write; FIX, DEBUG, GROUND those of the last run."""
        if state == "WRITE":
            return ["templates" if where == "final" else "write"]
        run = self.last_run(where) or {}
        if state == "FIX":
            return error_procedures(run) if run.get("status") == "error" else ["fix"]
        return run_procedures(run) or (["ground"] if state == "GROUND" else ["debug"])

    def code_text(self, state: str) -> str:
        """The task of the direct encoding: the attempts, the last wrong encoding, and the searches to make or not repeat."""
        keywords = self.searched("direct") if state != "ANALYZE" else []
        return prompt("agent", "code", attempts=self.attempts("direct"), search=state == "ANALYZE" and not ADAPTIVE, searched=bool(keywords),
                      keywords="; ".join(keywords), **self.last_fields("direct"))

    def same_error(self, where: str, run: dict) -> list[int]:
        """The earlier encodings of a phase with the same clingo error in the same rule (error_key)."""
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
        """The fields of last.md: the last encoding of a phase, when it ran with wrong results."""
        run = self.last_run(where)
        if not run or run["status"] != "wrong":
            return {"last": False}
        k = run["encoding"]
        return {"last": True, "path": f"encodings/encoding_{k}.lp", "run_path": f"runs/encoding_{k}.json", "report": runner.report(run)}

    def searched(self, where: str) -> list[str]:
        """The keywords searched in a phase, when none of its encodings applies a library template."""
        mine = [self.folder.encoding_info(k) for k in self.folder.encodings()]
        mine = [i for i in mine if i.get("phase") == where]
        if any(t.startswith(("@dumbo/", "@lib/")) for i in mine for t in i.get("templates", [])):
            return []
        calls = [read(m.get("content") or "", [SearchTemplates]) for i in mine if i.get("conversation")
                 for m in self.folder.read(i["conversation"]) or [] if m.get("role") == "assistant"]
        return list(dict.fromkeys(c.keywords.strip() for c in calls if c and c.keywords.strip()))

    def system(self) -> str:
        """The system prompt, with the tools."""
        if ADAPTIVE:  # no ASP: it comes in the task of a code step
            return prompt("agent", "system_adaptive", tools=listed(READ_TOOLS))
        return prompt("agent", tools=listed(TOOLS), asp=True)

    @staticmethod
    def voter() -> str:
        """The system prompt of a vote: no tools (told of them, gpt-oss calls one instead of answering)."""
        return prompt("agent", "vote_system")

    # ------------------------------------------------------------ the conversation of a step

    def step(self, where: str, state: str | None, subject: str, answer: type[Answer], llm: LLM | None = None,
             procedures: list[str] | None = None, fields: dict | None = None) -> tuple[Answer | None, str | None, str]:
        """One conversation on a piece of code (where), from a step (None: a decision). The answer (None when there
        is none), the step it ended in, the path of the saved conversation."""
        llm = llm or self.llm
        if state:
            self.state(where, state)
        before = self.histories.get(where) if state in CODE else None
        if before:  # a code step after another: the same history, then the files now, its subject and what it asks
            messages = before + [{"role": "user", "content": self.told(where, state, subject, plan=False) +
                                  self.decide(where, state, procedures, fields)}]
        else:
            messages = self.opening(where, state, subject, procedures, fields)
        call, state = self.converse(where, state, messages, answer, llm, fields)
        if state in CODE:
            self.remember(where, before or messages[:1], subject if before else self.told(where, "WRITE", subject, files=False), call, messages)
        return call, state, self.folder.save_conversation(where, messages)

    def remember(self, where: str, before: list[dict], subject: str, call, messages: list[dict]) -> None:
        """The history the next code step on where starts from: the one before (the system prompt the first time), then
        this step's subject and its answer; the instructions of the step and its tool calls are left out."""
        answered = messages[-1] if isinstance(call, Answer) and messages[-1].get("role") == "assistant" else None
        kept = {k: v for k, v in answered.items() if k in ("role", "content")} if answered else None
        self.histories[where] = before + ([{"role": "user", "content": subject}, kept] if kept else [])

    def converse(self, where: str, state: str | None, messages: list[dict], answer: type[Answer], llm: LLM,
                 fields: dict | None = None, until: str | None = None) -> tuple[Answer | None, str | None]:
        """The turns of the LLM until it answers or stops at until; at most TOOL_CALLS tool calls per step. A tool call
        naming another allowed step moves the conversation there. The answer (or None) and the step it ended in."""
        calls, reads = 0, Counter()  # reads: how many times the step read each file with cat
        while True:
            if calls >= TOOL_CALLS and state == "ANALYZE":  # enough reading: the plan
                state, calls = "PLAN", 0
                self.state(where, state, f"{TOOL_CALLS} calls of analysis")
                messages.append({"role": "user", "content": self.decide(where, state, messages=messages)})
                if state == until:
                    return None, state
            last = calls >= TOOL_CALLS
            if last:
                messages.append({"role": "user", "content": LAST})
            classes = tools(state) if state == "ANALYZE" else ([] if last else tools(state)) + [answer]  # ANALYZE: commands only
            with llm.tagged(where=where, state=state or "DECIDE"):  # the usage of the turn (support/stats.py)
                call = self.turn(llm, messages, classes, "last (answer only)" if last else str(calls + 1), self.steps(where, state), state)
            if isinstance(call, Answer) or (call is None and last):
                return call, state
            calls += 1
            if call is None:
                messages.append({"role": "user", "content": UNREAD})
                continue
            with llm.tagged(where=where, state=state or "DECIDE"):
                result, kept = self.execute(call, llm, messages, reads)
            messages.append({"role": "user", "content": f"Result of {call.tool}:\n{result}"} | kept)
            moved = self.moved(where, state, call.next_step)
            if moved != state:  # PLAN counts its calls again; the other moves go on counting
                state, calls = moved, 0 if moved == "PLAN" else calls
                self.state(where, state, "the model moved")
                messages.append({"role": "user", "content": self.decide(where, state, None, fields, messages)})
                if state == until:
                    return None, state

    def opening(self, where: str, state: str | None, subject: str, procedures: list[str] | None, fields: dict | None) -> list[dict]:
        """The history a step starts from: the system prompt and one message with the files, the subject, the plan and
        what the step asks."""
        text = self.told(where, state, subject) + (self.decide(where, state, procedures, fields) if state else "")
        return [{"role": "system", "content": self.system()}, {"role": "user", "content": text}]

    def told(self, where: str, state: str | None, subject: str, plan: bool = True, files: bool = True) -> str:
        """The start of a step's message: the files of the folder now, the subject, and the plan (not in ANALYZE and
        PLAN)."""
        written = self.plan(where) if plan and state and state not in ("ANALYZE", "PLAN") else ""
        return ((f"The files of the problem folder (your memory), as they are now:\n{self.folder.listing(FILES)}\n\n" if files else "") +
                f"{subject}\n" + (prompt("agent", "plan", notes=notes_of(where), written_plan=written) if written else ""))

    def attempts(self, where: str) -> str:
        """The attempts of a piece of code and its failures since its last plan."""
        phase, subtask = (where, None) if where in ("direct", "final") else ("subtask", where)
        return self.folder.attempts_text(phase, subtask, self.since.get(where, 0))

    def failures_of(self, where: str) -> list[dict]:
        return self.folder.failures(where) if where in ("direct", "final") else self.folder.failures("subtask", where)

    def plan(self, where: str) -> str:
        """The plan of a piece of code (notes/<where>.md); for the final encoding, before one is written, the
        decomposition. "" when there is none."""
        file = self.folder.path / notes_of(where)
        if file.exists():
            return file.read_text(encoding="utf-8").strip()
        found = self.folder.decomposition() if where == "final" else None
        return decomposition.decomposition_text(found) if found else ""

    def steps(self, where: str, state: str | None) -> tuple[str, ...] | None:
        """The steps a message may name in a step (MOVES); None for a decision."""
        if state is None:
            return None
        if state in MOVES:
            return MOVES[state]
        return MOVES["CODE AFTER A FAILURE" if state in ("DEBUG", "GROUND") or self.failures_of(where) else "CODE"]

    def moved(self, where: str, state: str | None, proposed: str) -> str | None:
        """The step a tool call moves to: the one proposed, when allowed and a step of work (never DONE)."""
        if state is None:
            return None
        return proposed if proposed in self.steps(where, state) and proposed in WORK else state

    def turn(self, llm: LLM, messages: list[dict], classes: list[type[Call]], label: str,
             steps: tuple[str, ...] | None = None, state: str | None = None) -> Call | None:
        """One message of the LLM under the schema, without reasoning (ADAPTIVE: with reasoning at THINK, as much as the
        model wants, without MAX_TOKENS): its call (None when unreadable). state: the step it is in (a decision: None), the next step of a
        native tool call that names none."""
        progress.step("llm", f"turn {label}: waiting for the LLM", status="waiting", turn=label)
        progress.bind()  # the events of the streamed answer (core/llm.py) are of this run
        start, tokens = time.time(), getattr(llm, "tokens", 0)
        think = level_of(llm) if ADAPTIVE else "false"
        message = native_call(llm.chat(messages, [], think=think, schema=schema_of(classes, steps), limit=not ADAPTIVE), state or "DONE")
        messages.append(message)
        call = read(message.get("content") or "", classes)
        progress.step("llm", f"turn {label}: answered ({call.tool if call else 'unreadable'}, next step {call.next_step if call else '-'})",
                      status="answered", turn=label, tokens=getattr(llm, "tokens", 0) - tokens, seconds=progress.since(start))
        return call

    # ------------------------------------------------------------ the execution of a tool call

    def execute(self, call: Call, llm: LLM, messages: list[dict], reads: Counter | None = None) -> tuple[str, dict]:
        """The result of a tool call (a repeated call runs again) and what is kept on it unsent (think's reasoning). A
        file read again with cat says how many times the step has read it (reads: the counts of the step)."""
        args = call.model_dump(exclude={"tool", "next_step"})
        progress.step("tool", f"{call.tool}: {args.get('code') or args.get('keywords') or json.dumps(args)}", tool=call.tool)
        kept = {}
        if isinstance(call, Think):
            result, kept = self.think(llm, messages[:-1], call.question)
        else:
            with llm.timed("tool", tool=call.tool):
                result = self.tool(call.tool, args)
        if isinstance(call, Cat) and reads is not None:
            reads[call.path.strip().removeprefix("./")] += 1
            n = reads[call.path.strip().removeprefix("./")]
            result = f"(you have read this file {n} times in this step)\n{result}" if n > 1 else result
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
        """The think tool: a call with reasoning and without a schema on the conversation and the question; the result
        is its conclusions (the end of its reasoning when cut). The reasoning is kept for the page, never sent again."""
        asked = before + [{"role": "user", "content": prompt("agent", "think", question=question)}]
        reply = llm.chat(asked, [], think=level_of(llm))
        conclusions = strip_think(reply.get("content") or "").strip()
        reasoning = reply.get("thinking") or reply.get("reasoning_content") or ""
        if not conclusions:
            head = (f"(your reasoning was cut at {llm.max_tokens} tokens, before its conclusions; its end:)" if getattr(llm, "cut", False)
                    else "(no conclusions written; the end of the reasoning:)")
            conclusions = f"{head}\n...{reasoning[-RESULT_CHARS:]}" if reasoning else "(no answer)"
        cut = conclusions if len(conclusions) <= RESULT_CHARS else conclusions[:RESULT_CHARS] + "\n... (cut)"
        return cut, ({"thinking": reasoning} if reasoning else {})

    def shown(self, file: Path) -> str:
        """A file as cat and grep show it: a template without the wrapping the framework adds."""
        text = file.read_text(encoding="utf-8", errors="replace")
        in_templates = file.relative_to(self.folder.path).parts[0] == "templates" and file.suffix == ".lp"
        return unwrapped(text) if in_templates else text

    def tool_cat(self, path: str) -> str:
        file = self.folder.inside(path)
        if not file.is_file() or not self.folder.visible(file):
            return f"there is no file {path} (see the files of the folder)"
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
        """clingo on code, its templates expanded, with an instance's facts; a text when it cannot run."""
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
        return found + APPLY + ADAPT if found.startswith("- ") else found

    def plan_templates(self, where: str, messages: list[dict]) -> str:
        """The templates PLAN sees: those the searches of the conversation found, then the PLAN_TEMPLATES closest to the
        problem (direct, final) or to the subtask; without the embedder, the found ones alone."""
        by_call = {t.call: t for t in self.library}
        found = [by_call[n] for m in messages if m.get("role") == "user" and m["content"].startswith("Result of search_templates:")
                 for n in FOUND.findall(m["content"]) if n in by_call]
        try:
            found += self.search.closest(self.query_of(where), PLAN_TEMPLATES, PROBLEM) if PLAN_TEMPLATES else []
        except httpx.HTTPError as e:
            self.folder.event("error", f"{where}: the templates closest to the problem could not be searched ({e}): PLAN sees those found")
        shown = list({t.call: t for t in found}.values())
        return catalogue(shown) if shown else "(none found: search with search_templates)"

    def query_of(self, where: str) -> str:
        """What the templates of a plan are searched for: the problem, or the goal and description of a subtask."""
        found = self.folder.decomposition()
        subtask = next((s for s in found.subtasks if s.id == where), None) if found and where not in ("direct", "final") else None
        return f"{subtask.goal}\n{subtask.description}" if subtask else self.folder.problem()


# ---------------------------------------------------------------- the procedures of a step


@contextmanager
def seeded(llm: LLM, n: int):
    """The LLM with its seed + n during a conversation."""
    seed = llm.seed
    llm.seed = seed + n
    try:
        yield llm
    finally:
        llm.seed = seed


def procedure_text(names: list[str]) -> str:
    """The procedures of a step (core/prompts/agent/step_<name>.md)."""
    return "\n\n".join(prompt("agent", f"step_{n}").strip() for n in dict.fromkeys(names))


def error_lines(error: str, code: str) -> list[str]:
    """The lines of the code a clingo error names."""
    lines = code.splitlines()
    found = [int(n) for n in re.findall(r"line (\d+)", error)]
    return list(dict.fromkeys(lines[n - 1].strip() for n in found if 0 < n <= len(lines)))


def error_key(error: str, code: str) -> str:
    """A clingo error without its positions, with the lines it names."""
    return re.sub(r"line \d+(:\d+(-\d+)?)?", "line", error).strip() + "\n" + "\n".join(error_lines(error, code))


def notes_of(where: str) -> str:
    """The file of the plan of a piece of code."""
    return f"notes/{where}.md"


def state_of(procedures: list[str], otherwise: str) -> str:
    """GROUND when a run is too large or too slow, DEBUG when it is wrong otherwise, else otherwise."""
    return "GROUND" if "ground" in procedures else "DEBUG" if "debug" in procedures else otherwise


def run_procedures(run: dict | None) -> list[str]:
    """The procedures of a wrong run: ground (too large or slow), debug (wrong); none otherwise."""
    if not run or run.get("status") != "wrong":
        return []
    errors = [e for i in run.get("instances", {}).values() for e in i.get("errors", [])]
    slow = [e for e in errors if "takes more than" in e]
    return (["ground"] if slow else []) + (["debug"] if len(slow) < len(errors) else [])


def error_procedures(result: dict) -> list[str]:
    """The procedures of an encoding that does not run: templates for a template call, else fix (and templates
    when the error is inside a template)."""
    error = result.get("error", "")
    if re.search(r"dumbo-asp cannot expand|__apply_template__ calls are not ended|there is no template", error):
        return ["templates"]
    return ["fix"] + (["templates"] if result.get("templates") else [])


# ---------------------------------------------------------------- main


def main() -> None:
    """python agent.py FOLDER: a whole round on the folder."""
    from run import execute, setup, setup_logging, parser_with, COMMON_OPTIONS
    args = parser_with(__doc__, [(("folder",), {"type": Path, "help": "the folder of the problem"})] + COMMON_OPTIONS).parse_args()
    setup_logging(threads=False)
    llm, workers = setup(args)
    found = execute(Folder(args.folder), "solve", llm, workers, args.votes)
    print(json.dumps({k: v for k, v in found.items() if k != "report"}), found.get("report", ""), sep="\n", flush=True)


if __name__ == "__main__":
    sys.exit(main())
