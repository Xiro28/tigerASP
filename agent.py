"""tigerASP, branch ast: the agent on the folder of a problem, up to an encoding (tiger solve FOLDER).

Every message of the LLM is one JSON object (the classes below): a tool call or the answer, each with next_step,
the step the model wants next. The code is never written as ASP text: each requirement of the plan is a block of rules
in JSON (core/blocks.py), from which the framework writes the ASP and the same rules in words. The steps:
    ANALYZE    read the folder, commands only; then PLAN
    PLAN       the plan, a spec (core/spec.py, notes/direct.md): predicates and atomic requirements, each with the piece of
               the library that does it, when one does; never back to ANALYZE
    BLOCK      the rules of one requirement, in the order of the spec; the framework checks them (core/blocks.py: the
               fields of each rule, clingo on each rule alone, the predicates against the spec and the blocks before),
               then runs the blocks so far on the instances (they must ground in time and keep an answer set, with the
               output the instance must give forced): what fails goes back to the same conversation; a block that
               still fails after BLOCK_TRIES answers is split
    SPLIT      a requirement split into smaller ones (R3 -> R3.1, R3.2, ...), going on from the conversation of ANALYZE
               and PLAN; their blocks are written by BLOCK in its place
    (run)      when every requirement has its block, the whole encoding runs on the instances
    DEBUG      wrong results: an attempt; it answers the blocks it changes
    GROUND     the grounding or the solving takes too long: an attempt; it answers the blocks it changes
    DONE       right
    STOP       out of attempts: the best encoding is kept
A requirement the evidence of two wrong runs in a row points to (core/blame.py) is split too. Tables: MOVES (what the
model may name in a conversation) and AFTER_RUN (where the state machine of core/fsm.py goes after a step). Settings
are environment variables (the LLM's: core/llm.py)."""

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

from pydantic import BaseModel, ConfigDict, Field, ValidationError


from core import blame as blaming, blocks as coded, spec as specs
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
ERROR_FIXES = int(env("ERROR_FIXES", "3"))  # answers with issues fixed in a row (spec, block, split): not attempts
BLOCK_TRIES = int(env("BLOCK_TRIES", "3"))  # answers of a block that fail its check on the instances; then it is split
MAX_DEPTH = int(env("MAX_DEPTH", "2"))  # splits of a requirement into smaller ones, at most (R3 -> R3.1 -> R3.1.1)
RESULT_CHARS = int(env("RESULT_CHARS", "6000"))  # a tool result longer than this is cut (not cat's)
CAT_CHARS = int(env("CAT_CHARS", "20000"))  # cat gives a file whole up to this
TOOL_GROUND = int(env("TOOL_GROUND", "30"))  # seconds of grounding of a run of the tools
TOOL_SOLVE = int(env("TOOL_SOLVE", "30"))  # seconds of solving of a run of the tools
# Every turn may reason (at THINK), as Claude Code's adaptive thinking, as much as the model wants (no limit of tokens);
# ANALYZE, PLAN and SPLIT reason in plain words: a system prompt without ASP, no clingo; PLAN and SPLIT search the
# templates as pieces of code that solve parts of problems; ASP (tools, templates, rules) comes in the task of a code step.
REMINDED = ("BLOCK", "DEBUG", "GROUND")  # the steps whose message has the whole clingo reminder
MODELS, ATOMS = 3, 80  # answer sets shown by the tool clingo, atoms shown of each
LIBRARY = ROOT / "core" / "library" / "templates.yaml"
SUPPLEMENTARY = env("LIBRARY_SUPPLEMENTARY", "on") != "off"  # the supplementary templates (@lib/) too ("off": dumbo-asp's only)
WORK = ("ANALYZE", "PLAN", "BLOCK", "SPLIT", "DEBUG", "GROUND")  # the steps a tool call can move to
CODE = ("BLOCK", "DEBUG", "GROUND")  # the steps that write rules
PLAIN = ("ANALYZE", "PLAN", "SPLIT")  # the steps in plain words, without clingo

# The steps a message may name, from the step it is in: only DEBUG and GROUND move to each other; after an answer the
# framework decides.
MOVES = {"ANALYZE": ("ANALYZE", "PLAN"),
         "PLAN": ("PLAN",),  # its answer ends it, and never back to ANALYZE
         "SPLIT": ("SPLIT",),
         "BLOCK": ("BLOCK", "DONE"),
         "DEBUG": ("DEBUG", "GROUND", "DONE"),
         "GROUND": ("GROUND", "DEBUG", "DONE")}
# Where the state machine (core/fsm.py) may go after a step on the code.
AFTER_RUN = ("BLOCK", "SPLIT", "DEBUG", "GROUND", "DONE", "STOP")
ENDS = ("DONE", "STOP")  # right; out of attempts
ACT = {"BLOCK": "Write the rules of this requirement, following your plan",  # what each step asks, before its procedure
       "DEBUG": "Find the block at fault and fix it: the code must be right on every case",
       "GROUND": "Make its grounding smaller and its solving faster, and fix what is wrong: it must be right, and in time, on every case"}
ANSWER = {"BLOCK": {"it": "the rules", "field": '"rules": all the rules of this block, each one JSON object;'},
          "DEBUG": {"it": "your change", "field": '"blocks": only the blocks you change, each with its id and all its '
                                                  'rules (they take the place of the block); a new id adds a requirement, '
                                                  'with its text;'}}
ANSWER["GROUND"] = ANSWER["DEBUG"]
LAST = 'You reached the limit of tool calls: answer now, with "tool": "answer", with what you have.'
READ_ONCE = ("Not read: you have already read {path} in this step, and its text is above in this conversation. In ANALYZE "
             "each file is read once: read another file, or move to PLAN.")
UNREAD = "Your message could not be read as one JSON object (it was cut): nothing ran. Write it again, shorter."
ADAPT = ("\n\nA template whose predicates have other arguments than yours (a pair (D,X) where you have D,X, a size where "
         "you have another number) still applies: rename its predicates to predicates of your own and write rules around "
         "the application that convert, before it (rel((D,X),(D,Y)) :- contact(D,X,Y).) and after it (linked(D,X,Y) :- "
         "tc((D,X),(D,Y)).). Try it with clingo before you write the code it already has.")
APPLY = ("\n\nA template is applied, not read: a rule of type template with its name as above and the renaming of its "
         "predicates onto yours does what it says; its code is not needed (cat and grep do not read it).")
LIBRARY_NAME = re.compile(r"@(dumbo|lib)/")  # a template of the library named in a text
FILES = {  # what each kind of file of the folder holds, said in the list of the files at the start of a step
    "problem.md": "the problem",
    "instances": "the instances, <name>.lp (facts), and <name>.expected, what an instance must give (UNSAT when it has "
                 "no answer set), when it is known",
    "blocks": "the blocks of the encoding: blocks.json (the rules of each requirement, as you answered them), program.lp "
              "(the encoding they make, as clingo reads it), program.md (the same rules in words), R<n>.json (the "
              "answers of a block and how each was checked)",
    "encodings": "the encodings run so far, encoding_K.lp, numbered; encoding_K.json: what each one tried",
    "runs": "how each encoding ran on the instances, encoding_K.json: per instance the outcome, what went wrong, the "
            "seconds of grounding and solving, the ground rules, the ground rules counted by origin (a template of "
            "the library, the encoding's own rules, the instance), and the rules of the encoding that make the most "
            "ground rules, with their lines",
    "failures.json": "the failed attempts (wrong results, or errors not fixed), and what they tried",
    "notes": "your plan (direct.md, and spec.json as the framework read it): what the later steps on the code start from",
}
INSTANCE = "the name of an instance (e.g. c1 for instances/c1.lp), or empty for none"

# ---------------------------------------------------------------- the tool calls

Step = Literal["ANALYZE", "PLAN", "SPLIT", "BLOCK", "DEBUG", "GROUND", "DONE"]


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
    the framework (blocks/, encodings/, runs/, failures.json)."""
    tool: Literal["echo"]
    path: str = Field(description="its path in the folder")
    text: str = Field(description="the whole content")


class Clingo(Call):
    """Run ASP code with clingo on an instance (templates applied with __apply_template__ are expanded by dumbo-asp
    first): status, answer sets, errors, seconds, ground rules."""
    # The fields in the order they run, all written (empty when not needed): the grammar of the server writes them in
    # the order of the schema, and with code before path a call that began with the file could no longer add code
    # (on 2026-12-21, on hashi, the same call without code 11 times in a row).
    model_config = ConfigDict(json_schema_extra={"required": ["tool", "next_step", "path", "code", "instance"]})
    tool: Literal["clingo"]
    path: str = Field("", description="a file of the folder with code (blocks/program.lp: the blocks so far), run "
                                      "before the code; empty for none")
    code: str = Field("", description="the ASP code; empty for none")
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


class Rules(Answer):
    """Your answer, which ends the step: the rules of the block."""
    strategy: str = Field(description="what the rules do, in one line")
    rules: list[coded.Rule] = Field(description="all the rules of the block, each one JSON object")


class Revised(Answer):
    """Your answer, which ends the step: the blocks that fix the encoding."""
    strategy: str = Field(description="what your change does, in one line")
    requirement: str = Field(description="the requirement of your plan (R1, R2, ...) whose rules were wrong: the one this answer fixes")
    blocks: list[coded.Block] = Field(description="only the blocks you change, each with all its rules (they take the "
                                                  "place of the block); a new id adds a requirement, with its text")


class Parts(Answer):
    """Your answer, which ends the step: the requirement split into smaller ones."""
    predicates: list[specs.Predicate] = Field(description="only the new predicates the smaller requirements need, aux; "
                                                          "[] when they need none")
    requirements: list[specs.Requirement] = Field(description="the smaller requirements, which take its place: R3.1, "
                                                              "R3.2, ... for R3, each after those it reads from")


class Pieces(Call):
    tool: Literal["search_templates"]
    keywords: str = Field(description="keywords of the part of the problem, comma separated")


Pieces.__doc__ = PIECES


READ_TOOLS = [Cat, Grep, Echo]  # the tools of ANALYZE and PLAN, the only ones of the system prompt
ASP_TOOLS = [Clingo, SearchTemplates]  # the tools a code step adds, in its task


def tools(state: str | None) -> list[type["Call"]]:
    """The tools of a step: ANALYZE only reads, PLAN and SPLIT also search the templates as pieces of code (Pieces), a
    code step adds clingo and search_templates."""
    return READ_TOOLS if state == "ANALYZE" else READ_TOOLS + [Pieces] if state in ("PLAN", "SPLIT") else READ_TOOLS + ASP_TOOLS


def name_of(call: type[Call]) -> str:
    """The name of a tool (the constant of its "tool")."""
    return get_args(call.model_fields["tool"].annotation)[0]


def schema_of(classes: list[type[Call]], steps: tuple[str, ...] | None = None) -> dict:
    """The JSON schema of a message: one of the classes (anyOf), each an object with its "tool" constant; its
    "next_step" one of the steps (all when None). Its text fields have no length bound: a message is bounded by
    the timeout (Ollama 0.40.11 ignores a maxLength above 2000, and cuts a string at a smaller one leaving garbage)."""
    schemas = [inlined(c.model_json_schema()) for c in classes]
    if steps:
        for schema in schemas:
            schema["properties"]["next_step"]["enum"] = list(steps)
    return {"anyOf": schemas}


def restricted(schema: dict, paths: dict[str, list[str]]) -> dict:
    """A schema whose "path" of each tool named in paths is one of those paths (a file already read is out of reach)."""
    for option in schema["anyOf"]:
        tool = option["properties"]["tool"].get("const")
        if tool in paths and "path" in option["properties"]:
            option["properties"]["path"]["enum"] = paths[tool]
    return schema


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
    """The agent on one folder: its LLM, the conversation of ANALYZE and PLAN that wrote the plan, and the
    requirement to split."""

    folder: Folder
    llm: LLM
    since: dict = field(default_factory=dict)  # the failures before the last plan (not shown)
    planning: dict = field(default_factory=dict)  # the conversation of ANALYZE and PLAN up to the plan (SPLIT goes on from it)
    start: dict = field(default_factory=dict)  # the last encoding before the plan
    splitting: dict = field(default_factory=dict)  # the requirement SPLIT splits
    unsplit: set = field(default_factory=set)  # the requirements whose split failed: never split again
    blocks_history: dict = field(default_factory=dict)  # the history the blocks of a plan share (write_block)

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
        """The encoding, once: its blocks, until it runs, right or wrong."""
        if not self.plan("direct"):
            self.planned("direct", self.subject_task())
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
            self.planned("direct", self.subject_task())
            return "BLOCK"

        def attempted(k: int, result: dict) -> str | None:
            self.failed(k, result, "direct")
            if len(self.folder.failures("direct")) < MAX_ATTEMPTS:
                return None
            self.folder.event("decision", f"{MAX_ATTEMPTS} attempts failed: stop")
            return "STOP"

        return self.coding("direct", attempted, None if self.plan("direct") else plan)[1]

    def coding(self, where: str, attempted, plan=None) -> tuple[str, int | None]:
        """The steps on the encoding on the state machine, from PLAN (when plan is given) or from the step after its
        last run: BLOCK writes the blocks still missing (or goes to SPLIT), then the whole encoding runs; DEBUG and
        GROUND change blocks, and it runs again; SPLIT goes back to BLOCK. attempted(k, result) chooses where a failed
        attempt goes (None: where the run says). The end it stops in (ENDS) and the last encoding."""
        last = None

        def judged(k: int, result: dict) -> str:
            nonlocal last
            last = k
            following, attempt = self.corrected(where, k, result)
            return (attempted(k, result) or following) if attempt else following

        def block() -> str:
            return self.blocked(where) or judged(*self.assembled(where, "BLOCK", "the blocks of the plan"))

        def split() -> str:
            self.split(where)
            return "BLOCK"

        steps = [State("BLOCK", block, AFTER_RUN), State("SPLIT", split, ("BLOCK",))]
        steps += [State(s, partial(lambda s: judged(*self.revised(where, s)), s), AFTER_RUN) for s in ("DEBUG", "GROUND")]
        fsm = FSM().add_states(steps + [State(e) for e in ENDS])
        if plan:
            fsm.add_state(State("PLAN", plan, ("BLOCK",)))
        end = fsm.run("PLAN" if plan else self.start_state(where))
        if end != "STOP":
            self.state(where, end)
        return end, last

    def corrected(self, where: str, k: int, result: dict) -> tuple[str, bool]:
        """The step after a run, and whether it is a failed attempt: right, DONE; wrong (with the requirements its run
        points to, core/blame.py) or not running, an attempt: SPLIT, GROUND or DEBUG."""
        if result["status"] == "correct":
            return "DONE", False
        if result["status"] == "wrong":
            result["blame"] = self.blamed(where, k, result)
            self.folder.save_run(k, result)
            if result["blame"]["requirements"]:
                self.folder.event("blame", f"encoding {k} points to {', '.join(result['blame']['requirements'])} ({result['blame']['how']})",
                                  encoding=k, **result["blame"])
        return self.after(result, where), True

    def blamed(self, where: str, k: int, result: dict) -> dict:
        """The requirements a wrong run points to (core/blame.py); the blocks changed since the last wrong run count
        only for an encoding that changed it (not one assembled by BLOCK)."""
        earlier = [j for j in self.written(where) if self.start.get(where, 0) < j < k and (self.folder.run(j) or {}).get("status") == "wrong"]
        info = self.folder.encoding_info(k)
        before = self.folder.encoding(earlier[-1]) if earlier and info.get("state") != "BLOCK" else None
        instances = self.folder.instances()
        return blaming.suspects(self.folder.encoding(k), result, before, instances, {n: self.folder.expected(n) for n in instances},
                                info.get("requirement"))

    def to_split(self, where: str) -> str | None:
        """The requirement to split: one the last two wrong runs since the plan (and since the last split) both point
        to, the first in the order of the encoding, when it can still be split; None when there is none."""
        mine = [k for k in self.written(where) if k > max(self.start.get(where, 0), self.split_at(where))]
        wrong = [r for r in (self.folder.run(k) or {} for k in mine) if r.get("status") == "wrong"]
        if len(wrong) < 2:
            return None
        both = set(wrong[-2].get("blame", {}).get("requirements", [])) & set(wrong[-1].get("blame", {}).get("requirements", []))
        order = blaming.blocks(self.folder.encoding(wrong[-1]["encoding"]))
        return next((r for r in order if r in both and self.splittable(r)), None)

    def split_at(self, where: str) -> int:
        """The last encoding before the last split (0 when there was none)."""
        return max((e.get("encoding", 0) for e in self.history("split")), default=0)

    def splittable(self, id: str) -> bool:
        """A requirement can be split: not too deep, and not one whose split failed."""
        return specs.depth(id) < MAX_DEPTH and id not in self.unsplit

    def start_state(self, where: str) -> str:
        """The step the encoding starts in after its plan: BLOCK while a requirement has no block (and when there is no
        run yet), else the one after its last run."""
        run = self.last_run(where)
        if self.missing() or not run or run.get("status") == "correct":
            return "BLOCK"
        return self.after(run, where)

    def after(self, run: dict | None, where: str = "direct") -> str:
        """The step after a failed run: SPLIT when the last two wrong runs point to the same requirement, else GROUND
        (the grounding or the solving too long) or DEBUG (wrong, or it does not run)."""
        if run and run.get("status") == "wrong" and (part := self.to_split(where)):
            self.splitting[where] = part
            self.folder.event("decision", f"{where}: the last two wrong runs point to {part}: it is split", part=part)
            return "SPLIT"
        return state_of(run_procedures(run), "DEBUG")

    def failed(self, k: int, result: dict, phase: str) -> None:
        """Record encoding k as a failed attempt."""
        strategy = self.folder.encoding_info(k).get("strategy") or "-"
        self.folder.add_failure(f"encoding {k}, {strategy} -> {runner.summary(result)}", phase, k)

    def state(self, where: str, state: str, why: str = "") -> None:
        """A step of a piece of code, as an event for the page."""
        self.folder.event("state", f"{where}: {state}" + (f" ({why})" if why else ""), state=state, where=where)

    def history(self, kind: str) -> list[dict]:
        """The events of a kind in the history of the folder."""
        file = self.folder.path / "history.jsonl"
        lines = file.read_text(encoding="utf-8").splitlines() if file.exists() else []
        return [e for e in map(json.loads, lines) if e.get("kind") == kind]

    # ------------------------------------------------------------ the plan

    def planned(self, where: str, subject: str) -> str:
        """ANALYZE, then the plan, a spec, written in notes/<where>.md (and notes/spec.json). The framework checks the
        spec (core/spec.py): its issues go back to PLAN in the same conversation, which answers again; an answer without
        a plan starts again from the analysis. 1 + ERROR_FIXES tries in all, each with its seed; after them the last spec
        is kept with its issues. The analysis and the plan kept are what the later steps go on from (planning): the plans
        before it, their issues and the tool calls of PLAN are left out. A new plan starts with no blocks.
        The failures shown from then on are those after it."""
        self.start[where] = max(self.written(where), default=0)
        history = self.analyzed(where, subject)
        messages, kept, answered, n = list(history), None, None, 0
        while n <= ERROR_FIXES:
            n += 1
            if n > 1:
                self.state(where, "PLAN", f"plan {n}")
            with seeded(self.llm, n - 1):
                answer, _ = self.converse(where, "PLAN", messages, Planned)
            self.folder.save_conversation(f"{where}_plan_{n}", messages)
            if not isinstance(answer, Planned):
                self.folder.event("error", f"{where}: plan {n} has no plan: another one is asked")
                messages = list(history)
                continue
            kept, answered, found = answer, messages[-1], self.spec_issues(answer)
            if not found:
                break
            self.folder.event("error", f"{where}: the spec of plan {n} has {len(found)} issues" +
                              (": it is asked again" if n <= ERROR_FIXES else ": it is kept as it is"), issues=found)
            messages.append({"role": "user", "content": prompt("agent", "spec_issues", issues="\n".join(f"- {i}" for i in found))})
        if kept:
            self.save_spec(where, specs.Spec(predicates=kept.predicates, requirements=kept.requirements, notes=kept.notes))
            self.save_blocks({})
            self.blocks_history.pop(where, None)  # a new plan: its blocks start a new history
            self.planning[where] = history + [{"role": "assistant", "content": answered["content"]}]  # the plan kept, not the rounds that fixed it
        self.since[where] = len(self.folder.failures(where))
        plan = self.plan(where) if kept else ""
        self.folder.event("step", f"{where}: " + (f"the plan is written in {notes_of(where)}" if plan else "no plan"))
        return plan

    def spec_issues(self, spec) -> list[str]:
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

    def spec(self) -> specs.Spec:
        """The plan as the framework keeps it (notes/spec.json); an empty one when there is none."""
        return specs.Spec.model_validate(self.folder.read("notes/spec.json") or {})

    def save_spec(self, where: str, spec: specs.Spec) -> None:
        """Save a spec, its requirements in the order of the code: notes/spec.json and notes/<where>.md."""
        spec = specs.ordered(spec)
        self.folder.write("notes/spec.json", spec.model_dump_json(indent=1))
        self.folder.write(notes_of(where), specs.text(spec, spec.notes))

    # ------------------------------------------------------------ the blocks

    def blocks(self) -> dict[str, list[coded.Rule]]:
        """The rules of each requirement written so far (blocks/blocks.json)."""
        found = self.folder.read("blocks/blocks.json") or {}
        return {id: [coded.Rule.model_validate(r) for r in rules] for id, rules in found.items()}

    def save_blocks(self, found: dict[str, list[coded.Rule]]) -> None:
        """The blocks, and the encoding they make so far (blocks/program.lp, and its words in program.md): the next
        block tries its rules with it. Until 2026-12-21 program.lp was written only when the whole encoding ran, and on
        hashi each block opened by reading it in vain, tried its rules without the blocks before, or wrote it itself."""
        self.folder.write("blocks/blocks.json", json.dumps({id: [r.model_dump() for r in rules] for id, rules in found.items()}, indent=1))
        spec = self.spec()
        layout = self.layout(found, spec)
        self.folder.write("blocks/program.lp", coded.program_asp(layout) if layout else "")
        self.folder.write("blocks/program.md", coded.program_cnl(layout, coded.meanings(spec)) + "\n")

    def layout(self, found: dict | None = None, spec: specs.Spec | None = None) -> list[tuple[str, str, list]]:
        """The blocks in the order of the spec: (id, text, rules), only the requirements with a block."""
        found, spec = self.blocks() if found is None else found, spec or self.spec()
        return [(r.id, r.text, found[r.id]) for r in spec.requirements if r.id in found]

    def missing(self) -> list:
        """The requirements of the spec without a block, in order."""
        found = self.blocks()
        return [r for r in self.spec().requirements if r.id not in found]

    def before(self, id: str, found: dict | None = None, spec: specs.Spec | None = None) -> dict[str, str]:
        """What the blocks before requirement id define: name/arity -> requirement."""
        defined = {}
        for other, _, rules in self.layout(found, spec):
            if other == id:
                break
            defined |= {s: other for s in coded.defined(rules) if s not in defined}
        return defined

    def blocked(self, where: str) -> str | None:
        """BLOCK: the blocks still missing, one by one, in order; SPLIT when one fails and can be split, else None (all
        written: the encoding runs)."""
        for requirement in self.missing():
            if not self.write_block(where, requirement) and self.splittable(requirement.id):
                self.splitting[where] = requirement.id
                self.folder.event("decision", f"{where}: the block of {requirement.id} still fails: it is split", part=requirement.id)
                return "SPLIT"
        return None

    def write_block(self, where: str, requirement) -> bool:
        """The conversation of one block, after the history the blocks of the plan share (remember_block): its answer is checked (issues: back to the same conversation, up to
        ERROR_FIXES in a row), then run with the blocks before it on the instances (a failure: back to the same
        conversation, up to BLOCK_TRIES). The last answer is the block, also when it fails. False only when its check on
        the instances still fails (a reason to split); issues left after ERROR_FIXES are not: the run of the encoding
        judges them. A check that points only to blocks before it passes: the run of the whole encoding judges them."""
        id = requirement.id
        self.state(where, "BLOCK", id)
        subject = self.block_subject(where, requirement)
        first = where not in self.blocks_history
        before = self.blocks_history.get(where) or (list(self.planning[where]) if self.planning.get(where) else None)
        messages = (before + [{"role": "user", "content": self.told(where, "BLOCK", subject, plan=first) + self.decide(where, "BLOCK")}]
                    if before else self.opening(where, "BLOCK", subject))
        fixes, tries, passed, rules, found = 0, 0, False, [], []
        with seeded(self.llm, len(self.folder.read(f"blocks/{id}.json") or [])):
            while True:
                answer, _ = self.converse(where, "BLOCK", messages, Rules)
                rules = answer.rules if isinstance(answer, Rules) else []
                found = self.block_issues(id, rules)
                checked = None if found else self.check_block(where, id, rules)
                self.record(id, rules, answer, found, checked)
                if checked and (checked["ok"] or (checked["requirements"] and id not in checked["requirements"])):
                    passed = True
                    break
                if found and fixes < ERROR_FIXES:
                    fixes += 1
                    messages.append({"role": "user", "content": prompt("agent", "block_issues", issues="\n".join(f"- {i}" for i in found))})
                    continue
                tries += 1
                if found or tries >= BLOCK_TRIES:
                    break
                fixes = 0
                messages.append({"role": "user", "content": prompt("agent", "block_check", requirement=id, check=coded.check_text(checked),
                                                                   words=coded.block_cnl(id, requirement.text, rules, coded.meanings(self.spec())))})
        self.folder.save_conversation(f"{where}_{id}", messages)
        self.remember_block(where, before, subject, messages, first)
        self.save_blocks(self.blocks() | {id: rules})
        said = ("passes its check" if passed else "still has issues: kept as it is, the run of the encoding judges it" if found
                else "fails its check: kept as it is")
        self.folder.event("block", f"{where}: block {id} {said}", requirement=id, passed=passed)
        return passed or bool(found)  # issues left are not a reason to split

    def remember_block(self, where: str, before: list[dict] | None, subject: str, messages: list[dict], first: bool) -> None:
        """The history the next block starts from: the one before (the first time, the conversation of ANALYZE and
        PLAN, else the system prompt), then this block's requirement (with the plan the first time) and its last answer;
        the instructions, the tool calls and the checks are left out (the next block's message says what the blocks
        before it are now)."""
        answered = next((m for m in reversed(messages) if m.get("role") == "assistant"), None)
        if not answered:
            return
        asked = subject.split("\n", 1)[0]  # the requirement, as the subject names it
        head = before or messages[:1]
        told = self.told(where, "BLOCK", asked, files=False) if first else asked
        self.blocks_history[where] = head + [{"role": "user", "content": told}, {"role": "assistant", "content": answered["content"]}]

    def read_in_planning(self, where: str) -> Counter:
        """The files ANALYZE and PLAN read with cat: their text is in the history the blocks go on from."""
        reads = Counter()
        for m in self.planning.get(where) or []:
            if m.get("role") == "assistant":
                try:
                    call = json.loads(m.get("content") or "")
                except ValueError:
                    continue
                if isinstance(call, dict) and call.get("tool") == "cat" and call.get("path"):
                    reads[call["path"]] += 1
        return reads

    def block_issues(self, id: str, rules: list, found: dict | None = None, spec: specs.Spec | None = None) -> list[str]:
        """What is wrong in the rules of a block, without running it (core/blocks.py)."""
        spec = spec or self.spec()
        return coded.issues(id, rules, spec, self.before(id, found, spec), {t.call.lower() for t in self.library})

    def check_block(self, where: str, id: str, rules: list) -> dict:
        """The blocks up to id, with these rules, on the instances (core/blocks.py): the output forced on the output
        predicates they define. When they fail, judged only where the blocks before id pass (coded.excused)."""
        found = self.blocks() | {id: rules}
        upto = []
        for block in self.layout(found):
            upto.append(block)
            if block[0] == id:
                break
        output = {f"{p.name}/{len(p.arguments)}" for p in self.spec().predicates if p.role == "output"}
        instances = self.folder.instances()
        expected = {n: self.folder.expected(n) for n in instances}

        def checked(blocks: list) -> dict:
            outputs = output & set().union(set(), *(coded.defined(r) for _, _, r in blocks))
            with self.llm.tagged(where=where, state="BLOCK"), self.llm.timed("run"):
                return coded.check(coded.program_asp(blocks), instances, expected, outputs)

        result = checked(upto)
        if result["ok"] or len(upto) < 2 or not result["instances"]:
            return result
        result = coded.excused(result, checked(upto[:-1]))  # judged only where the blocks before it pass
        if result["excused"]:
            self.folder.event("block", f"{where}: the blocks before {id} already fail on {', '.join(result['excused'])}: "
                                       f"{id} is not judged there", requirement=id)
        return result

    def record(self, id: str, rules: list, answer, issues: list[str], checked: dict | None) -> None:
        """An answer of a block and how it was checked, in blocks/<id>.json."""
        spec = self.spec()
        text = next((r.text for r in spec.requirements if r.id == id), "")
        tries = self.folder.read(f"blocks/{id}.json") or []
        tries.append({"strategy": getattr(answer, "strategy", ""), "rules": [r.model_dump() for r in rules],
                      "asp": coded.block_asp(id, text, rules), "words": coded.block_cnl(id, text, rules, coded.meanings(spec)),
                      "issues": issues, "check": checked})
        self.folder.write(f"blocks/{id}.json", json.dumps(tries, indent=1))

    def assembled(self, where: str, state: str, strategy: str, conversation: str = "", requirement: str = "") -> tuple[int, dict]:
        """The encoding the blocks make (as blocks/program.lp holds it), saved as an encoding, with its spec and blocks
        (encodings/encoding_K_blocks.json, to go back to them), and run."""
        spec, found = self.spec(), self.blocks()
        code = coded.program_asp(self.layout(found, spec))
        info = {"step": "code", "phase": where, "state": state, "strategy": strategy, "conversation": conversation,
                "templates": applied_templates(code)} | ({"requirement": requirement} if requirement else {})
        k = self.folder.add_encoding(code, info)
        self.folder.write(f"encodings/encoding_{k}_blocks.json", json.dumps(
            {"spec": spec.model_dump(), "blocks": {id: [r.model_dump() for r in rules] for id, rules in found.items()}}, indent=1))
        self.folder.event("encoding", f"encoding {k} ({state}): {strategy or '-'}", encoding=k, phase=where, state=state)
        with self.llm.tagged(where=where, state=state), self.llm.timed("run"):
            result = runner.run_encoding(self.folder, k)
        self.keep_best(where, k, result)
        return k, result

    def keep_best(self, where: str, k: int, result: dict) -> None:
        """Keep k when it is right on as many instances as the encoding kept, or more. Else the spec and the blocks go
        back to those of the encoding kept, so the next step changes the best program and not a worse one: until
        2026-12-21 they stayed as the worse change left them, and only the encoding the round ends with was the best."""
        kept = self.folder.kept()
        if kept is None or kept == k or runner.right(result) >= runner.right(self.folder.run(kept)):
            self.folder.keep(k)
            return
        saved = self.folder.read(f"encodings/encoding_{kept}_blocks.json")
        if not saved:
            return
        self.save_spec(where, specs.Spec.model_validate(saved["spec"]))
        self.save_blocks({id: [coded.Rule.model_validate(r) for r in rules] for id, rules in saved["blocks"].items()})
        self.folder.event("decision", f"{where}: encoding {k} is right on fewer instances than encoding {kept}: the blocks "
                                      f"go back to those of encoding {kept}", encoding=k, kept=kept)

    # ------------------------------------------------------------ DEBUG and GROUND: blocks changed

    def revised(self, where: str, state: str) -> tuple[int, dict]:
        """DEBUG or GROUND, after the history the blocks share (the analysis, the plan kept, each block and each step
        on the encoding before): the conversation answers the blocks it changes; their issues go back to it (up to
        ERROR_FIXES in a row); a block whose issues remain is not changed. Then the encoding runs; the history keeps
        the run it fixed and its answer."""
        self.state(where, state)
        subject, run = self.subject_program(where, state), self.last_run(where)
        before = self.blocks_history.get(where) or (list(self.planning[where]) if self.planning.get(where) else None)
        messages = (before + [{"role": "user", "content": self.told(where, state, subject, plan=False) + self.decide(where, state)}]
                    if before else self.opening(where, state, subject))
        fixes, answer, changes = 0, None, {}
        with seeded(self.llm, len(self.written(where))):
            while True:
                answer, state = self.converse(where, state, messages, Revised)
                changes = {b.id: b for b in answer.blocks} if isinstance(answer, Revised) else {}
                found = self.revision_issues(changes)
                if not any(found.values()) or fixes >= ERROR_FIXES:
                    break
                fixes += 1
                issues = [f"- {id}: {i}" for id, said in found.items() for i in said]
                messages.append({"role": "user", "content": prompt("agent", "block_issues", issues="\n".join(issues))})
        path = self.folder.save_conversation(where, messages)
        answered = next((m for m in reversed(messages) if m.get("role") == "assistant"), None)
        if before and answered:
            fixed = f"Step {state} on encoding {run['encoding']}, which ran: {runner.summary(run)}" if run else f"Step {state}"
            self.blocks_history[where] = before + [{"role": "user", "content": fixed}, {"role": "assistant", "content": answered["content"]}]
        kept = {id: b for id, b in changes.items() if not found.get(id)}
        if dropped := [id for id in changes if id not in kept]:
            self.folder.event("error", f"{where}: the blocks {', '.join(dropped)} still have issues: not changed")
        if kept:
            spec, blocks = self.changed(kept)
            self.save_spec(where, spec)
            self.save_blocks(blocks)
        strategy = answer.strategy if isinstance(answer, Revised) else ""
        return self.assembled(where, state, strategy, path, named_requirement(answer))

    def changed(self, changes: dict) -> tuple[specs.Spec, dict]:
        """The spec and the blocks with the blocks of an answer of DEBUG or GROUND in place: a new id is a new requirement,
        before the show requirements (its kind from its rules)."""
        spec, found = self.spec(), self.blocks()
        ids = {r.id for r in spec.requirements}
        for id, block in changes.items():
            found[id] = block.rules
            if id not in ids:
                types = {r.type for r in block.rules} | ({"choice"} if any(coded.CHOICE.match(coded.clean(r.head)) for r in block.rules
                                                                            if r.type == "rule") else set())
                kind = ("choice" if "choice" in types else "optimize" if "weak" in types else "show" if types == {"show"}
                        else "constraint" if types == {"constraint"} else "derived")
                new = specs.Requirement(id=id, kind=kind, text=block.text or id)
                shows = [i for i, r in enumerate(spec.requirements) if r.kind == "show"]
                spec.requirements.insert(shows[0] if shows and kind != "show" else len(spec.requirements), new)
        return spec, found

    def revision_issues(self, changes: dict) -> dict[str, list[str]]:
        """The issues of each block an answer of DEBUG or GROUND changes, with the others in place."""
        spec, found = self.changed(changes)
        issues = {id: self.block_issues(id, b.rules, found, spec) for id, b in changes.items()}
        for id, b in changes.items():
            if id not in {r.id for r in self.spec().requirements} and not b.text.strip():
                issues[id] = [f"{id} is not a requirement of your plan: a new block needs its text"] + issues[id]
        return issues

    # ------------------------------------------------------------ SPLIT: a requirement into smaller ones

    def split(self, where: str) -> None:
        """SPLIT: the requirement into smaller ones, going on from the conversation of ANALYZE and PLAN (planning),
        when there is one; the issues of the spec it makes go back to it (up to ERROR_FIXES). The new requirements take
        its place in the spec, and its block is removed: BLOCK writes theirs. When no split is right the requirement is
        never split again."""
        id = self.splitting[where]
        spec = self.spec()
        self.state(where, "SPLIT", id)
        subject = self.subject_split(where, id)
        if self.planning.get(where):  # the analysis and the plan as they were: nothing read again
            messages = list(self.planning[where]) + [{"role": "user", "content": self.told(where, "SPLIT", subject) + self.decide(where, "SPLIT")}]
        else:
            messages = self.opening(where, "SPLIT", subject)
        merged, found = None, ["no answer"]
        for n in range(1 + ERROR_FIXES):
            with seeded(self.llm, n):
                answer, _ = self.converse(where, "SPLIT", messages, Parts)
            if not isinstance(answer, Parts):
                continue
            merged = specs.split(spec, id, answer.predicates, answer.requirements)
            found = specs.split_issues(id, answer.requirements, answer.predicates, spec) + self.spec_issues(merged)
            if not found:
                break
            messages.append({"role": "user", "content": prompt("agent", "split_issues", issues="\n".join(f"- {i}" for i in found))})
        self.folder.save_conversation(f"{where}_split_{id}", messages)
        if found:
            self.unsplit.add(id)
            self.folder.event("error", f"{where}: {id} could not be split: its block stays", issues=found)
            return
        self.save_spec(where, merged)
        self.save_blocks({k: v for k, v in self.blocks().items() if k != id})
        into = merged.split[id]["into"]
        self.folder.event("split", f"{where}: {id} is split into {', '.join(into)}", requirement=id, into=into,
                          encoding=max(self.written(where), default=0))

    # ------------------------------------------------------------ what the model does in a step

    def subject_task(self) -> str:
        """What the analysis is about: the encoding of the problem."""
        return prompt("agent", "subject_task")

    def block_subject(self, where: str, requirement) -> str:
        """The subject of BLOCK: the requirement, the blocks before it (in ASP and in words), what it may read and what
        it must define."""
        spec = self.spec()
        upto = []
        for block in self.layout(spec=spec):
            if block[0] == requirement.id:
                break
            upto.append(block)
        inputs = [f"{p.name}/{len(p.arguments)}" for p in spec.predicates if p.role == "input"]
        defines = [f"{p.name}/{len(p.arguments)}" for p in spec.predicates if requirement.id in p.defined_by]
        piece = specs.piece_of(requirement)
        return prompt("agent", "subject_block", requirement=requirement.id, kind=requirement.kind, text=requirement.text,
                      with_piece=bool(piece), piece=piece, first=not upto, blocks_before=bool(upto),
                      program=coded.program_asp(upto).strip() if upto else "", words=coded.program_cnl(upto, coded.meanings(spec)),
                      inputs=", ".join(inputs) or "none", before=", ".join(sorted(self.before(requirement.id))) or "nothing yet",
                      defines=", ".join(defines) or "nothing the plan declares (it forbids, optimizes or shows)")

    def subject_program(self, where: str, state: str) -> str:
        """The subject of DEBUG and GROUND: the encoding, block by block, in ASP and in words, the attempts, the last
        run and the searches not to repeat."""
        spec = self.spec()
        layout = self.layout(spec=spec)
        keywords = self.searched(where)
        worse, kept = self.restored(where) or (0, 0)
        return prompt("agent", "subject_program", program=coded.program_asp(layout).strip(), words=coded.program_cnl(layout, coded.meanings(spec)),
                      searched_before=bool(keywords), keywords="; ".join(keywords), attempts=self.attempts(where),
                      restored=bool(worse), worse=worse, kept=kept, **self.last_fields(where))

    def subject_split(self, where: str, id: str) -> str:
        """The subject of SPLIT: the requirement, its block in ASP and in words, and what says it is wrong (the checks of
        its block, or the evidence of the last two wrong runs)."""
        spec = self.spec()
        text = next((r.text for r in spec.requirements if r.id == id), "")
        rules = self.blocks().get(id, [])
        tries = self.folder.read(f"blocks/{id}.json") or []
        evidence = [f"- {i}" for t in tries[-2:] for i in t.get("issues", [])]
        evidence += [f"- {e}" for t in tries[-2:] for e in (t.get("check") or {}).get("evidence", [])]
        if self.last_run(where) and self.last_run(where).get("status") == "wrong":
            for k in [j for j in self.written(where) if (self.folder.run(j) or {}).get("status") == "wrong"][-2:]:
                blame = (self.folder.run(k) or {}).get("blame", {})
                if id in blame.get("requirements", []):
                    evidence += [f"- encoding {k}: {e}" for e in blame.get("evidence", []) if e.startswith(id + ":")] or \
                                [f"- encoding {k} is wrong, and the evidence points to {id} ({blame.get('how')})"]
        return prompt("agent", "subject_split", requirement=id, text=text or "(see your plan)",
                      program=coded.block_asp(id, text, rules) if rules else "(no rules)",
                      words=coded.block_cnl(id, text, rules, coded.meanings(spec)) if rules else "",
                      evidence="\n".join(dict.fromkeys(evidence)) or "- its rules could not be written right")

    def decide(self, where: str, state: str) -> str:
        """What the model is asked in a step: ANALYZE, PLAN and SPLIT their own task; the other steps what they ask and
        their procedures."""
        if state == "ANALYZE":
            return prompt("agent", "task_analyze")
        if state in ("PLAN", "SPLIT"):  # in plain words; the templates as pieces of code
            return prompt("agent", f"task_{state.lower()}", notes=notes_of(where), pieces=listed([Pieces]))
        names = self.procedures_of(where, state)
        reminder = {"reminder": prompt("agent", "clingo_reminder") + "\n"} if state in REMINDED else {"reminder": ""}
        return prompt("agent", "task_code", act=ACT[state], asp_tools=listed(ASP_TOOLS), procedure=procedure_text(names), **reminder,
                      requirement_field=state != "BLOCK", **ANSWER[state])

    def procedures_of(self, where: str, state: str) -> list[str]:
        """The procedures of a step: BLOCK block (and templates when the plan names a template of the library); DEBUG
        and GROUND those of the last run (fix when it does not run)."""
        if state == "BLOCK":
            return ["block"] + (["templates"] if LIBRARY_NAME.search(self.plan(where)) else [])
        run = self.last_run(where) or {}
        if run.get("status") == "error":
            return error_procedures(run)
        found = run_procedures(run)
        return found or (["ground"] if state == "GROUND" else ["debug"])

    def written(self, where: str) -> list[int]:
        """The encodings of a phase (direct)."""
        return [k for k in self.folder.encodings() if self.folder.encoding_info(k).get("phase") == where]

    def last_run(self, where: str) -> dict | None:
        """The run of the encoding the blocks of a phase are now (the last one, or the one kept when a worse change
        went back to it; None when there is none)."""
        mine = self.written(where)
        back = self.restored(where)
        return self.folder.run(back[1] if back else mine[-1]) if mine else None

    def restored(self, where: str) -> tuple[int, int] | None:
        """(the last encoding of a phase, the one kept) when the last was worse and the blocks went back to the kept one."""
        mine, kept = self.written(where), self.folder.kept()
        if mine and kept in mine and kept != mine[-1] and self.folder.read(f"encodings/encoding_{kept}_blocks.json"):
            return mine[-1], kept
        return None

    def last_fields(self, where: str) -> dict:
        """The fields of last_wrong.md and last_error.md: the last encoding of a phase, when it ran wrong or did not
        run."""
        run = self.last_run(where)
        if not run or run["status"] not in ("wrong", "error"):
            return {"last_wrong": False, "last_error": False}
        k, evidence = run["encoding"], run.get("blame", {}).get("evidence", [])
        return {"last_wrong": run["status"] == "wrong", "last_error": run["status"] == "error", "error": run.get("error", ""),
                "path": f"encodings/encoding_{k}.lp", "run_path": f"runs/encoding_{k}.json", "report": runner.report(run),
                "blamed": bool(evidence), "evidence": "\n".join(f"- {e}" for e in evidence)}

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
            classes = tools(state) if state == "ANALYZE" else ([] if last else tools(state)) + [answer]  # ANALYZE: commands only
            paths = (self.unread(reads) if state == "ANALYZE" else  # ANALYZE: the files read are out of reach
                     self.unread(reads + self.read_in_planning(where)) if state in ("BLOCK", "DEBUG", "GROUND") and self.planning.get(where)
                     else None)  # the steps on the code: those read since ANALYZE too
            classes = [c for c in classes if c is not Cat or not paths or paths["cat"]]
            with llm.tagged(where=where, state=state):  # the usage of the turn (support/stats.py)
                call = self.turn(llm, messages, classes, "last (answer only)" if last else str(calls + 1), self.steps(where, state), state, paths)
            if isinstance(call, Answer) or (call is None and last):
                return call, state
            calls += 1
            if call is None:
                messages.append({"role": "user", "content": UNREAD})
                continue
            with llm.tagged(where=where, state=state):
                result = self.execute(call, llm, reads, state)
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
        return MOVES[state]

    def moved(self, where: str, state: str, proposed: str) -> str:
        """The step a tool call moves to: the one proposed, when allowed and a step of work (never DONE)."""
        return proposed if proposed in self.steps(where, state) and proposed in WORK else state

    def turn(self, llm: LLM, messages: list[dict], classes: list[type[Call]], label: str, steps: tuple[str, ...],
             state: str, paths: dict | None = None) -> Call | None:
        """One message of the LLM under the schema, with reasoning at THINK, as much as the model wants (no limit of
        tokens): its call (None when unreadable). An empty message (all reasoning, no answer: qwen3.8 after 10-20 thousand
        tokens) is not kept: the same turn is asked again at once, with that reasoning in a message and without reasoning
        again, and the answer keeps it as its reasoning; it counts as one turn. state:
        the step it is in, the next step of a native tool call that names none."""
        progress.step("llm", f"turn {label}: waiting for the LLM", status="waiting", turn=label)
        progress.bind()  # the events of the streamed answer (core/llm.py) are of this run
        start, tokens = time.time(), getattr(llm, "tokens", 0)
        schema = restricted(schema_of(classes, steps), paths or {})
        message = native_call(llm.chat(messages, think=level_of(llm), schema=schema), state)
        if not (message.get("content") or "").strip():  # it reasoned and answered nothing: the answer from that reasoning
            reasoning = (message.get("thinking") or message.get("reasoning_content") or "").strip()
            self.folder.event("error", f"turn {label}: an empty answer, asked again from its reasoning, without reasoning again "
                                       f"({len(reasoning)} characters of reasoning; not counted)")
            told = [{"role": "user", "content": prompt("agent", "empty_answer", reasoning=reasoning)}] if reasoning else []
            message = native_call(llm.chat(messages + told, think="false", schema=schema), state)
            message |= {"thinking": reasoning} if reasoning else {}  # kept as the reasoning of the answer
        messages.append(message)
        call = read(message.get("content") or "", classes)
        progress.step("llm", f"turn {label}: answered ({call.tool if call else 'unreadable'}, next step {call.next_step if call else '-'})",
                      status="answered", turn=label, tokens=getattr(llm, "tokens", 0) - tokens, seconds=progress.since(start))
        return call

    # ------------------------------------------------------------ the execution of a tool call

    def execute(self, call: Call, llm: LLM, reads: Counter | None = None, state: str = "") -> str:
        """The result of a tool call (a repeated call runs again). A file read again with cat says how many times the
        step has read it (reads: the counts of the step), and every cat ends with the checklist of the files it has read.
        In ANALYZE a file is read once: cat of a file the step has read is refused, and the call still counts."""
        args = call.model_dump(exclude={"tool", "next_step"})
        progress.step("tool", f"{call.tool}: {args.get('code') or args.get('keywords') or json.dumps(args)}", tool=call.tool)
        path = call.path.strip().removeprefix("./") if isinstance(call, Cat) else ""
        if state == "ANALYZE" and reads is not None and reads[path]:
            result = READ_ONCE.format(path=path) + f"\n\n{self.checklist(reads)}"
            self.folder.event("tool", f"cat {path}: refused, already read in ANALYZE", tool=call.tool, result=result[:500], echo=False)
            return result
        with llm.timed("tool", tool=call.tool):
            if isinstance(call, Pieces):  # PLAN: the pieces found, without how a template is applied
                result = self.search(call.keywords) if call.keywords.strip() else "give some keywords, comma separated"
            else:
                result = self.tool(call.tool, args)
        if isinstance(call, Cat) and reads is not None:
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
        files = [f for f in self.files() if not reads[f]]
        folders = sorted({str(Path(f).parent) for f in self.files() if Path(f).parent != Path(".")})
        return {"cat": files, "grep": [""] + folders + files}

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
        if path:  # the file, then the code
            file = self.folder.inside(path)
            if not file.is_file() or not self.folder.visible(file):
                return f"there is no file {path} (see the files of the folder)"
            code = self.shown(file) + "\n" + code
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


def named_requirement(answer) -> str:
    """The requirement a DEBUG answer names (R<n>), "" when it names none."""
    found = re.search(r"\bR\d+(?:\.\d+)*\b", getattr(answer, "requirement", "") or "", re.IGNORECASE)
    return found.group(0).upper() if found else ""


def notes_of(where: str) -> str:
    """The file of the plan of a piece of code."""
    return f"notes/{where}.md"


def state_of(procedures: list[str], otherwise: str) -> str:
    """GROUND when the grounding or the solving takes too long, DEBUG when a run is wrong otherwise, else otherwise."""
    for name in ("ground", "debug"):
        if name in procedures:
            return name.upper()
    return otherwise


def run_procedures(run: dict | None) -> list[str]:
    """The procedures of a wrong run: ground (the grounding or the solving takes too long), debug (wrong); none
    otherwise."""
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
