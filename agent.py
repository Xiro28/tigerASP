"""tigerASP v4: the agent on the folder of a problem, up to an encoding (tiger solve FOLDER).

Every message of the LLM is one JSON object (the classes below): a tool call or the answer, each with next_step,
the step the model wants next. The steps of the encoding, always written directly:
    ANALYZE    read the folder, commands only; then PLAN
    PLAN       the plan (notes/direct.md): the problem explained in plain words, naming the templates that solve its
               parts (shown as "parts already solved", without ASP); never back to ANALYZE
    WRITE      the only step that writes the code: the whole encoding; after a clingo error (not an attempt, ERROR_FIXES in a
               row), the same again; after DIAGNOSE, only the rules that take the place of those it names (core/change.py).
               A whole program right on an instance, or too slow, ends it: it is run on all the instances
    DIAGNOSE   after a failed attempt: find why, no code; with wrong results on an instance that grounds in time, told how they
               come (debug), else, with a grounding or a solving that takes too long, the rules that ground most, with what
               they read and define (core/portions.py) (ground)
    DONE       right
    STOP       out of attempts (only with MAX_ATTEMPTS): the best encoding is kept
The time of an attempt is kept from outside: session.py kills it. On a folder where an attempt ended before
(strategies/), ANALYZE reads what it did and PLAN decides how to proceed: from the best encoding, or from a new one.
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
from typing import Callable, Literal, get_args

from clingo import ast
from pydantic import BaseModel, Field, ValidationError


from core import portions
from core.fsm import FSM, State
from support import progress, runner
from core.asp import EXAMPLE_GROUND, HINTS, SOLVE_EXAMPLE, Running, directive_error, shorten, strip_think, without_prolog
from core.explosion import explosion_line, explosion_text
from core.folder import FRAMEWORK, INPUTS, NOTES, Folder
from core.change import named, replaced, statements, text_of
from core.drafts import drafted, squeezed
from core.python_first import PYTHON_FIRST, check, piece_text, reference, reference_text, solve_first
from core.library import TEMPLATES, hidden_error, hidden_patterns, is_hidden, load_libraries
from core.llm import LLM, PROMPTS, env, prompt
from core.template_search import DESCRIPTION as SEARCH, PARTS, PLAN_TOP, Search, catalogue, in_plain_words
from core.templater import applied_templates, expand, located, on_code, own_part
from core.validate import gives_output, holds_input, output_asked, output_errors

TOOL_CALLS = int(env("TOOL_CALLS", "24"))  # tool calls in one step; then only the answer
RULES_SHOWN, RULE_SHOWN = 3, 160  # new rules of a clingo run shown in the history of the code steps, characters of each
MAX_ATTEMPTS = int(env("MAX_ATTEMPTS", "0"))  # failed attempts of the encoding (wrong, too slow, too large), then STOP; 0: no limit, only the time (--minutes)
TRIES = int(env("TRIES", "8"))  # whole programs run with clingo in a step, in a row, wrong or too slow and no better than the best: then the best one is the answer of the step; 0: no limit
LOOK_RUNS = int(env("LOOK_RUNS", "6"))  # runs of clingo in DIAGNOSE; then it answers
ERROR_FIXES = int(env("ERROR_FIXES", "3"))  # clingo-error fixes in a row; then it is an attempt
RESULT_CHARS = int(env("RESULT_CHARS", "6000"))  # a tool result longer than this is cut (not cat's)
CAT_CHARS = int(env("CAT_CHARS", "20000"))  # cat gives a file whole up to this
BLAME_CHARS = 4000  # characters of how the constraints come to be violated, in DIAGNOSE
THINK_LIMIT = int(env("THINK_LIMIT", "8192"))  # tokens of reasoning of a turn of WRITE and DIAGNOSE, then it answers from it; 0: no limit
TOOL_GROUND = int(env("TOOL_GROUND", str(EXAMPLE_GROUND)))  # seconds of grounding of a run of the tools
TOOL_SOLVE = int(env("TOOL_SOLVE", str(SOLVE_EXAMPLE)))  # seconds of solving of a run of the tools

# Every turn may reason (at THINK), as much as the model wants, but not in ANALYZE, which only reads the folder and takes notes (THINK_ANALYZE), and
# not without end in WRITE and DIAGNOSE, where the reasoning stops at THINK_LIMIT tokens and the answer is asked from it, and in every
# step that writes code, where it stops at the first new rule it drafts (core/drafts.py) and the code is run with clingo;
# ANALYZE and PLAN work in plain words: their own system prompt, task and list of files, which name neither ASP nor code,
# and only the tools that read and take notes (PLAN also the templates, as parts already solved, in plain words); ASP
# (tools, templates, code) comes with the code steps.
LIMITED = ("WRITE", "DIAGNOSE")  # the steps whose turns reason up to THINK_LIMIT
THINK_ANALYZE = env("THINK_ANALYZE", "off") != "off"  # the turns of ANALYZE reason too ("off": they answer at once)
REMINDED = ("WRITE", "DIAGNOSE")  # the steps whose message has the whole clingo reminder
MODELS, ATOMS = 3, 80  # answer sets shown by the tool clingo, atoms shown of each
SUPPLEMENTARY = env("LIBRARY_SUPPLEMENTARY", "on") != "off"  # the supplementary templates (@lib/) too ("off": dumbo-asp's only)
CLINGO_LOOK = float(env("CLINGO_LOOK", "20"))  # seconds of a run of the tool clingo after which the model has the word while it goes on (tools wait and stop); 0: it waits for the end
CLINGO_WAIT = 30  # seconds of one wait
TRIALS = env("TRIALS", "on") != "off"  # the runs of the tool clingo are checked as answers, and the best program run is saved when the answer of its step does worse ("off": neither)
PLANNING = env("PLANNING", "on") != "off"  # ANALYZE and PLAN before the code ("off", an ablation: WRITE starts from the problem alone)
WORK = ("ANALYZE", "PLAN", "WRITE", "DIAGNOSE")  # the steps a tool call can move to
PLAIN = ("ANALYZE", "PLAN")  # the steps in plain words, before any code
CODE = ("WRITE",)  # the step that writes code; it goes on with one history until an attempt fails
LOOK = ("DIAGNOSE",)  # the step that looks into a failed attempt and says what to change, without writing the code

# The steps a message may name, from the step it is in: after the plan, only its own (the run chooses the next one).
MOVES = {"ANALYZE": ("ANALYZE", "PLAN"),
         "PLAN": ("PLAN",),  # its answer ends it, and never back to ANALYZE
         "WRITE": ("WRITE", "DONE"), "DIAGNOSE": ("DIAGNOSE",)}
# Where the state machine (core/fsm.py) may go after a run.
AFTER_RUN = CODE + LOOK + ("DONE", "STOP")
ENDS = ("DONE", "STOP")  # right; out of attempts
ACT = {"WRITE": "Write the code now" + (", following your plan" if PLANNING else ""),  # what each step asks, before its procedure
       "error": "Fix the error, changing only what it needs",
       "change": "Write the rules that take the place of those to change",
       "debug": "Find the rule at fault",
       "ground": "Find how to make its grounding smaller and its solving faster, on every case"}
LAST = 'You reached the limit of tool calls: answer now, with "tool": "answer", with what you have.'
BEST = ' Its "code" is {}: your best so far, not a program that tests a part of it.'  # added in the last turn of WRITE
REPORT_NAMES = ("the report names the constraints without which it has one, and what each\n   lacks; read those first. ")  # in the procedure of DEBUG
PROBLEM = "The problem (problem.md):\n"  # the start of the problem's text in the history of the code steps
UNREAD = "Your message could not be read as one JSON object (it was cut): nothing ran. Write it again, shorter."
NO_CODE = "your answer has no code"
GOES_ON, ENDED = "clingo is still running", "The run of clingo"  # the start of what is said of a run that goes on, and once it ended
ADAPT = ("\n\nA template whose predicates have other arguments than yours still applies: write rules around the call that convert "
         "them, before it and after it.")
APPLY = ("\n\nA template is applied, not read: __apply_template__ with its name as above and the renaming of its "
         "predicates onto yours does what it says; its code is not needed (cat and grep do not read it).")
FILES = {  # what each kind of file of the folder holds, said in the list of the files at the start of a step
    "problem.md": "the problem",
    "instances": "the instances, <name>.lp (facts), and <name>.expected, what an instance must give (UNSAT when it has "
                 "no answer set), when it is known; <name>.possible, one valid output of an instance that has many",
    "encodings": "the encodings written so far, encoding_K.lp, numbered; encoding_K.json: what each one tried",
    "runs": "how each encoding ran on the instances, encoding_K.json: per instance the outcome, what went wrong, the "
            "seconds of grounding and solving, the ground rules, the ground rules counted by origin (a template of "
            "the library, the encoding's own rules, the instance), and the rules of the encoding that make the most "
            "ground rules",
    "strategies": "what each earlier attempt did, strategy_N.md: how it ended, the strategy of its encoding, what it tried, its plan",
    "failures.json": "the failed attempts (wrong results, or errors not fixed), and what they tried",
    "portions": "the rules that ground most of the encodings too slow to ground (P1.json: their code, what they read and define)",
}
PLAIN_FILES = {  # the same for ANALYZE and PLAN, in plain words
    "problem.md": "the problem",
    "instances": "examples of the input, <name>.lp, and <name>.expected, what a solution of it must give (or that it has "
                 "none), when it is known; <name>.possible, one valid solution of an input that has many",
    "strategies": "what each earlier attempt did, strategy_N.md: how it ended, its strategy, what it tried, its plan",
    "encodings": "what the earlier attempts wrote, encoding_K.lp, numbered; encoding_K.json: what each one tried",
    "runs": "how each of them did on the examples, encoding_K.json",
}
INSTANCE = "the name of an instance (<name> for instances/<name>.lp), or empty for none"

# ---------------------------------------------------------------- the tool calls

Step = Literal["ANALYZE", "PLAN", "WRITE", "DIAGNOSE", "DONE"]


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
    first): status, answer sets, errors, seconds, ground rules. The code can also be a few rules with facts of its own, to
    try an idea."""
    tool: Literal["clingo"]
    code: str = Field("", description="the ASP code")
    path: str = Field("", description="or a file of the folder with the code")
    instance: str = Field("", description=INSTANCE)


class CheckPiece(Call):
    """Try a piece of the encoding, some rules without the rest: a right output of an instance is given to them as facts, then outputs that break a
    condition. The rules of a condition must accept the first and refuse the others. Helper predicates the rules read must be defined in
    the piece."""
    tool: Literal["check_piece"]
    code: str = Field(description="the rules of the piece, in ASP")
    condition: int = Field(description="the number of the condition the piece says, in the list of the Python program; 0 for all of them")


class Wait(Call):
    tool: Literal["wait"]
    comment: str = Field(description="what you make of the run so far, in one line: why it is worth waiting")


Wait.__doc__ = f"Let the run of clingo go on: its result if it ends, else where it is after {CLINGO_WAIT} seconds more."


class Stop(Call):
    """Stop the run of clingo now, when it takes too long to be useful."""
    tool: Literal["stop"]
    comment: str = Field(description="why, in one line, and what you will change")


class SearchTemplates(Call):
    tool: Literal["search_templates"]
    keywords: str = Field(description="keywords of the piece you need, comma separated")


SearchTemplates.__doc__ = SEARCH


class Answer(Call):
    """Your answer, which ends the step."""
    tool: Literal["answer"]


class Planned(Answer):
    """Your answer, which ends the step: the plan."""
    plan: str = Field(description="your plan, in the sections the task asks for")


class PlannedAgain(Planned):
    """Your answer, which ends the step: the plan, and where to start."""
    start: Literal["best", "new"] = Field(description="best: go on from the best encoding of the earlier attempts; new: write another one from the beginning")


class Code(Answer):
    """Your answer, which ends the step: the code."""
    strategy: str = Field(description="what the code does, in one line")
    code: str = Field(description="the code the task asks for, as clingo reads it (without ``` marks)")


class Found(Answer):
    """Your answer, which ends the step: what is wrong, and what to change."""
    cause: str = Field(description="what is wrong and why, in words, with what your runs of clingo showed")
    rules: list[str] = Field(description="the rules of the encoding to change, each copied whole as it is in it; all its rules when its "
                                         "structure must change; none when a rule is only missing")
    change: str = Field(description="what the rules in their place must say, in words, not in code")


class Note(Echo):
    """Write a file of notes in notes/ (created or replaced), whatever you want. The files of notes/ cannot be read
    again: their text stays above."""
    path: str = Field(description="its path, in notes/")


class SearchParts(Call):
    tool: Literal["search_parts"]
    keywords: str = Field(description="keywords of the part of the problem, comma separated")


SearchParts.__doc__ = PARTS


PLAIN_TOOLS = [Cat, Grep, Note]  # the tools of ANALYZE and PLAN: echo described in plain words
RUN_TOOLS = [Wait, Stop]  # those there are only while a run of clingo goes on
READ_TOOLS = [Cat, Grep, Echo]  # the tools of the system prompt of the code steps
ASP_TOOLS = [Clingo] + [CheckPiece] * PYTHON_FIRST + [SearchTemplates] * TEMPLATES  # the tools a code step adds, in its task


def tools(state: str | None) -> list[type["Call"]]:
    """The tools of a step: ANALYZE and PLAN read and take notes, PLAN also searches the templates in plain words
    (search_parts), a code step adds clingo and search_templates."""
    return PLAIN_TOOLS + [SearchParts] * (state == "PLAN" and TEMPLATES) if state in PLAIN else READ_TOOLS + ASP_TOOLS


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
    """The files whose text is in a conversation: those it read with cat (its assistant messages), and the problem,
    given in the first message of the code steps."""
    reads = Counter()
    for m in messages:
        if m.get("role") == "assistant":
            try:
                call = json.loads(m.get("content") or "")
            except ValueError:
                continue
            if isinstance(call, dict) and call.get("tool") == "cat" and isinstance(call.get("path"), str):
                reads[call["path"].strip().removeprefix("./")] += 1
        elif m.get("role") == "user":
            text = m.get("content") or ""
            reads.update(["problem.md"] if PROBLEM in text else [])
    return reads


def statements_of(code: str) -> list[tuple[str, str]] | None:
    """The statements of ASP code, each as (text on one line, what it is: "rules of p", "constraints on p, q", the
    template call or the directive itself); None when it does not parse."""
    found = []

    def add(statement) -> None:
        if statement.ast_type == ast.ASTType.Program:
            return
        text = " ".join(str(statement).split())
        heads = runner.head_predicates(statement.head) if statement.ast_type == ast.ASTType.Rule else set()
        if "__apply_template__" in heads or statement.ast_type != ast.ASTType.Rule:
            part = text[:RULE_SHOWN]
        elif heads:
            part = "rules of " + ", ".join(sorted(heads))
        else:
            part = "constraints on " + (", ".join(sorted(runner.predicates(statement.body))) or "nothing")
        found.append((text, part))
    try:
        ast.parse_string(code, add, logger=lambda code, message: None)  # its error is said in the outcome
    except RuntimeError:
        return None
    return found


def parts_text(parts: list[str], of: Counter) -> str:
    """Parts of an encoding by what they are, grouped: the rules of its predicates, the constraints on some, the other
    statements; with how many of them when not all (of: all of them in the encoding)."""
    def one(p: str, n: int, prefix: str = "") -> str:
        return p.removeprefix(prefix) + (f" ({n} of {of[p]})" if n < of[p] else "")
    counted = Counter(parts)
    rules = [one(p, n, "rules of ") for p, n in counted.items() if p.startswith("rules of ")]
    checks = ["{" + one(p, n, "constraints on ") + "}" for p, n in counted.items() if p.startswith("constraints on ")]
    rest = [one(p, n) for p, n in counted.items() if not p.startswith(("rules of ", "constraints on "))]
    return "; ".join(([f"the rules of {', '.join(rules)}"] if rules else []) + ([f"the constraints on {', '.join(checks)}"] if checks else []) + rest)


def program_text(code: str, base: str, base_path: str) -> str:
    """What a program run with clingo holds, against the encoding the step started from (base, at base_path): the parts
    of it that it leaves out or keeps (the rules of a predicate, the constraints on some), and the rules of its own."""
    mine, theirs = statements_of(code), statements_of(base) if base else []
    if mine is None:
        return f"{len(code.splitlines())} lines that do not parse"
    if not theirs:
        return f"{len(mine)} rules of its own"
    texts, old, every = {t for t, _ in mine}, {t for t, _ in theirs}, Counter(p for _, p in theirs)
    kept, left = [p for t, p in theirs if t in texts], [p for t, p in theirs if t not in texts]
    new = [t for t, _ in mine if t not in old]
    said = (f"{base_path} as it is" if not left else f"{base_path} without: {parts_text(left, every)}" if len(left) <= len(kept)
            else f"from {base_path} only: {parts_text(kept, every)}" if kept else f"none of the rules of {base_path}")
    if new:
        shown = "; ".join(t[:RULE_SHOWN] for t in new[:RULES_SHOWN]) + (f"; and {len(new) - RULES_SHOWN} more" if len(new) > RULES_SHOWN else "")
        said += f"; and {len(new)} rules of its own: {shown}"
    return said


def outcome_text(result: str) -> str:
    """The outcome of a clingo run, from its result: status, ground rules, the error."""
    status = re.search(r"status: (\w+)", result)
    ground = re.search(r"ground rules: (\d+)", result)
    error = re.search(r"error: (.*)", result)
    said = status.group(1) if status else "no result"
    said += f", {int(ground.group(1)):,} ground rules" if ground and status and status.group(1) != "ERROR" else ""
    return said + (f": {error.group(1).strip()[:RULE_SHOWN]}" if error and status and status.group(1) == "ERROR" else "")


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


def level_of(llm: LLM, state: str = "") -> str:
    """The reasoning of a turn of a step: none in ANALYZE (unless THINK_ANALYZE), else THINK when it is a level, else on."""
    if state == "ANALYZE" and not THINK_ANALYZE:
        return "false"
    level = getattr(llm, "think", "")
    return level if level in ("false", "low", "medium", "high") else "true"


def native_call(message: dict, stay: str = "DONE") -> dict:
    """The message with its call as JSON text: a model may send it as a native tool call, with no text, even when no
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
    """The agent on one folder: its LLM, the clingo errors in a row, the history of its code steps, the rules that
    ground most of its encodings."""

    folder: Folder
    llm: LLM
    errors: dict = field(default_factory=dict)
    since: dict = field(default_factory=dict)  # the failures before the last plan (not shown)
    histories: dict = field(default_factory=dict)  # the history the code steps share since the plan, or since the last failed attempt
    heavy: dict = field(default_factory=dict)  # encoding -> its rules that ground most (None: none known)
    plan_templates: dict = field(default_factory=dict)  # a plan (or the problem, for PLAN) -> its templates
    trials: dict = field(default_factory=dict)  # a program run with the tool clingo -> the instances it was run on: whether right
    useless: list = field(default_factory=list)  # the programs run in the step since the best one, wrong or too slow and no better (TRIES)
    change: dict = field(default_factory=dict)  # what the last DIAGNOSE found, for WRITE: {"encoding", "rules" (core/change.py), "cause", "change"}
    ready: str = ""  # the whole program that ends the step WRITE: right on an instance, or too slow
    running: tuple | None = None  # the run of the tool clingo that goes on while the model has the word: (Running, code, instance)
    trying: Callable[[dict], None] = lambda trials: None  # told the trials at every new one: what is left of them when the session is killed
    earlier: int = 0  # the last encoding of the earlier attempts, when the plan is to write a new one: the steps do not look at those up to it
    heard: Callable[[], list[str]] = list  # the notes of the user, new since the last turn (the screen's box); it may raise, to stop
    notes: list[str] = field(default_factory=list)  # those heard so far

    @cached_property
    def again(self) -> bool:
        """Whether an attempt ended on this folder before, with an encoding: this one reads what it did, then plans."""
        return bool(self.folder.strategies() and self.folder.encodings())

    @cached_property
    def hidden(self) -> list[str]:
        """The hidden templates (HIDE_TEMPLATES, the folder's .hide_templates): none by default."""
        return hidden_patterns(self.folder.path)

    @cached_property
    def library(self) -> list:
        """The templates of the library, without the hidden ones."""
        return [t for t in load_libraries(SUPPLEMENTARY) if not is_hidden(t.call, self.hidden)]

    @cached_property
    def search(self) -> Search:
        return Search(self.library, self.llm)

    @cached_property
    def search_plain(self) -> Search:
        """The search of PLAN: by what the templates do in plain words."""
        return Search(self.library, self.llm, plain=True)

    # ------------------------------------------------------------ the commands (run.py)

    def solve(self) -> int | None:
        """A whole round, up to an encoding (also wrong): its number (None when there is none)."""
        self.folder.event("command", "solve")
        return self.direct()

    def code(self) -> int | None:
        """The encoding, once: until it runs, right or wrong."""
        if PLANNING and not self.plan("direct"):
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
        """The encoding: its plan (unless there is one, not of an earlier attempt), then its steps until DONE or, when
        MAX_ATTEMPTS is set, after so many failed attempts, STOP (the best encoding is kept)."""
        failed_before = len(self.folder.failures("direct")) if self.folder.strategies() else 0

        def plan() -> str:
            self.planned("direct", self.subject("direct", "ANALYZE"))
            self.python_first()
            return self.start_state("direct")

        def attempted(k: int, result: dict) -> str | None:
            self.failed(k, result, "direct")
            if not MAX_ATTEMPTS or len(self.folder.failures("direct")) - failed_before < MAX_ATTEMPTS:
                return None
            self.folder.event("decision", f"{MAX_ATTEMPTS} attempts failed: stop")
            return "STOP"

        to_plan = PLANNING and (self.folder.strategies() or not self.plan("direct"))
        if not to_plan:
            self.python_first()
        end, last = self.coding("direct", attempted, plan if to_plan else None)
        if end == "STOP":
            self.keep_fastest()
        return last

    def python_first(self) -> None:
        """The problem solved in Python, once for a folder, before its first encoding (core/python_first.py)."""
        if PYTHON_FIRST and not reference(self.folder):
            solve_first(self.folder, self.llm, self.plan("direct"))

    def asp_tools(self) -> list[type[Call]]:
        """The tools a code step adds: check_piece only when a Python program left its outputs."""
        return [c for c in ASP_TOOLS if c is not CheckPiece or reference(self.folder)]

    def coding(self, where: str, attempted, plan=None) -> tuple[str, int | None]:
        """The steps on the encoding on the state machine, from PLAN (when plan is given) or from the step after its
        last run. attempted(k, result) chooses where a failed attempt goes (None: where the run says).
        The end it stops in (ENDS) and the last encoding."""
        last = None

        def step(state: str) -> str:
            nonlocal last
            if state in LOOK:
                if not (found := self.looked(where, state)):
                    return "WRITE"
                last, result, proposed = *found, "DONE"
            else:
                last, result, proposed = self.encoded(where, state)
            following, attempt = self.corrected(where, proposed, last, result)
            if attempt:  # wrong: the next step starts clean, from the problem, the plan, the attempts and the encoding kept
                following = attempted(last, result) or following
                self.histories.pop(where, None)
                self.change = {}
            return following

        fsm = FSM().add_states([State(s, partial(step, s), AFTER_RUN) for s in CODE + LOOK] + [State(e) for e in ENDS])
        if plan:
            fsm.add_state(State("PLAN", plan, CODE + LOOK))
        end = fsm.run("PLAN" if plan else self.start_state(where))
        if end != "STOP":
            self.state(where, end)
        return end, last

    def looked(self, where: str, state: str) -> tuple[int, dict] | None:
        """DIAGNOSE on the encoding the steps work on: what it found is what WRITE changes next (change). A program it ran with
        clingo that does better than the encoding kept is saved and run instead: the encoding, and its run."""
        k = self.last_run(where)["encoding"]
        code = self.folder.encoding(k)
        answer, _, path = self.step(where, state, self.subject(where, state), Found)
        rules, _ = named(answer.rules if answer else [], code)
        if not rules and (not answer or any(r.strip() for r in answer.rules)):  # nothing it named is there: any rule may change
            rules = {s for s, _, _ in statements(code)}
        self.change = {"encoding": k, "rules": rules, "cause": answer.cause if answer else "", "change": answer.change if answer else ""}
        self.folder.event("step", f"diagnosis of encoding {k}: {self.change['cause'] or 'no answer'} To change: {len(rules)} of its "
                                  f"{len(statements(code))} rules. {self.change['change']}", encoding=k, conversation=path)
        return self.saved_trial(where, {"step": "code", "phase": where, "state": state, "conversation": path}, 0)

    def composed(self, code: str) -> str:
        """The rules WRITE writes, in place of those to change of the encoding (change); a code that is whole as it is."""
        if not self.change or not code.strip() or code.strip() in self.trials:
            return code
        return replaced(self.folder.encoding(self.change["encoding"]), self.change["rules"], code)

    def encoded(self, where: str, state: str) -> tuple[int | None, dict | None, str]:
        """One step on an encoding: the conversation, then its code saved and run. The seed is the
        same for every encoding: only a step asked again because its answer had no code changes it.
        The encoding, its run and the step the model proposed."""
        kind = self.writing(where)
        with seeded(self.llm, self.without_code(where)):
            answer, state, path = self.step(where, state, self.subject(where, state), Code)
        code = self.composed(without_prolog(answer.code.strip())) if answer else ""
        info = {"step": "code" + ("_error" if kind == "error" else ""), "phase": where, "state": state,
                "strategy": answer.strategy if answer else "", "conversation": path, "templates": applied_templates(code)}
        k = self.folder.add_encoding(code or f"% {NO_CODE}", info)
        self.folder.event("encoding", f"encoding {k} ({state}): {info['strategy'] or '-'}", encoding=k, phase=where, state=state)
        if code:
            with self.llm.tagged(where=where, state=state), self.llm.timed("run"):
                result = runner.run_encoding(self.folder, k)
        else:
            result = {"encoding": k, "status": "error", "error": NO_CODE, "instances": {}, "by_origin": {}}
            self.folder.save_run(k, result)
        self.keep_best(k, result)
        k, result = self.better_trial(where, info, k, result)
        return k, result, answer.next_step if answer else state

    def better_trial(self, where: str, info: dict, k: int, result: dict) -> tuple[int, dict]:
        """The program run with the tool clingo that did better than the answer k of the step (saved_trial), else k; the encoding the
        step ends with, and its run."""
        if result["status"] == "correct":
            return k, result
        return self.saved_trial(where, info, runner.right(result), (k, result)) or (k, result)

    def saved_trial(self, where: str, info: dict, least: int, answer: tuple[int, dict] | None = None) -> tuple[int, dict] | None:
        """The program run with the tool clingo that was right on most instances, saved and run as the next encoding when that is more
        than least and than the encoding kept, with its run. The answer of the step it takes the place of is a failed attempt."""
        code = max(self.trials, key=lambda c: sum(self.trials[c].values()), default="")
        count = sum(self.trials.get(code, {}).values())
        if count <= max(0, least, runner.right(self.folder.run(self.folder.kept()))):
            return None
        del self.trials[code]  # run as an encoding now: not saved again
        if answer and answer[1]["status"] == "wrong":
            self.failed(*answer, where)
        better = self.folder.add_encoding(code, info | {"trial": True, "strategy": "a program you ran with clingo before your answer",
                                                        "templates": applied_templates(code)})
        self.folder.event("encoding", f"encoding {better}: a program run with clingo in the step, right on {count} instances, more than "
                                      + (f"encoding {answer[0]}, its answer" if answer else "the encoding kept"), encoding=better, phase=where, state=info["state"])
        with self.llm.tagged(where=where, state=info["state"]), self.llm.timed("run"):
            result = runner.run_encoding(self.folder, better)
        self.keep_best(better, result)
        return better, result

    def close(self, trials: dict) -> None:
        """What a session killed left undone: its last encoding is run when it was not; the best of the programs it had run with
        clingo (trials) is saved when it does better than the encoding kept, or when no encoding was written; the failed
        attempts are recorded and the best encoding is kept."""
        last = max(self.folder.encodings(), default=0)
        if last and self.folder.run(last) is None:
            self.keep_best(last, runner.run_encoding(self.folder, last))
        saved = {self.folder.encoding(k).strip() for k in self.folder.encodings()}
        self.trials = {code: found for code, found in trials.items() if code not in saved}
        info = {"step": "code", "phase": "direct", "state": "WRITE"}
        if not self.saved_trial("direct", info, 0) and not saved and self.trials:
            code = max(reversed(self.trials), key=lambda c: sum(self.trials[c].values()))
            k = self.folder.add_encoding(code, info | {"trial": True, "strategy": "the last program run with clingo", "templates": applied_templates(code)})
            self.folder.event("encoding", f"encoding {k}: a program run with clingo, no encoding was written", encoding=k, phase="direct", state="WRITE")
            self.keep_best(k, runner.run_encoding(self.folder, k))
        known = {f["encoding"] for f in self.folder.failures()}
        for k in self.written("direct"):
            if k not in known and (run := self.folder.run(k)) and run["status"] == "wrong":
                self.failed(k, run, "direct")
        self.keep_fastest()

    def portion_of(self, k: int) -> portions.Portion | None:
        """The rules of encoding k that ground most when its grounding took too long, with their interface
        (portions/P<n>.json). None when its run names no rule of its own."""
        if k not in self.heavy:
            run, n = self.folder.run(k), len(self.folder.portions()) + 1
            expected = [self.folder.expected(name) for name in self.folder.instances()]
            found = portions.portion_of(self.folder.encoding(k), run, expected, n) if run else None
            if found:
                self.folder.add_portion(portions.saved(found))
                self.folder.event("portion", f"portion {found.id} (grounding) of encoding {k} (lines {spans_text(found)}): reads "
                                             f"{', '.join(found.inputs) or 'nothing'}; defines {', '.join(found.outputs) or 'nothing'}",
                                  encoding=k, portion=found.id)
            self.heavy[k] = found
        return self.heavy[k]

    def keep_best(self, k: int, result: dict) -> None:
        """Keep k when it is right on more instances than the encoding kept, or on as many and not clearly slower (runner.slower);
        else the steps after it work on the encoding kept (restored)."""
        kept = self.folder.kept()
        if kept is None or kept == k:
            self.folder.keep(k)
            return
        best = self.folder.run(kept)
        more = runner.right(result) - runner.right(best)
        if more > 0 or more == 0 and not (runner.right(result) > 0 and runner.slower(result, best)):
            self.folder.keep(k)
        elif result["status"] != "error":
            self.folder.event("decision", f"encoding {k} is {self.no_better(k, kept)} encoding {kept}: the next step "
                                          f"works on encoding {kept}", encoding=k, kept=kept)

    def keep_fastest(self) -> None:
        """At the end of a round without a right encoding: of those right on as many instances as the one kept, at least one, the
        fastest is the one it ends with. The steps went on from the newest (keep_best), which is where the work was."""
        kept = best = self.folder.kept()
        count = runner.right(self.folder.run(kept)) if kept else 0
        for k in reversed(self.folder.encodings()) if count > 0 else []:
            run = self.folder.run(k)
            if run and runner.right(run) == count:
                mine, other = runner.seconds_of_both(run, self.folder.run(best))
                best = k if mine < other else best
        if best != kept:
            self.folder.keep(best)
            self.folder.event("decision", f"the round ends with encoding {best}: right on as many instances as encoding {kept}, and faster",
                              encoding=best, kept=best)

    def no_better(self, k: int, kept: int) -> str:
        """Why encoding k does not take the place of the one kept."""
        fewer = runner.right(self.folder.run(k)) < runner.right(self.folder.run(kept))
        return "right on fewer instances than" if fewer else "right on as many instances but slower than"

    def corrected(self, where: str, proposed: str, k: int | None, result: dict | None) -> tuple[str, bool]:
        """The step after an answer, corrected by its run, and whether it is a failed attempt: right, DONE; a clingo
        error or no code, WRITE again, an attempt after ERROR_FIXES in a row; wrong, an attempt, DIAGNOSE."""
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
            return "WRITE", False
        self.errors[where] = 0
        return self.after(self.last_run(where), where), True

    def start_state(self, where: str) -> str:
        """The step the encoding starts in after its plan: the one after its last run when wrong, else WRITE."""
        return self.after(self.last_run(where), where)

    def after(self, run: dict | None, where: str = "direct") -> str:
        """The step after a run: DIAGNOSE when it is wrong, else WRITE."""
        return "DIAGNOSE" if run_procedures(run) else "WRITE"
    def planned(self, where: str, subject: str) -> str:
        """ANALYZE, then the plan, in plain words in sections, written in notes/<where>.md; an answer without a plan
        does not count (1 + ERROR_FIXES tries, each with its seed, from the analysis). The code steps start from the plan
        alone, as text in their first message (not from the analysis, whose notes
        would stay in every attempt).
        The failures shown from then on are those after it."""
        self.histories.pop(where, None)  # a new plan: its code steps start a new history
        history, plan, n = self.analyzed(where, subject), "", 0
        while not plan and n <= ERROR_FIXES:
            n += 1
            if n > 1:  # the first plan goes on in the PLAN the analysis moved to
                self.state(where, "PLAN", f"plan {n}")
            messages = list(history)
            with seeded(self.llm, n - 1):
                answer, _ = self.converse(where, "PLAN", messages, PlannedAgain if self.again else Planned)
            self.folder.save_conversation(f"{where}_plan_{n}", messages)
            plan = answer.plan.strip() if isinstance(answer, Planned) else ""
            if not plan:
                self.folder.event("error", f"{where}: plan {n} has no plan: another one is asked")
        if plan:
            self.folder.write(notes_of(where), plan)
        if plan and self.again and answer.start == "new":
            self.earlier = self.folder.encodings()[-1]
            self.folder.event("decision", "the plan is to write a new encoding, not to go on from an earlier one")
        self.since[where] = len(self.folder.failures(where))
        self.folder.event("step", f"{where}: " + (f"the plan is written in {notes_of(where)}" if plan else "no plan"))
        return plan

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
        """A step of a piece of code, as an event."""
        self.folder.event("state", f"{where}: {state}" + (f" ({why})" if why else ""), state=state, where=where)

    # ------------------------------------------------------------ what the model does in a step

    def subject(self, where: str, state: str) -> str:
        """What a step on an encoding is about: in WRITE the error of the last one, or the rules to change (writing), else
        the task of the encoding (in DIAGNOSE with the rules that ground most, when the grounding took too long)."""
        kind = self.writing(where) if state == "WRITE" else ""
        if kind == "change":
            code, keys = self.folder.encoding(self.change["encoding"]), self.change["rules"]
            old, rest = text_of(code, keys) or "(none: a rule is missing)", replaced(code, keys, "").strip() or "(nothing)"
            return (f"This step changes a part of encodings/encoding_{self.change['encoding']}.lp.\n{self.attempts(where)}\n"
                    f"What was found wrong:\n{self.change['cause']}\n\n"
                    f"The rules to change:\n{old}\n\n"
                    f"What the new rules must say:\n{self.change['change']}\n\n"
                    f"The rest of the encoding, which does not change:\n{rest}\n")
        if kind == "error":
            run = self.last_run(where)
            k = run["encoding"]
            code = self.folder.encoding(k)
            earlier = self.same_error(where, run)
            error = on_code(run["error"], code) + "".join(f"\nwhy: {c}" for c in run.get("causes", []))
            repeated = prompt("agent", "error_same_as_before", count=str(len(earlier)), earlier=", ".join(f"encodings/encoding_{e}.lp" for e in earlier[-3:]),
                              lines="\n".join(error_lines(run["error"], code)) or "(the error names no line)") if earlier else ""
            template = prompt("agent", "error_in_template", names=", ".join(run["templates"])) if run.get("templates") else ""
            return f"encodings/encoding_{k}.lp does not run:\n{error}\n{repeated}{template}\n"
        run = self.last_run(where)
        heavy = self.portion_of(run["encoding"]) if state in LOOK and self.diagnosis(where) == "ground" and portions.timed_out(run) else None
        return self.code_text(state) + ("\n" + self.heavy_text(run, heavy) if heavy else "")

    def heavy_text(self, run: dict, portion: portions.Portion) -> str:
        """For DIAGNOSE, when the grounding took too long: the rules of the last encoding that ground most, what they read
        and define."""
        heavy = "\n".join(f"- {'constraints on ' + h['key'][2:] if h['key'].startswith(':-') else h['key']}: {h['ground']} ground rules"
                          for h in portion.heaviest)
        chain = run.get("explosion", {}).get("chain") or []
        grows = f"They grow from: {runner.plain(explosion_line(chain))}\n" if chain else ""
        return (f"The grounding of encodings/encoding_{run['encoding']}.lp takes too long on {', '.join(portion.instances)}. The rules that weigh most:\n{portion.code}\n\n"
                f"Their ground rules:\n{heavy}\n{grows}"
                f"They read: {', '.join(portion.inputs) or 'nothing'}\n"
                f"They define: {', '.join(portion.outputs) or 'nothing (only constraints)'}\n")

    def writing(self, where: str) -> str:
        """What WRITE writes now: the fix of a clingo error ("error"), the rules DIAGNOSE said to change ("change"), else the
        whole encoding ("")."""
        run = self.last_run(where)
        if run and run["status"] == "error" and run.get("error") != NO_CODE:
            return "error"
        return "change" if self.change else ""

    def code_field(self) -> str:
        """What the code of the answer of WRITE is."""
        return "only the rules that change, not the rest: the framework puts them together" if self.change else "the whole encoding, as clingo reads it"

    def diagnosis(self, where: str) -> str:
        """What DIAGNOSE looks into: "debug" when an instance that grounds in time is wrong, else "ground" (too slow)."""
        return (run_procedures(self.last_run(where)) or ["debug"])[0]

    def decide(self, where: str, state: str) -> str:
        """What the model is asked in a step: ANALYZE and PLAN their own task; the other steps what they ask and their
        procedures."""
        if state == "ANALYZE":
            return prompt("agent", "analyze_again" if self.again else "analyze")
        if state == "PLAN":
            parts = in_plain_words(self.proposed())
            return prompt("agent", "plan", notes=notes_of(where), plan_search_parts=TEMPLATES, and_parts=" and of the parts below" if TEMPLATES else "", plan_again=self.again,
                          start='"start": "best" to go on from the best encoding of the earlier attempts, or "new" to write another one from the beginning, ' if self.again else "",
                          parts=parts or "(none)", parts_tool=listed([SearchParts]))
        names, kind = self.procedures_of(where, state), self.writing(where) if state == "WRITE" else ""
        guide = (PROMPTS / "clingo_syntax.md").read_text(encoding="utf-8").strip()
        reminder = {"reminder": guide + "\n\n"} if state in REMINDED and kind != "error" else {"reminder": ""}
        if state in LOOK:
            return prompt("agent", "diagnose", act=ACT[self.diagnosis(where)], look_runs=str(LOOK_RUNS), asp_tools=listed(self.asp_tools()), procedure=procedure_text(names), **reminder,
                          analysis=self.traces(where))
        return prompt("agent", "write", code_field=self.code_field(),
                      act=ACT[kind or state], asp_tools=listed(self.asp_tools()), templates_how_to_apply=TEMPLATES, procedure=procedure_text(names), **reminder)

    def traces(self, where: str) -> str:
        """What the framework worked out of the last run, for a diagnosis: "debug", how the constraints at fault come to be
        violated; "ground", where the grounding grows and how to write the heavy rules again. The history does not keep it:
        only the values of a violation, and the chain on one line, are in the subject."""
        run, kind, text = self.last_run(where) or {}, self.diagnosis(where), ""
        if kind == "debug":
            found = [c for part in ("unsat", "rejection") for c in (run.get(part) or {}).get("found", []) if c.get("blame")]
            lines = "\n".join(f"{runner.plain(c['rule'])[:200]}\n" + "\n".join(f"  {line}" for line in c["blame"]) for c in found)
            if len(lines) > BLAME_CHARS:
                lines = lines[:BLAME_CHARS].rpartition("\n")[0] + "\n... (cut)"
            return f"How the violated constraints come about, from an answer set of the other rules:\n{lines}\n\n" if found else ""
        grown = run.get("explosion", {})
        if grown.get("chain"):
            text += f"Where the grounding grows on {grown.get('instance', '')}, counted for {runner.GROUND_COUNT} seconds:\n{runner.plain(explosion_text(grown['chain']))}\n\n"
        if run.get("shrink"):
            text += "How the heavy rules can be written again:\n" + "\n".join(f"- {runner.plain(t)}" for t in run["shrink"]) + "\n\n"
        return text

    def procedures_of(self, where: str, state: str) -> list[str]:
        """The procedures of a step: WRITE write and templates, or those of the error, or change (writing); DIAGNOSE those of the last run."""
        run = self.last_run(where) or {}
        if state == "WRITE":
            kind = self.writing(where)
            return error_procedures(run) if kind == "error" else ["change"] if kind else ["write"] + ["templates"] * TEMPLATES
        return run_procedures(run) or ["debug"]

    def code_text(self, state: str) -> str:
        """The task of the direct encoding: the attempts, the last wrong encoding, and the searches not to repeat; in
        ANALYZE and PLAN nothing: their task says it all."""
        if state in PLAIN:
            return ""
        keywords, last = self.searched("direct"), self.last_fields("direct")
        step = "This step looks into the last encoding, which is wrong or too slow." if state in LOOK else "This step writes the encoding of the problem of problem.md."
        pieces = [f"Templates already searched, and not used: {'; '.join(keywords)}.\n" if keywords else "",
                  self.attempts("direct"),
                  "Encoding {worse} was {no_better} encoding {kept}: this step starts from encoding {kept}.\n".format(**last) if last.get("worse") else "",
                  "The last encoding, {path}, gives wrong results ({run_path}):\n{report}\n\nIts code:\n{wrong_code}\n".format(**last) if last else ""]
        return step + "\n" + "".join(pieces) + "\n"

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
        """The encodings of a phase (direct), without those of earlier attempts when the plan is to write a new one."""
        return [k for k in self.folder.encodings() if k > self.earlier and self.folder.encoding_info(k).get("phase") == where]

    def without_code(self, where: str) -> int:
        """The last answers of a phase without code, in a row: each time the same task is asked again."""
        count = 0
        for k in reversed(self.written(where)):
            if (self.folder.run(k) or {}).get("error") != NO_CODE:
                break
            count += 1
        return count

    def last_run(self, where: str) -> dict | None:
        """The run of the encoding the steps of a phase work on: the last one, or the one kept when the last was worse
        (restored); None when there is none."""
        mine, back = self.written(where), self.restored(where)
        return self.folder.run(back[1] if back else mine[-1]) if mine else None

    def restored(self, where: str) -> tuple[int, int] | None:
        """(the last encoding of a phase, the one kept) when the last, a failed attempt, is right on fewer instances
        than the one kept, or on as many and slower: the next step works on the one kept, not on a worse change. Not while a clingo error of the
        last is being fixed."""
        mine, kept = self.written(where), self.folder.kept()
        if not mine or kept not in mine or kept == mine[-1] or self.errors.get(where, 0):
            return None
        return mine[-1], kept

    def last_fields(self, where: str) -> dict:
        """What code_text says of the last encoding of a phase, when it ran with
        wrong results ({} otherwise); "worse" is empty when the step does not go back to an earlier encoding."""
        run = self.last_run(where)
        if not run or run["status"] != "wrong":
            return {}
        k, back = run["encoding"], self.restored(where)
        slow = "ground" in run_procedures(run)  # the statistics only when an instance takes too long
        return {"path": f"encodings/encoding_{k}.lp", "run_path": f"runs/encoding_{k}.json", "report": runner.report(run, statistics=slow), "wrong_code": self.folder.encoding(k).strip(),
                "worse": str(back[0]) if back else "", "kept": str(k),
                "no_better": self.no_better(*back) if back else ""}

    def searched(self, where: str) -> list[str]:
        """The keywords searched in a phase, when none of its encodings applies a library template."""
        mine = [self.folder.encoding_info(k) for k in self.written(where)]
        if any(t.startswith(("@dumbo/", "@lib/")) for i in mine for t in i.get("templates", [])):
            return []
        calls = [read(m.get("content") or "", [SearchTemplates]) for i in mine if i.get("conversation")
                 for m in self.folder.read(i["conversation"]) or [] if m.get("role") == "assistant"]
        return list(dict.fromkeys(c.keywords.strip() for c in calls if c and c.keywords.strip()))

    def system(self, state: str) -> str:
        """The system prompt of a step: ANALYZE and PLAN have their own, in plain words, without the steps on the code."""
        if state in PLAIN:
            return prompt("agent", "system_analyze_plan", tools=listed(PLAIN_TOOLS))
        return prompt("agent", "system_write_diagnose", tools=listed(READ_TOOLS))

    # ------------------------------------------------------------ the conversation of a step

    def step(self, where: str, state: str, subject: str, answer: type[Answer]) -> tuple[Answer | None, str, str]:
        """One conversation on the encoding (where), from a step. WRITE goes on with its history since the plan, or
        since the last failed attempt (coding); DIAGNOSE starts clean. The answer (None when there is none), the step it ended
        in, the path of the saved conversation."""
        self.state(where, state, {"debug": "wrong results", "ground": "too slow"}[self.diagnosis(where)] if state in LOOK else "")
        before = self.histories.get(where)
        if before:  # a code step after another: the same history, then the files now, its subject and what it asks
            messages = before + [{"role": "user", "content": self.told(where, state, subject, plan=False) + self.decide(where, state)}]
        else:
            messages = self.opening(where, state, subject)
        base = self.last_run(where)
        start, noted = len(before) if before else 1, len(self.notes)
        self.useless, self.ready = [], ""
        try:
            call, state = self.converse(where, state, messages, answer)
        finally:
            self.end_running()  # an answer does not wait for it
        if state in CODE:
            runs = self.clingo_runs(messages[start:], base["encoding"] if base else None)
            told = subject + notes_text(self.notes[noted:]) if before else self.told(where, "WRITE", subject, files=False)
            self.remember(where, before or messages[:1], told + runs, call, messages)
        return call, state, self.folder.save_conversation(where, messages)

    def clingo_runs(self, messages: list[dict], k: int | None) -> str:
        """The runs of clingo of a step, for its history: on which instance, what the program held against encoding k
        (the one the step started from), and their outcome; "" when it ran none."""
        base = self.folder.encoding(k) if k else ""
        lines = []
        for i, m in enumerate(messages):
            if m.get("role") != "assistant":
                continue
            try:
                call = json.loads(m.get("content") or "")
            except ValueError:
                continue
            if not isinstance(call, dict) or call.get("tool") != "clingo":
                continue
            result = messages[i + 1]["content"] if i + 1 < len(messages) and messages[i + 1].get("role") == "user" else ""
            if result.startswith(GOES_ON):  # its outcome came later
                result = next((m["content"][m["content"].index(ENDED):] for m in messages[i + 2:] if m.get("role") == "user" and ENDED in m["content"]), "")
            code = call.get("code") or ""
            if self.is_file(code):
                call, code = call | {"path": code}, ""
            if not code and call.get("path"):
                file = self.folder.path / str(call["path"]).strip().removeprefix("./")
                code = file.read_text(encoding="utf-8") if file.is_file() else ""
            held = program_text(code, base, f"encodings/encoding_{k}.lp")
            lines.append(f"{len(lines) + 1}. on {call.get('instance') or 'no instance'}: {outcome_text(result)}; the program: {held}")
        return ("\n\nYour runs of clingo in this step, before your answer:\n" + "\n".join(lines)) if lines else ""

    def remember(self, where: str, before: list[dict], subject: str, call, messages: list[dict]) -> None:
        """The history the next code step on where starts from: the one before (the system prompt the first time), then
        this step's subject and its answer; the instructions of the step and its tool calls are left out."""
        answered = messages[-1] if isinstance(call, Answer) and messages[-1].get("role") == "assistant" else None
        kept = {k: v for k, v in answered.items() if k in ("role", "content")} if answered else None
        self.histories[where] = before + ([{"role": "user", "content": subject}, kept] if kept else [])

    def converse(self, where: str, state: str, messages: list[dict], answer: type[Answer],
                 until: str | None = None) -> tuple[Answer | None, str]:
        """The turns of the LLM until it answers or stops at until; at most TOOL_CALLS tool calls per step (then
        ANALYZE goes to PLAN, the others answer at once). A tool call
        naming another allowed step moves the conversation there. The answer (or None) and the step it ended in."""
        runs = 0  # of clingo
        calls, reads, llm = 0, read_in(messages), self.llm  # reads: the files whose text is above, and how many times read
        while True:
            if notes := self.heard():
                self.notes += notes
                messages.append({"role": "user", "content": notes_text(notes)})
            if calls >= TOOL_CALLS and state == "ANALYZE":  # enough reading: the plan
                state, calls = "PLAN", 0
                self.state(where, state, f"{TOOL_CALLS} calls of analysis")
                messages.append({"role": "user", "content": self.decide(where, state)})
                if state == until:
                    return None, state
            last = calls >= TOOL_CALLS or state in LOOK and runs >= LOOK_RUNS
            if last:
                text = LAST + (BEST.format(self.code_field()) if state in CODE else "")
                messages.append({"role": "user", "content": text})
            paths = self.unread(read_in(messages))  # a file whose text is in the conversation is out of reach
            classes = tools(state) if state == "ANALYZE" else ([] if last else tools(state)) + [answer]  # ANALYZE: commands only
            classes = [c for c in classes if (c is not Cat or paths["cat"]) and (c is not CheckPiece or reference(self.folder))]
            classes = (RUN_TOOLS if self.running and not last else []) + classes
            with llm.tagged(where=where, state=state):  # the usage of the turn (support/stats.py)
                call = self.turn(llm, messages, classes, "last (answer only)" if last else str(calls + 1), self.steps(where, state), state, paths)
            if isinstance(call, Found) and not last and (unknown := named(call.rules, self.folder.encoding(self.last_run(where)["encoding"]))[1]):
                calls += 1
                messages.append({"role": "user", "content": "These rules are not in the encoding as you wrote them: copy each one whole, as it is in it, and "
                                                            "answer again.\n" + "\n".join(unknown)})
                continue
            if isinstance(call, Answer) or (call is None and last):
                return call, state
            runs += isinstance(call, Clingo)
            calls += not isinstance(call, Wait)  # a run has its own limits
            if call is None:
                messages.append({"role": "user", "content": UNREAD})
                continue
            with llm.tagged(where=where, state=state):
                result = self.execute(call, llm, reads)
            messages.append({"role": "user", "content": result})
            if state in CODE and self.ready:  # the run on all the instances says what comes next
                self.folder.event("decision", "a whole program is right on an instance, or too slow: it is run on all of them")
                return answer(tool="answer", strategy=self.change.get("change") or "the first whole program", code=self.ready, next_step=state), state
            if state in CODE and TRIES and len(self.useless) >= TRIES:
                return self.best_tried(answer, state), state
            moved = self.moved(where, state, call.next_step)
            if moved != state:  # PLAN counts its calls again; the other moves go on counting
                state, calls = moved, 0 if moved == "PLAN" else calls
                self.state(where, state, "the model moved")
                messages.append({"role": "user", "content": self.decide(where, state)})
                if state == until:
                    return None, state

    def best_tried(self, answer: type[Answer], state: str) -> Answer:
        """The answer of a step whose last TRIES programs did no better: the best program run with clingo, the latest of
        those as good. Run as an encoding, it is wrong: the next step starts clean, from the best encoding."""
        saved = {self.folder.encoding(k).strip() for k in self.folder.encodings()}
        code = max([c for c in reversed(self.trials) if c not in saved] or [self.useless[-1]], key=lambda c: sum(self.trials[c].values()))
        self.folder.event("decision", f"{TRIES} programs in a row did no better: the best one is the answer of the step")
        return answer(tool="answer", strategy="the best program you ran with clingo in a step whose last ones did no better", code=code, next_step=state)

    def opening(self, where: str, state: str, subject: str) -> list[dict]:
        """The history a step starts from: the system prompt and one message with the files, the subject, the plan and
        what the step asks."""
        text = self.told(where, state, subject) + self.decide(where, state)
        return [{"role": "system", "content": self.system(state)}, {"role": "user", "content": text}]

    def told(self, where: str, state: str, subject: str, plan: bool = True, files: bool = True) -> str:
        """The start of a step's message: the files of the folder now, the subject, and the problem and the plan
        (not in ANALYZE and PLAN), with the interfaces of the templates it names and of those close to its sentences."""
        written = self.plan(where) if plan and state not in ("ANALYZE", "PLAN") else ""
        found = self.found(written)
        templates = f"\n\nTemplates of the library that may be useful:\n{catalogue(found)}\n" if found else ""
        file = self.folder.path / "problem.md"
        problem = file.read_text(encoding="utf-8").strip() if (written or not PLANNING) and file.is_file() else ""
        python = reference_text(reference(self.folder)) + "\n" if plan and state not in PLAIN and reference(self.folder) else ""
        return ((f"The files of the problem folder (your memory), as they are now:\n{self.folder.listing(PLAIN_FILES if state in PLAIN else FILES)}\n\n" if files else "") +
                (f"{PROBLEM}{problem}\n\n" if problem else "") +
                (f"Your plan, saved in {notes_of(where)}{'; the templates it names are proposals' if TEMPLATES else ''}:\n{written}{templates}\n\n" if written else "") + python + f"{subject}\n" + (notes_text(self.notes) if plan else ""))

    def found(self, plan: str) -> list:
        """The templates whose interfaces go under a plan: those it names, then those close to its sentences, up to
        PLAN_TOP in all (every one it names)."""
        if not plan:
            return []
        named = self.named(plan)
        close = [t for t in self.searched_once("plan", plan, self.search) if t not in named]
        return named + close[:max(0, PLAN_TOP - len(named))]

    def proposed(self) -> list:
        """The templates close to the sentences of the problem, proposed to PLAN."""
        file = self.folder.path / "problem.md"
        return self.searched_once("problem", file.read_text(encoding="utf-8"), self.search_plain) if file.is_file() else []

    def searched_once(self, what: str, text: str, search: Search) -> list:
        """The templates a search finds for a text, searched once (by words when the embedder does not answer)."""
        if text not in self.plan_templates:
            self.plan_templates[text] = search.for_plan(text) if what == "plan" else search.for_problem(text)
            if search.failed:
                self.folder.event("error", f"templates for the {what} searched by words, the embedder does not answer: {search.failed}")
            if self.plan_templates[text]:
                self.folder.event("step", f"templates found for the {what}: " + ", ".join(t.call for t in self.plan_templates[text]))
        return self.plan_templates[text]

    def named(self, plan: str) -> list:
        """The templates of the library a plan names, by the name they are applied with (the longest, where two names start
        at the same place)."""
        by_call = {t.call.lower(): t for t in self.library}
        if not by_call:
            return []
        names = "|".join(re.escape(c) for c in sorted(by_call, key=len, reverse=True))
        return [by_call[c] for c in dict.fromkeys(f.lower() for f in re.findall(rf"(?:{names})(?!\w)", plan, re.IGNORECASE))]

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
        """One message of the LLM under the schema, with reasoning at THINK (none in ANALYZE, up to THINK_LIMIT tokens in the
        steps LIMITED): its call (None when unreadable). paths: the paths cat and grep may still give. An empty message (all
        reasoning, no answer, or stopped by THINK_LIMIT, LLM_TIMEOUT or a rule it drafts) is not kept: the same turn is asked again at once, with that reasoning in a message and
        without reasoning again, and the answer keeps it as its reasoning; it counts as one turn. A reasoning that drafts a rule
        is asked for a run of clingo, and nothing else. state: the step it is
        in, the next step of a native tool call that names none."""
        progress.step("llm", f"turn {label}: waiting for the LLM", status="waiting", turn=label)
        progress.bind()  # the events of the streamed answer (core/llm.py) are of this run
        start, tokens, used = time.time(), getattr(llm, "tokens", 0), len(llm.usage)
        schema = restricted(schema_of(classes, steps), paths or {})
        # what it drafted in a reasoning before is not new: it is stopped once for a rule, not at every turn that says it again
        shown = squeezed("\n".join(f"{m.get('content') or ''}\n{m.get('thinking') or ''}" for m in messages))
        until = (lambda reasoning: drafted(reasoning, shown)) if Clingo in classes else None
        message = native_call(llm.chat(messages, think=level_of(llm, state), schema=schema, most=THINK_LIMIT if state in LIMITED else 0, until=until), state)
        if not (message.get("content") or "").strip():  # it reasoned and answered nothing: the answer from that reasoning
            reasoning = (message.get("thinking") or message.get("reasoning_content") or "").strip()
            cut = getattr(llm, "cut", False)
            rule = until(reasoning + "\n") if cut and until else ""
            if rule:
                self.folder.event("step", f"turn {label}: the reasoning began to write code, stopped after {len(reasoning)} characters: "
                                          f"clingo is asked instead ({rule[:RULE_SHOWN]})")
                asked, classes = "reasoning_wrote_code", [Clingo]
                schema = restricted(schema_of(classes, steps), paths or {})
            else:
                self.folder.event("error", f"turn {label}: an empty answer, asked again from its reasoning, without reasoning again "
                                           f"({len(reasoning)} characters of reasoning{f', stopped at {THINK_LIMIT} tokens' if cut else ''}; not counted)")
                asked = "reasoning_without_answer"
            told = [{"role": "user", "content": prompt("agent", asked, reasoning=reasoning)}] if reasoning else []
            message = native_call(llm.chat(messages + told, think="false", schema=schema), state)
            message |= {"thinking": reasoning} if reasoning else {}  # kept as the reasoning of the answer
        messages.append(message)
        call = read(message.get("content") or "", classes)
        progress.step("llm", f"turn {label}: answered ({call.tool if call else 'unreadable'}, next step {call.next_step if call else '-'})",
                      status="answered", turn=label, tokens=getattr(llm, "tokens", 0) - tokens, seconds=progress.since(start),
                      whole={"tool": call.tool if call else "", "thinking": message.get("thinking") or message.get("reasoning_content") or "",
                             "read": sum(u.get("read", 0) for u in llm.usage[used:]), "generated": sum(u.get("generated", 0) for u in llm.usage[used:])})
        return call

    # ------------------------------------------------------------ the execution of a tool call

    def execute(self, call: Call, llm: LLM, reads: Counter | None = None) -> str:
        """The result of a tool call (a repeated call runs again). A file read again with cat says how many times the
        step has read it (reads: the counts of the step), and every cat ends with the checklist of the files it has read."""
        args = call.model_dump(exclude={"tool", "next_step"})
        progress.step("tool", f"{call.tool}: {args.get('code') or args.get('keywords') or json.dumps(args)}", tool=call.tool, whole={"args": args})
        with llm.timed("tool", tool=call.tool):
            result = self.tool(call.tool, args)
            if self.running and not isinstance(call, (Clingo, Wait, Stop)) and (ended := self.look(0)):
                result += f"\n\n{ended}"
        if isinstance(call, Cat) and reads is not None:
            path = call.path.strip().removeprefix("./")
            reads[path] += 1
            n = reads[path]
            result = f"(you have read this file {n} times in this step)\n{result}" if n > 1 else result
            result = f"{result.rstrip()}\n\n{self.checklist(reads)}"
        progress.step("result", f"{call.tool}: {result}", tool=call.tool, whole={"result": result})
        self.folder.event("tool", f"{call.tool} {json.dumps(args, ensure_ascii=False)[:300]}", tool=call.tool, result=result[:500], echo=False)
        return result

    def files(self) -> list[str]:
        """The files of the folder the agent sees, now."""
        return [str(f.relative_to(self.folder.path)) for f in sorted(self.folder.path.rglob("*")) if f.is_file() and self.folder.visible(f)]

    def unread(self, reads: Counter) -> dict[str, list[str]]:
        """The paths a step may still give, by tool: cat the files it has not read; grep all of them, their
        folders, or "" (all)."""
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
        """The matching lines, each after the name of its file unless the path names one file."""
        found, regex = [], re.compile(pattern)
        root = self.folder.inside(path or ".")
        if root != self.folder.path and not self.folder.visible(root):  # a hidden file named, as .checker
            return f"there is no file {path} (see the files of the folder)"
        files = [root] if root.is_file() else sorted(f for f in root.rglob("*") if f.is_file() and self.folder.visible(f))
        for f in files:
            name = "" if f == root else f"{f.relative_to(self.folder.path)}: "
            found += [name + line for line in self.shown(f).splitlines() if regex.search(line)]
        return "\n".join(found) or "no match"

    def tool_echo(self, path: str, text: str) -> str:
        relative = self.folder.inside(path).relative_to(self.folder.path)
        if relative.parts[0] in INPUTS:
            return f"{path} is an input of the problem: it cannot be written"
        if relative.parts[0] in NOTES:
            self.folder.write(str(relative), text)
            return f"written {relative} ({len(text)} characters); it cannot be read again"
        if not self.folder.visible(self.folder.inside(path)) or relative.parts[0] in FRAMEWORK:
            return (f"{path} is written by the framework, it cannot be written: your answer gives the code, and the framework "
                    "saves it; write your own files elsewhere (e.g. facts/)")
        self.folder.write(str(relative), text)
        return f"written {relative} ({len(text)} characters)"

    def is_file(self, text: str) -> bool:
        """Whether a text is just the path of a file of the folder the agent sees."""
        return text.strip().removeprefix("./") in self.files()

    def tool_clingo(self, code: str = "", path: str = "", instance: str = "") -> str:
        if self.is_file(code):  # the name of a file written as the code (the schema asks for both fields)
            code, path = "", code.strip()
        if not code and path and not self.folder.visible(self.folder.inside(path)):  # as a file of notes/
            return self.tool_cat(path)  # there is no file
        code = without_prolog(code or (self.tool_cat(path) if path else ""))
        if not code.strip():
            return "give the code, or the path of a file with it"
        if instance.strip() and not path.strip():
            code = self.composed(code)
        before = self.end_running()
        if not any(self.trials.get(self.ready, {}).values()):  # the run before was too slow: this one takes its place
            self.ready = ""
        result = self.clingo_run(code, instance)
        if isinstance(result, str):
            return before + result
        self.running = (result, code, instance)
        return before + self.look(CLINGO_LOOK or None)

    def tool_check_piece(self, code: str, condition: int = 0) -> str:
        known = reference(self.folder)
        code = without_prolog(code)
        if not code.strip():
            return "give the code of the piece"
        if refused := hidden_error(code, self.hidden) or directive_error(code):
            return refused
        program, error, _ = expand(code)
        if error:
            return error
        every = range(len(known["conditions"]))
        asked = [condition - 1] if condition - 1 in every else list(every)
        found = check(program, self.folder.instances()[known["instance"]], known, asked)
        if found.get("error"):
            found["error"] = on_code(located(found["error"], code)[0], code)
        return f"On {known['instance']}:\n{piece_text(known, found, asked)}"

    def look(self, seconds: float | None) -> str:
        """The run of clingo that goes on, looked at after at most seconds (None: at its end): its result when it ended, else where it is and
        what the model can do ("" when seconds is 0)."""
        run, code, instance = self.running
        late, result = time.time() - run.start > 1, run.wait(seconds)
        if result is None:
            return (f"{GOES_ON}{f' on {instance}' if instance else ''}: {run.where()}. It goes on while you think. It is stopped after "
                    f"{TOOL_GROUND} s of grounding or {TOOL_SOLVE} s of solving. You can let it go on, stop it, or use another tool "
                    f"meanwhile (another run of clingo, or your answer, stops it):\n{listed(RUN_TOOLS)}") if seconds else ""
        self.running = None
        return (f"{ENDED}{f' on {instance}' if instance else ''} ended.\n" if late else "") + self.outcome(code, instance, result)

    def end_running(self) -> str:
        """Stop the run of clingo that goes on, if any; what is said of it. One that ended meanwhile, at its end or at the limits,
        gives its result."""
        if not self.running:
            return ""
        if ended := self.look(0):
            return f"{ended}\n\n"
        run, code, instance = self.running
        self.running = None
        where = run.where()
        self.tried(code, instance, False)
        run.stop()
        self.folder.event("step", f"clingo stopped{f' on {instance}' if instance else ''}: {where}")
        return f"{ENDED}{f' on {instance}' if instance else ''} was stopped.\nstatus: STOPPED ({where})\n\n"

    def tool_wait(self, comment: str = "") -> str:
        return self.look(CLINGO_WAIT)

    def tool_stop(self, comment: str = "") -> str:
        return self.end_running().strip()

    def outcome(self, code: str, instance: str, result: dict) -> str:
        """The result of a run of clingo as the model reads it."""
        lines = [f"status: {result['status']}", f"seconds: {json.dumps(result.get('times', {}))}, ground rules: {result.get('rules', 0)}"]
        lines += [f"error: {on_code(located(result['error'], code)[0], code).removeprefix('error: ')}"] if result["error"] else []
        lines += [f"why: {c}" for c in result.get("causes", [])]
        lines += [f"clingo says: {on_code(located(m, code)[0], code)}" for m in result["messages"][:10]] if not result["error"] else []  # an error has them all
        lines += [f"answer sets (at most {MODELS}, the optimal ones when it optimizes):\n{shorten(result['answers'][-MODELS:], ATOMS)}"] if result["answers"] else []
        lines += [f"note: {note}"] if not result["error"] and (note := runner.optimum_note(expand(code)[0])) else []
        return "\n".join(lines + self.checked(code, instance, result))

    def checked(self, code: str, instance: str, result: dict) -> list[str]:
        """A run of the tool clingo on an instance checked as an answer, as the run of an encoding is, and remembered (trials);
        what the model reads of it: nothing when the program is not an encoding (whole), or nothing is known of what the
        instance must give."""
        name = instance.strip().removesuffix(".lp")
        if result["status"] == "UNKNOWN" and self.tried(code, instance, False):  # a whole program, too slow
            self.ready = code.strip()
        if not TRIALS or not name or result["status"] not in ("SAT", "UNSAT") or not (program := self.whole(code, name)):
            return []
        expected = self.folder.expected(name)
        errors, _ = runner.answer_errors(program, self.folder.instances()[name], expected, result)
        found = self.tried(code, instance, not errors)
        if not expected:
            return []
        if errors:
            return ["checked as an answer, it is wrong: " + "\n".join(" ".join(e.split())[:600] for e in errors)]
        self.ready = code.strip()
        right = [n for n, ok in found.items() if ok]
        every = len(right) == len(self.folder.instances())
        return [f"checked as an answer, it is right; this program is right on {', '.join(right)}" +
                (", all the instances: answer now" if every else " (it is kept, in case your answer does worse)")]

    def whole(self, code: str, name: str) -> str:
        """A program run on an instance, its templates expanded, when it can be an encoding; "" for a piece, which does not show the
        output, for a test of the rules on a known solution, which is given the output (gives_output), and for one that holds
        facts of the instance (holds_input)."""
        program, asked = expand(code)[0], output_asked(self.folder.problem())
        test = gives_output(program, asked, self.folder.expected(name)) or holds_input(program, self.folder.instances().get(name, ""))
        return "" if test or output_errors(program, asked) else program

    def tried(self, code: str, instance: str, right: bool) -> dict:
        """Remember a whole program run on an instance (trials), and count it when it is wrong or too slow and no better than
        the best so far (useless); the instances it was run on. What is not an encoding (whole) is not remembered."""
        name = instance.strip().removesuffix(".lp")
        if not TRIALS or not name or not self.whole(code, name):
            return {}
        kept = self.folder.kept()
        best = max([sum(t.values()) for t in self.trials.values()] + [0, runner.right(self.folder.run(kept)) if kept else 0])
        found = self.trials.pop(code := code.strip(), {}) | {name: right}
        self.trials[code] = found  # the last one run is the last
        self.trying(self.trials)
        if sum(found.values()) > best:
            self.useless = []
        elif not right and code not in self.useless:
            self.useless.append(code)
        return found

    def clingo_run(self, code: str, instance: str) -> Running | str:
        """clingo started on code, its templates expanded, with an instance's facts; a text when it cannot run (also when it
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
        return Running(program + "\n" + facts, models=0 if optimize else MODELS, timeout=TOOL_SOLVE, ground_limit=TOOL_GROUND,
                       own=(own_part(code), facts, sorted(runner.inputs(self.folder))))

    def tool_search_parts(self, keywords: str) -> str:
        return self.search_plain(keywords)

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


PROCEDURES = {"write": "write_first_program", "templates": "write_with_templates", "change": "write_changed_rules", "fix": "write_after_clingo_error",
              "debug": "diagnose_wrong_result", "ground": "diagnose_too_slow"}  # the file of each procedure, in core/prompts/agent/


def procedure_text(names: list[str]) -> str:
    """The procedures of a step (PROCEDURES)."""
    return "\n\n".join(prompt("agent", PROCEDURES[n], report_names=REPORT_NAMES if HINTS else "").strip() for n in dict.fromkeys(names))


def error_lines(error: str, code: str) -> list[str]:
    """The lines of the code a clingo error names."""
    lines = code.splitlines()
    found = [int(n) for n in re.findall(r"line (\d+)", error)]
    return list(dict.fromkeys(lines[n - 1].strip() for n in found if 0 < n <= len(lines)))


def error_key(error: str, code: str) -> str:
    """A clingo error without its positions, with the lines it names."""
    return re.sub(r"line \d+(:\d+(-\d+)?)?", "line", error).strip() + "\n" + "\n".join(error_lines(error, code))


def notes_text(notes: list[str]) -> str:
    """The notes the user wrote while the agent worked (the box of the screen), as the model reads them; "" for none."""
    return "\nThe user, who is following your work, wrote:\n" + "\n".join(f"- {n}" for n in notes) + "\n" if notes else ""


def notes_of(where: str) -> str:
    """The file of the plan of a piece of code."""
    return f"notes/{where}.md"


def run_procedures(run: dict | None) -> list[str]:
    """The procedures of a wrong run: debug (wrong on an instance whose grounding and solving end in time), ground (the
    grounding or the solving of an instance takes too long); none otherwise."""
    if not run or run.get("status") != "wrong":
        return []
    failed = [i.get("errors", []) for i in run.get("instances", {}).values() if i.get("errors")]
    slow = [e for e in failed if any("takes more than" in x for x in e)]  # stopped: its other errors (UNKNOWN) come from that
    return (["debug"] if len(slow) < len(failed) else []) + (["ground"] if slow else [])


def spans_text(portion: portions.Portion) -> str:
    """The lines of a portion: 3-5, 9."""
    return ", ".join(f"{a}-{b}" if b > a else str(a) for a, b in portion.spans)


def error_procedures(result: dict) -> list[str]:
    """The procedures of an encoding that does not run: templates for a template call, else fix (and templates
    when the error is inside a template)."""
    error = result.get("error", "")
    if re.search(r"dumbo-asp cannot expand|__apply_template__ calls are not ended|there is no template", error):
        return ["templates"]
    return ["fix"] + (["templates"] if result.get("templates") else [])
