"""tigerASP v4: the agent on the folder of a problem, up to an encoding (tiger solve FOLDER).

Every message of the LLM is one JSON object (the classes below): a tool call or the answer, each with next_step,
the step the model wants next. The steps of the encoding, always written directly:
    ANALYZE    read the folder, commands only; then PLAN
    PLAN       the plan (notes/direct.md), which may name templates found with search_templates; never back to ANALYZE
    WRITE      write the code
    FIX        a clingo error: not an attempt (ERROR_FIXES in a row)
    DEBUG      wrong results: an attempt
    GROUND     the solving takes too long (or the grounding, when no portion can be taken out): an attempt
    DECOMPOSE  the grounding takes too long: the rules that ground most are taken out as a portion, rewritten alone and
               put back, the rest of the encoding as it is (core/decomposition.py): an attempt
    DONE       right
    STOP       out of attempts: the best encoding is kept
Tables: MOVES (what the model may name in a conversation) and AFTER_RUN (where the state machine of core/fsm.py goes
after a run). Settings are environment variables (the LLM's: core/llm.py)."""

# ---------------------------------------------------------------- imports

import json
from collections import Counter
import re
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from functools import cached_property, partial
from pathlib import Path
from typing import Literal, get_args

from pydantic import BaseModel, Field, ValidationError


from core import decomposition
from core import spec as specs
from core.fsm import FSM, State
from support import progress, runner
from core.asp import directive_error, run_limited, shorten, strip_think
from core.folder import FRAMEWORK, INPUTS, Folder
from core.library import hidden_error, hidden_patterns, is_hidden, load_libraries
from core.llm import LLM, ROOT, env, prompt
from core.template_search import DESCRIPTION as SEARCH, PIECES, Search, catalogue
from core.templater import applied_templates, expand, located

TOOL_CALLS = int(env("TOOL_CALLS", "12"))  # tool calls in one step; then only the answer
MAX_ATTEMPTS = int(env("MAX_ATTEMPTS", "10"))  # failed attempts of the encoding (wrong, too slow, too large), then STOP
ERROR_FIXES = int(env("ERROR_FIXES", "3"))  # clingo-error fixes in a row; then it is an attempt
RESULT_CHARS = int(env("RESULT_CHARS", "6000"))  # a tool result longer than this is cut (not cat's)
CAT_CHARS = int(env("CAT_CHARS", "20000"))  # cat gives a file whole up to this
TOOL_GROUND = int(env("TOOL_GROUND", "30"))  # seconds of grounding of a run of the tools
TOOL_SOLVE = int(env("TOOL_SOLVE", "30"))  # seconds of solving of a run of the tools
DECOMPOSE = env("DECOMPOSE", "on") != "off"  # "off": a grounding that takes too long goes to GROUND (the whole encoding), not DECOMPOSE
# Every turn may reason (at THINK), as Claude Code's adaptive thinking, as much as the model wants (no limit of tokens);
# ANALYZE and PLAN reason in plain words: a system prompt without ASP, no clingo; PLAN searches the templates as pieces of
# code that solve parts of problems; ASP (tools, templates, code) comes in the task of a code step. (Until 2026-12-20 this
# was ADAPTIVE=on; off, the turns did not reason and the agent had a think tool.)
REMINDED = ("WRITE", "DEBUG", "GROUND")  # the steps whose message has the whole clingo reminder
MODELS, ATOMS = 3, 80  # answer sets shown by the tool clingo, atoms shown of each
LIBRARY = ROOT / "core" / "library" / "templates.yaml"
SUPPLEMENTARY = env("LIBRARY_SUPPLEMENTARY", "on") != "off"  # the supplementary templates (@lib/) too ("off": dumbo-asp's only)
WORK = ("ANALYZE", "PLAN", "WRITE", "FIX", "DEBUG", "GROUND")  # the steps a tool call can move to
CODE = ("WRITE", "FIX", "DEBUG", "GROUND", "DECOMPOSE")  # the steps that write code
SHARED = ("WRITE", "FIX", "DEBUG", "GROUND")  # the code steps that share one history (DECOMPOSE has its own)

# The steps a message may name, from the step it is in; DEBUG and GROUND only after a failed attempt; DECOMPOSE is the
# framework's (a grounding that takes too long), and its conversation stays in it.
MOVES = {"ANALYZE": ("ANALYZE", "PLAN"),
         "PLAN": ("PLAN",),  # its answer ends it, and never back to ANALYZE
         "DECOMPOSE": ("DECOMPOSE", "DONE"),
         "CODE": ("WRITE", "FIX", "DONE"),
         "CODE AFTER A FAILURE": ("WRITE", "FIX", "DEBUG", "GROUND", "DONE")}
# Where the state machine (core/fsm.py) may go after a run.
AFTER_RUN = CODE + ("DONE", "STOP")
ENDS = ("DONE", "STOP")  # right; out of attempts
ACT = {"WRITE": "Write the code now, following your plan",  # what each step asks, before its procedure
       "FIX": "Fix the error, changing only what it needs",
       "DEBUG": "Find the rule at fault and fix it: the code must be right on every case",
       "GROUND": "Make its grounding smaller and its solving faster, and fix what is wrong: it must be right, and in time, on every case",
       "DECOMPOSE": "Rewrite only the rules of the portion above, so that they ground far less with the same meaning"}
ENCODING = {"it": "your encoding", "whole": "the whole encoding"}  # the answer of a step that writes an encoding
PORTION = {"it": "the new rules", "whole": "only the new rules of the portion (the framework puts them in the place of "
                                         "the old ones, the rest of the encoding as it is)"}  # the answer of DECOMPOSE
LAST = 'You reached the limit of tool calls: answer now, with "tool": "answer", with what you have.'
UNREAD = "Your message could not be read as one JSON object (it was cut): nothing ran. Write it again, shorter."
NO_CODE = "your answer has no code"
ADAPT = ("\n\nA template whose predicates have other arguments than yours (a pair (D,X) where you have D,X, a size where "
         "you have another number) still applies: rename its predicates to predicates of your own and write rules around "
         "the application that convert, before it (rel((D,X),(D,Y)) :- contact(D,X,Y).) and after it (linked(D,X,Y) :- "
         "tc((D,X),(D,Y)).). Try it with clingo before you write the code it already has.")
APPLY = ("\n\nA template is applied, not read: __apply_template__ with its name as above and the renaming of its "
         "predicates onto yours does what it says; its code is not needed (cat and grep do not read it).")
LIBRARY_NAME = re.compile(r"@(dumbo|lib)/")  # a template of the library named in a text
FILES = {  # what each kind of file of the folder holds, said in the list of the files at the start of a step
    "problem.md": "the problem",
    "instances": "the instances, <name>.lp (facts), and <name>.expected, what an instance must give (UNSAT when it has "
                 "no answer set), when it is known",
    "encodings": "the encodings written so far, encoding_K.lp, numbered; encoding_K.json: what each one tried",
    "runs": "how each encoding ran on the instances, encoding_K.json: per instance the outcome, what went wrong, the "
            "seconds of grounding and solving, the ground rules, the ground rules counted by origin (a template of "
            "the library, the encoding's own rules, the instance), and the rules of the encoding that make the most "
            "ground rules, with their lines",
    "failures.json": "the failed attempts (wrong results, or errors not fixed), and what they tried",
    "portions": "the portions of the encodings taken out because their grounding took too long (P1.json: its lines, "
                "its code, what it reads and defines, the rules that ground most)",
    "notes": "your plan (direct.md), in sections: what the later steps on the code start from",
}
INSTANCE = "the name of an instance (e.g. c1 for instances/c1.lp), or empty for none"

# ---------------------------------------------------------------- the tool calls

Step = Literal["ANALYZE", "PLAN", "WRITE", "FIX", "DEBUG", "GROUND", "DECOMPOSE", "DONE"]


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
    the framework (encodings/, runs/, portions/, failures.json)."""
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


class Answer(Call):
    """Your answer, which ends the step."""
    tool: Literal["answer"]


class Planned(Answer):
    """Your answer, which ends the step: the plan, as a spec of the code."""
    predicates: list[specs.Predicate] = Field(description="every predicate of the code: the inputs as the instances give "
                                                          "them, the output the problem asks for, and those the code needs")
    requirements: list[specs.Requirement] = Field(description="the problem as atomic requirements, one thing each")
    notes: str = Field(description="how the solution is represented and bounded, and how the code will be checked")


class Code(Answer):
    """Your answer, which ends the step: the code."""
    strategy: str = Field(description="what the code does, in one line")
    code: str = Field(description="the whole code, as clingo reads it (without ``` marks)")


class Pieces(Call):
    tool: Literal["search_templates"]
    keywords: str = Field(description="keywords of the part of the problem, comma separated")


Pieces.__doc__ = PIECES


READ_TOOLS = [Cat, Grep, Echo]  # the tools of ANALYZE and PLAN, the only ones of the system prompt
ASP_TOOLS = [Clingo, SearchTemplates]  # the tools a code step adds, in its task


def tools(state: str | None) -> list[type["Call"]]:
    """The tools of a step: ANALYZE only reads, PLAN also searches the templates as pieces of code (Pieces), a code step
    adds clingo and search_templates."""
    return READ_TOOLS if state == "ANALYZE" else READ_TOOLS + [Pieces] if state == "PLAN" else READ_TOOLS + ASP_TOOLS


def name_of(call: type[Call]) -> str:
    """The name of a tool (the constant of its "tool")."""
    return get_args(call.model_fields["tool"].annotation)[0]


def schema_of(classes: list[type[Call]], steps: tuple[str, ...] | None = None) -> dict:
    """The JSON schema of a message: one of the classes (anyOf), each an object with its "tool" constant; its
    "next_step" one of the steps (all when None), the last field: the step after is chosen once the call is written.
    Every field is required (one left out is written empty): the grammar of the server writes the required fields
    first, so an optional one would come after next_step. Its text fields have no length bound: a message is bounded by
    the timeout (Ollama 0.40.11 ignores a maxLength above 2000, and cuts a string at a smaller one leaving garbage)."""
    schemas = [inlined(c.model_json_schema()) for c in classes]
    for schema in schemas:
        fields = schema["properties"]
        fields["next_step"] = fields.pop("next_step")
        if steps:
            fields["next_step"]["enum"] = list(steps)
        schema["required"] = list(fields)
    return {"anyOf": schemas}


def restricted(schema: dict, paths: dict[str, list[str]]) -> dict:
    """A schema whose "path" of each tool named in paths is one of those paths (a file already read is out of reach)."""
    for option in schema["anyOf"]:
        tool = option["properties"]["tool"].get("const")
        if tool in paths and "path" in option["properties"]:
            option["properties"]["path"]["enum"] = paths[tool]
    return schema


def read_in(messages: list[dict]) -> Counter:
    """The files a conversation read with cat (its assistant messages): their text is in it."""
    reads = Counter()
    for m in messages:
        if m.get("role") == "assistant":
            try:
                call = json.loads(m.get("content") or "")
            except ValueError:
                continue
            if isinstance(call, dict) and call.get("tool") == "cat" and isinstance(call.get("path"), str):
                reads[call["path"].strip().removeprefix("./")] += 1
    return reads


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
    """The agent on one folder: its LLM, the clingo errors in a row, the history of its code steps, the portions taken
    out of its encodings."""

    folder: Folder
    llm: LLM
    errors: dict = field(default_factory=dict)
    since: dict = field(default_factory=dict)  # the failures before the last plan (not shown)
    histories: dict = field(default_factory=dict)  # the history the code steps share since the plan
    planning: dict = field(default_factory=dict)  # the analysis: the code steps go on from it, with the plan as text
    portions: dict = field(default_factory=dict)  # encoding -> the portion taken out of it (None: none can be)

    @cached_property
    def hidden(self) -> list[str]:
        """The hidden templates (HIDE_TEMPLATES, the folder's .hide_templates): none by default."""
        return hidden_patterns(self.folder.path)

    @cached_property
    def library(self) -> list:
        """The templates of the library, without the hidden ones."""
        return [t for t in load_libraries(LIBRARY, SUPPLEMENTARY) if not is_hidden(t.call, self.hidden)]

    @cached_property
    def search(self) -> Search:
        return Search(self.library, self.llm)

    # ------------------------------------------------------------ the commands (run.py)

    def solve(self) -> int | None:
        """A whole round, up to an encoding (also wrong): its number (None when there is none)."""
        self.folder.event("command", "solve")
        return self.direct()

    def code(self) -> int | None:
        """The encoding, once: until it runs, right or wrong."""
        if not self.plan("direct"):
            self.planned("direct", self.subject("direct", "ANALYZE"))
        return self.coding("direct", lambda k, result: "STOP")[1]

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
        """The encoding: its plan (unless there is one), then its steps until DONE or, after MAX_ATTEMPTS failed
        attempts, STOP (the best encoding is kept)."""
        def plan() -> str:
            self.planned("direct", self.subject("direct", "ANALYZE"))
            return self.start_state("direct")

        def attempted(k: int, result: dict) -> str | None:
            self.failed(k, result, "direct")
            if len(self.folder.failures("direct")) < MAX_ATTEMPTS:
                return None
            self.folder.event("decision", f"{MAX_ATTEMPTS} attempts failed: stop")
            return "STOP"

        return self.coding("direct", attempted, None if self.plan("direct") else plan)[1]

    def coding(self, where: str, attempted, plan=None) -> tuple[str, int | None]:
        """The steps on the encoding on the state machine, from PLAN (when plan is given) or from the step after its
        last run. attempted(k, result) chooses where a failed attempt goes (None: where the run says).
        The end it stops in (ENDS) and the last encoding."""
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
        """One step on an encoding: the conversation, then its code saved and run. DECOMPOSE answers the new rules of the
        portion of the last encoding: they take the place of its old ones, and new rules that cannot (they do not define
        what the rest needs, or define what it has) are an error of that encoding. Each conversation has its own seed.
        The encoding, its run and the step the model proposed."""
        with seeded(self.llm, len(self.written(where))):
            answer, state, path = self.step(where, state, self.subject(where, state), Code)
        code, mismatch, portion = answer.code.strip() if answer else "", "", None
        if state == "DECOMPOSE" and code:
            last = self.last_run(where)["encoding"]
            portion, whole = self.portion_of(last), self.folder.encoding(last)
            mismatch = decomposition.mismatch(code, portion, whole)
            mismatch = mismatch and f"portion {portion.id} (lines {spans_text(portion)} of encodings/encoding_{last}.lp): {mismatch}"
            code = decomposition.assembled(whole, portion, code)
        info = {"step": "code" + ("_error" if state == "FIX" else ""), "phase": where, "state": state,
                "strategy": answer.strategy if answer else "", "conversation": path, "templates": applied_templates(code)}
        info |= {"portion": portion.id} if portion else {}
        k = self.folder.add_encoding(code or f"% {NO_CODE}", info)
        self.folder.event("encoding", f"encoding {k} ({state}): {info['strategy'] or '-'}", encoding=k, phase=where, state=state)
        if code and not mismatch:
            with self.llm.tagged(where=where, state=state), self.llm.timed("run"):
                result = runner.run_encoding(self.folder, k)
        else:
            result = {"encoding": k, "status": "error", "error": mismatch or NO_CODE, "instances": {}, "by_origin": {}}
            self.folder.save_run(k, result)
        self.keep_best(k, result)
        return k, result, answer.next_step if answer else state

    def portion_of(self, k: int) -> decomposition.Portion | None:
        """The portion taken out of encoding k, whose grounding took too long (portions/P<n>.json); None when its run
        names no rule of its own as heavy."""
        if k not in self.portions:
            run, n = self.folder.run(k), len(self.folder.portions()) + 1
            expected = [self.folder.expected(name) for name in self.folder.instances()]
            found = decomposition.portion_of(self.folder.encoding(k), run, expected, n) if run else None
            if found:
                self.folder.add_portion(decomposition.saved(found))
                self.folder.event("portion", f"portion {found.id} of encoding {k} (lines {spans_text(found)}): reads "
                                             f"{', '.join(found.inputs) or 'nothing'}; defines {', '.join(found.outputs) or 'nothing'}",
                                  encoding=k, portion=found.id)
            self.portions[k] = found
        return self.portions[k]

    def keep_best(self, k: int, result: dict) -> None:
        """Keep k when it is right on as many instances as the encoding kept, or more; else the steps after it work on
        the encoding kept (restored)."""
        kept = self.folder.kept()
        if kept is None or kept == k or runner.right(result) >= runner.right(self.folder.run(kept)):
            self.folder.keep(k)
        elif result["status"] != "error":
            self.folder.event("decision", f"encoding {k} is right on fewer instances than encoding {kept}: the next step "
                                          f"works on encoding {kept}", encoding=k, kept=kept)

    def corrected(self, where: str, proposed: str, k: int | None, result: dict | None) -> tuple[str, bool]:
        """The step after an answer, corrected by its run, and whether it is a failed attempt: right, DONE; a clingo
        error, FIX (no code: WRITE), an attempt after ERROR_FIXES in a row; wrong, an attempt, DECOMPOSE, GROUND or
        DEBUG."""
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
        return self.after(self.last_run(where)), True

    def start_state(self, where: str) -> str:
        """The step the encoding starts in after its plan: the one after its last run when wrong, else WRITE."""
        return self.after(self.last_run(where))

    def after(self, run: dict | None) -> str:
        """The step after a wrong run: DECOMPOSE when the grounding took too long on an instance and a portion of the
        encoding can be taken out (DECOMPOSE on), else GROUND (too slow) or DEBUG (wrong); WRITE when it is not wrong."""
        procedures = run_procedures(run)
        if "decompose" in procedures and not (DECOMPOSE and self.portion_of(run["encoding"])):
            procedures = ["ground"] + [p for p in procedures if p != "decompose"]
        return state_of(procedures, "WRITE")

    def planned(self, where: str, subject: str) -> str:
        """ANALYZE, then the plan, a spec, written in notes/<where>.md (and notes/spec.json). The framework checks the
        spec (core/spec.py): its issues go back to PLAN in the same conversation, which answers again; an answer without
        a plan starts again from the analysis. 1 + ERROR_FIXES tries in all, each with its seed; after them the last spec
        is kept with its issues. The code steps go on from the analysis alone (planning: up to its last result, without
        the message that asks the plan nor any spec), the plan kept coming as text in their first message. The failures
        shown from then on are those after it."""
        self.histories.pop(where, None)  # a new plan: its code steps start a new history
        self.planning.pop(where, None)
        history = self.analyzed(where, subject)
        messages, kept, n = list(history), None, 0
        while n <= ERROR_FIXES:
            n += 1
            if n > 1:  # the first plan goes on in the PLAN the analysis moved to
                self.state(where, "PLAN", f"plan {n}")
            with seeded(self.llm, n - 1):
                answer, _ = self.converse(where, "PLAN", messages, Planned)
            self.folder.save_conversation(f"{where}_plan_{n}", messages)
            if not isinstance(answer, Planned):
                self.folder.event("error", f"{where}: plan {n} has no plan: another one is asked")
                messages = list(history)
                continue
            kept, found = answer, self.spec_issues(answer)
            if not found:
                break
            self.folder.event("error", f"{where}: the spec of plan {n} has {len(found)} issues" +
                              (": it is asked again" if n <= ERROR_FIXES else ": it is kept as it is"), issues=found)
            messages.append({"role": "user", "content": prompt("agent", "spec_issues", issues="\n".join(f"- {i}" for i in found))})
        plan = specs.text(kept, kept.notes) if kept else ""
        if kept:
            self.folder.write(notes_of(where), plan)
            self.folder.write("notes/spec.json", kept.model_dump_json(include={"predicates", "requirements", "notes"}, indent=1))
            self.planning[where] = history[:-1]  # the analysis, without the message that asks the plan
        self.since[where] = len(self.folder.failures(where))
        self.folder.event("step", f"{where}: " + (f"the plan is written in {notes_of(where)}" if plan else "no plan"))
        return plan

    def spec_issues(self, spec: Planned) -> list[str]:
        """What is wrong in a spec, checked on the instances, what they must give and the library (core/spec.py)."""
        instances = self.folder.instances()
        return specs.issues(spec, list(instances.values()), [self.folder.expected(n) for n in instances],
                            {t.call.lower() for t in self.library})

    def analyzed(self, where: str, subject: str) -> list[dict]:
        """ANALYZE: the conversation, up to the message that asks the plan."""
        self.state(where, "ANALYZE")
        messages = self.opening(where, "ANALYZE", subject)
        self.converse(where, "ANALYZE", messages, Planned, until="PLAN")
        return messages

    def failed(self, k: int, result: dict, phase: str) -> None:
        """Record encoding k as a failed attempt."""
        strategy = self.folder.encoding_info(k).get("strategy") or "-"
        self.folder.add_failure(f"encoding {k}, {strategy} -> {runner.summary(result)}", phase, k)

    def state(self, where: str, state: str, why: str = "") -> None:
        """A step of a piece of code, as an event for the page."""
        self.folder.event("state", f"{where}: {state}" + (f" ({why})" if why else ""), state=state, where=where)

    # ------------------------------------------------------------ what the model does in a step

    def subject(self, where: str, state: str) -> str:
        """What a step on an encoding is about: the error of the last one (FIX), the portion to rewrite (DECOMPOSE), else
        the task of the encoding."""
        if state == "FIX" and (run := self.last_run(where)):
            k = run["encoding"]
            code = self.folder.encoding(k)
            earlier = self.same_error(where, run)
            return prompt("agent", "subject_error", path=f"encodings/encoding_{k}.lp", clingo_error=run["error"],
                          error_in_template=bool(run.get("templates")), names=", ".join(run.get("templates", [])),
                          error_repeated=bool(earlier), count=str(len(earlier)),
                          earlier=", ".join(f"encodings/encoding_{e}.lp" for e in earlier[-3:]),
                          lines="\n".join(error_lines(run["error"], code)) or "(the error names no line)")
        if state == "DECOMPOSE" and (run := self.last_run(where)):
            return self.portion_text(run)
        return self.code_text(state)

    def portion_text(self, run: dict) -> str:
        """The task of DECOMPOSE: the portion of the last encoding, its interface, and what it grounds."""
        k, portion = run["encoding"], self.portion_of(run["encoding"])
        heavy = "\n".join(f"- {'constraints on ' + h['key'][2:] if h['key'].startswith(':-') else h['key']}: {h['ground']} ground rules"
                          for h in portion.heaviest)
        return prompt("agent", "subject_portion", id=portion.id, path=f"encodings/encoding_{k}.lp", run_path=f"runs/encoding_{k}.json",
                      lines=spans_text(portion), instances=", ".join(portion.instances), heaviest=heavy, rules=portion.code,
                      inputs=", ".join(portion.inputs) or "nothing", outputs=", ".join(portion.outputs) or "nothing (only constraints)",
                      file=f"portions/{portion.id}.json", report=runner.report(run))

    def decide(self, where: str, state: str) -> str:
        """What the model is asked in a step: ANALYZE and PLAN their own task; the other steps what they ask and their
        procedures."""
        if state == "ANALYZE":
            return prompt("agent", "task_analyze")
        if state == "PLAN":  # in plain words; the templates as pieces of code
            return prompt("agent", "task_plan", notes=notes_of(where), pieces=listed([Pieces]))
        names = self.procedures_of(where, state)
        reminder = {"reminder": prompt("agent", "clingo_reminder") + "\n"} if state in REMINDED else {"reminder": ""}
        return prompt("agent", "task_code", act=ACT[state], asp_tools=listed(ASP_TOOLS), procedure=procedure_text(names), **reminder,
                      **(PORTION if state == "DECOMPOSE" else ENCODING))

    def procedures_of(self, where: str, state: str) -> list[str]:
        """The procedures of a step: WRITE write (and templates when the plan names a template of the library); DECOMPOSE
        decompose; FIX, DEBUG, GROUND those of the last run."""
        if state == "WRITE":
            return ["write"] + (["templates"] if LIBRARY_NAME.search(self.plan(where)) else [])
        if state == "DECOMPOSE":
            return ["decompose"]
        run = self.last_run(where) or {}
        if state == "FIX":
            return error_procedures(run) if run.get("status") == "error" else ["fix"]
        found = [p for p in run_procedures(run) if p != "decompose"]
        return found or (["ground"] if state == "GROUND" else ["debug"])

    def code_text(self, state: str) -> str:
        """The task of the direct encoding: the attempts, the last wrong encoding, and the searches to make or not repeat."""
        keywords = self.searched("direct") if state != "ANALYZE" else []
        return prompt("agent", "subject_encoding", attempts=self.attempts("direct"), searched_before=bool(keywords),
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
        """The encodings of a phase (direct)."""
        return [k for k in self.folder.encodings() if self.folder.encoding_info(k).get("phase") == where]

    def last_run(self, where: str) -> dict | None:
        """The run of the encoding the steps of a phase work on: the last one, or the one kept when the last was worse
        (restored); None when there is none."""
        mine, back = self.written(where), self.restored(where)
        return self.folder.run(back[1] if back else mine[-1]) if mine else None

    def restored(self, where: str) -> tuple[int, int] | None:
        """(the last encoding of a phase, the one kept) when the last, a failed attempt, is right on fewer instances
        than the one kept: the next step works on the one kept, not on a worse change. Not while a clingo error of the
        last is being fixed (FIX)."""
        mine, kept = self.written(where), self.folder.kept()
        if not mine or kept not in mine or kept == mine[-1] or self.errors.get(where, 0):
            return None
        return mine[-1], kept

    def last_fields(self, where: str) -> dict:
        """The fields of last_wrong.md: the last encoding of a phase, when it ran with wrong results."""
        run = self.last_run(where)
        if not run or run["status"] != "wrong":
            return {"last_wrong": False, "went_back": False}
        k, back = run["encoding"], self.restored(where)
        return {"last_wrong": True, "path": f"encodings/encoding_{k}.lp", "run_path": f"runs/encoding_{k}.json", "report": runner.report(run),
                "went_back": bool(back), "worse": str(back[0]) if back else "", "kept": str(k)}

    def searched(self, where: str) -> list[str]:
        """The keywords searched in a phase, when none of its encodings applies a library template."""
        mine = [self.folder.encoding_info(k) for k in self.written(where)]
        if any(t.startswith(("@dumbo/", "@lib/")) for i in mine for t in i.get("templates", [])):
            return []
        calls = [read(m.get("content") or "", [SearchTemplates]) for i in mine if i.get("conversation")
                 for m in self.folder.read(i["conversation"]) or [] if m.get("role") == "assistant"]
        return list(dict.fromkeys(c.keywords.strip() for c in calls if c and c.keywords.strip()))

    def system(self) -> str:
        """The system prompt, with the tools of ANALYZE and PLAN: no ASP, it comes in the task of a code step."""
        return prompt("agent", "system", tools=listed(READ_TOOLS))

    # ------------------------------------------------------------ the conversation of a step

    def step(self, where: str, state: str, subject: str, answer: type[Answer]) -> tuple[Answer | None, str, str]:
        """One conversation on the encoding (where), from a step. WRITE, FIX, DEBUG and GROUND share one history, which
        goes on from the analysis (when this run wrote the plan: else from the system prompt); DECOMPOSE
        starts its own, on the portion alone. The answer (None when there is none), the step it ended in, the path of
        the saved conversation."""
        self.state(where, state)
        before = self.histories.get(where) if state in SHARED else None
        planning = self.planning.get(where) if state in SHARED and not before else None
        if before:  # a code step after another: the same history, then the files now, its subject and what it asks
            messages = before + [{"role": "user", "content": self.told(where, state, subject, plan=False) + self.decide(where, state)}]
        elif planning:  # the first code step after the plan: the analysis, then the step with the plan
            messages = planning + [{"role": "user", "content": self.told(where, state, subject) + self.decide(where, state)}]
        else:
            messages = self.opening(where, state, subject)
        call, state = self.converse(where, state, messages, answer)
        if state in SHARED:
            self.remember(where, before or planning or messages[:1], subject if before else self.told(where, "WRITE", subject, files=False), call, messages)
        return call, state, self.folder.save_conversation(where, messages)

    def remember(self, where: str, before: list[dict], subject: str, call, messages: list[dict]) -> None:
        """The history the next code step on where starts from: the one before (the system prompt the first time), then
        this step's subject and its answer; the instructions of the step and its tool calls are left out."""
        answered = messages[-1] if isinstance(call, Answer) and messages[-1].get("role") == "assistant" else None
        kept = {k: v for k, v in answered.items() if k in ("role", "content")} if answered else None
        self.histories[where] = before + ([{"role": "user", "content": subject}, kept] if kept else [])

    def converse(self, where: str, state: str, messages: list[dict], answer: type[Answer],
                 until: str | None = None) -> tuple[Answer | None, str]:
        """The turns of the LLM until it answers or stops at until; at most TOOL_CALLS tool calls per step. A tool call
        naming another allowed step moves the conversation there. The answer (or None) and the step it ended in."""
        calls, reads, llm = 0, Counter(), self.llm  # reads: how many times the step read each file with cat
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
            paths = self.unread(read_in(messages))  # a file whose text is in the conversation is out of reach
            classes = tools(state) if state == "ANALYZE" else ([] if last else tools(state)) + [answer]  # ANALYZE: commands only
            classes = [c for c in classes if c is not Cat or paths["cat"]]
            with llm.tagged(where=where, state=state):  # the usage of the turn (support/stats.py)
                call = self.turn(llm, messages, classes, "last (answer only)" if last else str(calls + 1), self.steps(where, state), state, paths)
            if isinstance(call, Answer) or (call is None and last):
                return call, state
            calls += 1
            if call is None:
                messages.append({"role": "user", "content": UNREAD})
                continue
            with llm.tagged(where=where, state=state):
                result = self.execute(call, llm, reads)
            messages.append({"role": "user", "content": f"Result of {call.tool}:\n{result}"})
            moved = self.moved(where, state, call.next_step)
            if moved != state:  # PLAN counts its calls again; the other moves go on counting
                state, calls = moved, 0 if moved == "PLAN" else calls
                self.state(where, state, "the model moved")
                messages.append({"role": "user", "content": self.decide(where, state)})
                if state == until:
                    return None, state

    def opening(self, where: str, state: str, subject: str) -> list[dict]:
        """The history a step starts from: the system prompt and one message with the files, the subject, the plan and
        what the step asks."""
        text = self.told(where, state, subject) + self.decide(where, state)
        return [{"role": "system", "content": self.system()}, {"role": "user", "content": text}]

    def told(self, where: str, state: str, subject: str, plan: bool = True, files: bool = True) -> str:
        """The start of a step's message: the files of the folder now, the subject, and the plan (not in ANALYZE and
        PLAN), with the interfaces of the templates of the library it names (PLAN's search results stay in PLAN's
        conversation)."""
        written = self.plan(where) if plan and state not in ("ANALYZE", "PLAN") else ""
        named = self.named(written)
        return ((f"The files of the problem folder (your memory), as they are now:\n{self.folder.listing(FILES)}\n\n" if files else "") +
                f"{subject}\n" + (prompt("agent", "your_plan", notes=notes_of(where), written_plan=written, named_templates=bool(named),
                                          interfaces=catalogue(named)) if written else ""))

    def named(self, plan: str) -> list:
        """The templates of the library a plan names, by the name they are applied with (the longest, where two names
        start at the same place): their interfaces go under the plan, as search_templates gives them."""
        by_call = {t.call.lower(): t for t in self.library}
        if not plan or not by_call:
            return []
        names = "|".join(re.escape(c) for c in sorted(by_call, key=len, reverse=True))
        found = re.findall(rf"(?:{names})(?!\w)", plan, re.IGNORECASE)
        return [by_call[c] for c in dict.fromkeys(f.lower() for f in found)]

    def attempts(self, where: str) -> str:
        """The attempts of the encoding and its failures since its last plan."""
        return self.folder.attempts_text(where, self.since.get(where, 0))

    def plan(self, where: str) -> str:
        """The plan of the encoding (notes/<where>.md); "" when there is none."""
        file = self.folder.path / notes_of(where)
        return file.read_text(encoding="utf-8").strip() if file.exists() else ""

    def steps(self, where: str, state: str) -> tuple[str, ...]:
        """The steps a message may name in a step (MOVES)."""
        if state in MOVES:
            return MOVES[state]
        return MOVES["CODE AFTER A FAILURE" if state in ("DEBUG", "GROUND") or self.folder.failures(where) else "CODE"]

    def moved(self, where: str, state: str, proposed: str) -> str:
        """The step a tool call moves to: the one proposed, when allowed and a step of work (never DONE)."""
        return proposed if proposed in self.steps(where, state) and proposed in WORK else state

    def turn(self, llm: LLM, messages: list[dict], classes: list[type[Call]], label: str, steps: tuple[str, ...],
             state: str, paths: dict | None = None) -> Call | None:
        """One message of the LLM in two calls: first free (no schema), with reasoning at THINK, as much as the model
        wants (no limit of tokens), where it says in plain words what it does; then, without reasoning, that message as
        one JSON object under the schema (some models, as mistral, do not reason at all under a schema). Its call (None
        when unreadable). paths: the paths cat and grep may still give. When the first says nothing (all reasoning), the
        second starts from that reasoning. The message kept is the JSON one, with the reasoning and the words of the
        first as its reasoning; it counts as one turn. state: the step it is in, the next step of a native tool call
        that names none."""
        progress.step("llm", f"turn {label}: waiting for the LLM", status="waiting", turn=label)
        progress.bind()  # the events of the streamed answer (core/llm.py) are of this run
        start, tokens = time.time(), getattr(llm, "tokens", 0)
        schema = restricted(schema_of(classes, steps), paths or {})
        free = native_call(llm.chat(messages, think=level_of(llm)), state)
        reasoning = (free.get("thinking") or free.get("reasoning_content") or "").strip()
        words = (free.get("content") or "").strip()
        if words:
            told = [{"role": "user", "content": prompt("agent", "as_json", words=words)}]
        else:  # it reasoned and said nothing: the message from that reasoning
            self.folder.event("error", f"turn {label}: an empty answer, written from its reasoning "
                                       f"({len(reasoning)} characters of reasoning; not counted)")
            told = [{"role": "user", "content": prompt("agent", "empty_answer", reasoning=reasoning)}] if reasoning else []
        message = native_call(llm.chat(messages + told, think="false", schema=schema), state)
        message |= {"thinking": "\n\n".join(t for t in (reasoning, words) if t)} if reasoning or words else {}  # kept as its reasoning
        messages.append(message)
        call = read(message.get("content") or "", classes)
        progress.step("llm", f"turn {label}: answered ({call.tool if call else 'unreadable'}, next step {call.next_step if call else '-'})",
                      status="answered", turn=label, tokens=getattr(llm, "tokens", 0) - tokens, seconds=progress.since(start))
        return call

    # ------------------------------------------------------------ the execution of a tool call

    def execute(self, call: Call, llm: LLM, reads: Counter | None = None) -> str:
        """The result of a tool call (a repeated call runs again). A file read again with cat says how many times the
        step has read it (reads: the counts of the step), and every cat ends with the checklist of the files it has read."""
        args = call.model_dump(exclude={"tool", "next_step"})
        progress.step("tool", f"{call.tool}: {args.get('code') or args.get('keywords') or json.dumps(args)}", tool=call.tool)
        with llm.timed("tool", tool=call.tool):
            if isinstance(call, Pieces):  # PLAN: the pieces found, without how a template is applied
                result = self.search(call.keywords) if call.keywords.strip() else "give some keywords, comma separated"
            else:
                result = self.tool(call.tool, args)
        if isinstance(call, Cat) and reads is not None:
            path = call.path.strip().removeprefix("./")
            reads[path] += 1
            n = reads[path]
            result = f"(you have read this file {n} times in this step)\n{result}" if n > 1 else result
            result = f"{result.rstrip()}\n\n{self.checklist(reads)}"
        progress.step("result", f"{call.tool}: {result}", tool=call.tool)
        self.folder.event("tool", f"{call.tool} {json.dumps(args, ensure_ascii=False)[:300]}", tool=call.tool, result=result[:500], echo=False)
        return result

    def files(self) -> list[str]:
        """The files of the folder the agent sees, now."""
        return [str(f.relative_to(self.folder.path)) for f in sorted(self.folder.path.rglob("*")) if f.is_file() and self.folder.visible(f)]

    def unread(self, reads: Counter) -> dict[str, list[str]]:
        """The paths a step may still give, by tool: cat the files it has not read; grep those, its folders, or ""
        (all)."""
        files = self.files()
        folders = sorted({str(Path(f).parent) for f in files if Path(f).parent != Path(".")})
        return {"cat": [f for f in files if not reads[f]], "grep": [""] + folders + files}

    def checklist(self, reads: Counter) -> str:
        """The files of the folder now, each [x] when the step has read it with cat (its text is above), else [ ]."""
        files = self.files()
        return ("Files read in this step ([x]: its text is above, do not read it again):\n" +
                "\n".join(f"[{'x' if reads[f] else ' '}] {f}" for f in files))

    def tool(self, name: str, args: dict) -> str:
        """The text result of a tool; errors are results too."""
        try:
            text = getattr(self, f"tool_{name}")(**args)
        except (OSError, ValueError, re.error) as e:
            return f"error: {e}"
        return text if len(text) <= RESULT_CHARS or name == "cat" else text[:RESULT_CHARS] + "\n... (cut)"

    @staticmethod
    def shown(file: Path) -> str:
        """A file as cat and grep show it."""
        return file.read_text(encoding="utf-8", errors="replace")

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
        if root != self.folder.path and not self.folder.visible(root):  # a hidden file named, as .checker
            return f"there is no file {path} (see the files of the folder)"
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
        lines += [f"error: {located(result['error'], code)[0]}"] if result["error"] else []
        lines += [f"clingo says: {m}" for m in result["messages"][:10]]
        lines += [f"answer sets (at most {MODELS}, the optimal ones when it optimizes):\n{shorten(result['answers'][-MODELS:], ATOMS)}"] if result["answers"] else []
        return "\n".join(lines)

    def clingo_run(self, code: str, instance: str) -> dict | str:
        """clingo on code, its templates expanded, with an instance's facts; a text when it cannot run (also when it
        applies a hidden template)."""
        if refused := hidden_error(code, self.hidden) or directive_error(code):
            return refused
        program, error, _ = expand(code)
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
    """The procedures of a step (core/prompts/agent/procedure_<name>.md)."""
    return "\n\n".join(prompt("agent", f"procedure_{n}").strip() for n in dict.fromkeys(names))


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
    """DECOMPOSE when the grounding takes too long, GROUND when the solving does, DEBUG when a run is wrong otherwise,
    else otherwise."""
    for name in ("decompose", "ground", "debug"):
        if name in procedures:
            return name.upper()
    return otherwise


def run_procedures(run: dict | None) -> list[str]:
    """The procedures of a wrong run: decompose (the grounding takes too long), ground (the solving does), debug
    (wrong); none otherwise."""
    if not run or run.get("status") != "wrong":
        return []
    errors = [e for i in run.get("instances", {}).values() for e in i.get("errors", [])]
    grounding = [e for e in errors if decomposition.GROUNDING in e]
    solving = [e for e in errors if "takes more than" in e and e not in grounding]
    return ((["decompose"] if grounding else []) + (["ground"] if solving else [])
            + (["debug"] if len(grounding) + len(solving) < len(errors) else []))


def spans_text(portion: decomposition.Portion) -> str:
    """The lines of a portion: 3-5, 9."""
    return ", ".join(f"{a}-{b}" if b > a else str(a) for a, b in portion.spans)


def error_procedures(result: dict) -> list[str]:
    """The procedures of an encoding that does not run: templates for a template call, else fix (and templates
    when the error is inside a template)."""
    error = result.get("error", "")
    if re.search(r"dumbo-asp cannot expand|__apply_template__ calls are not ended|there is no template", error):
        return ["templates"]
    return ["fix"] + (["templates"] if result.get("templates") else [])
