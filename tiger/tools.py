"""The tools of a session on one node: what the agent can do, as Claude Code does with its own tools. Each tool is a
method of Workbench that does the work (in the node's folder, through tiger's modules) and returns what the model
is told; `definitions` gives their schemas, for the model.

The model works on a draft, as Claude Code works on a file: it writes it once, then edits it, and every change comes
back with the draft's results on the examples. A draft that does better than every attempt so far, or passes every
example, is recorded as an attempt by tiger, and becomes the solution: the model never records it itself.

    write      the whole draft; its results on the examples come back
    edit       replace a piece of the draft (exact text); its results come back
    read       the draft, with line numbers
    run        the draft (or some rules alone), plus rules of the moment, on one input: its answer sets
    template   the documentation of a template (never its rules)
    find_templates   the templates that best match the model's words (dumbo-asp's, the shared library's, the tree's)
    plan       before the first draft of a node: its parts, and whether to split it (then as decompose) or not
    skill      a note on ASP for a kind of problem (tiger/skills.py); tiger also gives one when a result shows its issue
    todo       the model's plan for the node, as Claude Code's TodoWrite: the whole list each time, kept with the node
    remember   a note in the memory of the tree (memory.md), read by every later session
    add_examples   write examples (the human's are never replaced)
    decompose  write subproblems (or split the program into its parts), then solve each in a session of its own;
               examples and this node's program are optional (each subproblem written on its own)
    subproblem work on a subproblem again, in a session of its own (a blamed one gets its counterexample first)
    ask        a question for a human: the session ends, and the node waits for the answer
    done       end the session: refused unless the node passes its examples (or fails only those it disputes)

tiger's findings come with the results, as reminders: constraints no example tests, a node stuck on the same
failures, a subproblem that cannot give what the node needs (blame).
"""

import asyncio
import inspect
import re
from dataclasses import dataclass, field
from typing import Awaitable, Callable

import yaml
from pydantic_ai import RunContext, Tool
from pydantic_ai.tools import ToolDefinition
from pydantic_ai.toolsets import AbstractToolset, FunctionToolset

from tiger import arguments, asp, attempts, checks, context, lint, memory, mutants, skills, splits, state, templates, tree
from tiger import examples as ex  # "examples" is the argument of add_examples
from tiger.checks import clean_code
from tiger.node import EXAMPLES, SUB, Node, init

RUN_MODELS = 3  # answer sets shown by run
RUN_CHARS = 1500  # of each one
RUN_TIMEOUT = 10.0
TOOL_CHARS = 6000  # a tool's answer, at most
SCRATCH = "conversations"  # in a node's folder, out of git: the conversations and the draft
DRAFT = f"{SCRATCH}/draft.lp"  # the draft, saved at each change: a session stopped loses nothing
TODO = f"{SCRATCH}/todo.yaml"  # the to-do list, kept as the draft is (a later session sees it)
TODO_STATES = ("pending", "in_progress", "done")
BLOCKERS = ["example", "text", "interface", "part", "other"]  # what an ask is about
RUNS = 6  # run calls in a row (no change to the draft or the examples) after which tiger says so, again every RUNS
FLAT = 5  # changes of the draft in a row with no improvement, before decompose is suggested
ASYNC_TOOLS = ("plan", "decompose", "subproblem")  # they may run a session on a subproblem
NOT_TOOLS = ("call", "acall", "notes", "results", "offered", "toolset")
EXAMPLE_TOOLS = ("run", "skill", "todo", "add_examples", "ask", "done")  # a session that writes examples (tiger examples)


def scratch(node: Node):
    """The node's folder for what is not to keep in git (made, with its .gitignore, when missing)."""
    folder = node.path / SCRATCH
    folder.mkdir(exist_ok=True)
    if not (folder / ".gitignore").exists():
        (folder / ".gitignore").write_text("*\n")  # out of git, also outside this repository
    return folder


def todo_items(node: Node) -> list[dict]:
    file = node.path / TODO
    return (yaml.safe_load(file.read_text()) or []) if file.exists() else []


def todo_text(items: list[dict]) -> str:
    marks = {"pending": "[ ]", "in_progress": "[>]", "done": "[x]"}
    return "\n".join(f"{marks.get(i.get('status'), '[ ]')} {i.get('text', '')}" for i in items)


def saved_draft(node: Node) -> str:
    """The draft an earlier session left ('' when none)."""
    file = node.path / DRAFT
    return file.read_text() if file.exists() else ""


def _string(description: str) -> dict:
    return {"type": "string", "description": description}


def _tool(name: str, description: str, properties: dict, required: list[str]) -> dict:
    """A tool in the form of Claude Code's: what it does, then a list of notes on its use (lines starting "- ")."""
    lines = [line.strip() for line in description.strip().splitlines()]
    text, notes = [], []
    for line in lines:
        if line.startswith("- "):
            notes.append(line)
        elif notes:
            notes[-1] += " " + line
        else:
            text.append(line)
    description = " ".join(text) + ("\n\n" + "\n".join(notes) if notes else "")
    return {"type": "function", "function": {"name": name, "description": description,
                                             "parameters": {"type": "object", "required": required,
                                                            "properties": properties}}}


SUBPROBLEM = arguments.schema(arguments.Subproblem, examples=arguments.EXAMPLE)
PART = arguments.schema(arguments.Part)
EXPECTATIONS = """- The expectation comes from the text, worked out by hand: never from what the draft gives. Say what you are
sure of: "sat", "contains" or "rejects" a whole output you checked rule by rule, "cautious" / "never" an atom the
text forces or forbids. A count ("models") only for an input small enough to list every answer set by hand: then
"all", with the list.
- "expect": "sat" (false: no answer set), "models" (how many, on the output predicates), "contains" /
"rejects" (outputs that must / must not be answer sets), "all" (exactly these outputs), "optimum" (the optimal cost
per level), "cautious" / "brave" / "never" (atoms true in every / some / no answer set). An output is facts,
"a(1). b(2)." ("" for an empty one).
- Include one that a program accepting too much would fail (sat false, rejects, models, all or never)."""


def definitions(node: Node, only: tuple[str, ...] | None = None, plan: bool = False,
                split: bool = True) -> list[dict]:
    """The tools offered on node (subproblem only when it has some); plan, while the node must be planned first;
    no decompose without split (decomposition off, or too deep); with only, just those."""
    found = [d for d in _definitions(node) if (plan or d["function"]["name"] != "plan")
             and (split or d["function"]["name"] != "decompose")]
    return [d for d in found if d["function"]["name"] in only] if only else found


def _definitions(node: Node) -> list[dict]:
    prefix = node.template_name
    found = [
        _tool("write", """Write the whole draft of this node's program. The draft is then run on every example, as
              a solution is tested, and you get the results: for each example pass or fail, and for a failure the
              constraint that rejects the expected answer set, or what the rules force instead; for an error, the
              line and the fix. A draft that does better than the solution, or passes every example, becomes the
              solution.
              - Write a first version soon: running it finds mistakes faster than reasoning about it.
              - Afterwards, change it with edit: it sends only what changes.
              - The facts of the examples are given: never copy them into the draft.""",
              {"program": _string("the whole program")}, ["program"]),
        _tool("edit", """Replace a piece of the draft with new text, then run the draft on every example, as write
              does.
              - old_text must occur exactly once in the draft: include enough of the lines around it.
              - An empty new_text deletes old_text.""",
              {"old_text": _string("the exact text to replace"), "new_text": _string("the text to put instead")},
              ["old_text", "new_text"]),
        _tool("read", """The draft, with line numbers.""", {}, []),
        _tool("run", """Run the draft on one input, with rules of the moment added, and see its first answer sets:
              what a rule, a part or a template derives, instead of working it out in your head.
              - input: the name of an example (its facts are used), or a few facts of your own: a small case shows
              more than a large one.
              - show: the predicates to see (name or name/arity); without it, every atom but those of predicates
              named __x.
              - rules: added for this run only: a constraint to test an idea (`:- not reached(3).`), a template
              call to see what it does.
              - draft false: the rules alone, without the draft.""",
              {"input": _string("an example's name, or facts"),
               "show": {"type": "array", "items": {"type": "string"}, "description": "predicates to see"},
               "rules": _string("rules added for this run only"),
               "draft": {"type": "boolean", "description": "false: run the rules alone (default true)"}},
              ["input"]),
        _tool("template", """The documentation of a template: what it does, the shape of each predicate it reads and
              defines, an example call.
              - Its rules are never needed: run it (draft false, with the call and a few facts) to see what it
              does with your mapping.""",
              {"name": _string('"@dumbo/...", "lib/..." or "tiger/..."')}, ["name"]),
        _tool("find_templates", """Search the templates (dumbo-asp's, the shared library's, this tree's) with your own
              words: the best matches, with what each does.
              - One part at a time, in words of what it computes or checks: "no cycle among the chosen edges",
              "every value once per row".""",
              {"query": _string("what the part computes or checks")}, ["query"]),
        _tool("skill", """A note on ASP for a kind of problem (optimization, reachability, ...): how to write it and
              the mistakes to avoid.
              - The session prompt lists the skills; call one when the problem is of its kind, before writing that
              part.""",
              {"name": _string("a skill of the list")}, ["name"]),
        _tool("plan", f"""Before the first draft of this node: name its concerns, and decide whether to split it
              into subproblems or to write one program. Split as you would split a Python program into functions:
              by concern, not by length.
              - A concern can be stated alone and checked on small inputs of its own: a structure computed from the
              input (distances, reachable cells), a guess, the effect of an action on a state (a transition from
              step S to S+1), a check (the goal, a rule), an objective, a general problem inside this one
              (reachability, a Latin square, a path).
              - split true when there are two or more concerns, even of a few rules each: each becomes a subproblem
              (sub/NAME), solved and tested in a session of its own, easier than the whole node; this node's
              program then applies their templates (`__apply_template__("{prefix}/NAME", (P, Q), ...)`) and
              connects them.
              - split false when the node says one thing, or each concern is a template applied as it is: the parts
              become your to-do list.
              - A part that a template does exactly is no subproblem: apply the template.""",
              {"parts": {"type": "array", "items": PART, "description": "the parts, usually 2 to 4"},
               "split": {"type": "boolean", "description": "true: each part becomes a subproblem"},
               "reason": _string("why this split, or why one program")}, ["parts", "split", "reason"]),
        _tool("todo", """Your plan for this node, as a list: the requirements of the text and the steps to take, each
              pending, in_progress or done. Give the whole list each time: it replaces the last one.
              - Use it when the node has several requirements or takes several steps: write it before the first
              draft, then mark each item as you go. Not for a node a few rules solve.
              - One item in_progress at a time; mark it done as soon as it is (the examples that test it pass).
              - The list is kept with the node: a later session starts from it.""",
              {"items": {"type": "array", "items": {
                  "type": "object", "required": ["text", "status"],
                  "properties": {"text": _string("a requirement or a step, in a few words"),
                                 "status": {"type": "string", "enum": list(TODO_STATES)}}}}}, ["items"]),
        _tool("remember", """Add a note to the memory of this tree (memory.md), which every later session of every node
              reads.
              - Only what later sessions need and neither the text nor the examples say: a reading of the text that
              the examples confirm, an encoding that grounds too much here, a template that fits.
              - One sentence. Not the state of this session: the draft and the to-do list are kept already.""",
              {"note": _string("the note, one sentence")}, ["note"]),
        _tool("add_examples", """Write examples into this node.
              - Only for a requirement of the text that no example tests, or to correct an example you wrote
              (same name). More examples are not better.
              - The human's examples are never replaced.
              """ + EXPECTATIONS,
              {"examples": {"type": "array", "items": arguments.EXAMPLE},
               "reason": _string("what they test that the others do not, or why one is corrected")},
              ["examples", "reason"]),
        _tool("decompose", f"""Split this node into subproblems, each a node of its own (sub/NAME: its text and
              interface), solved in a session of its own before you go on. This node's program applies their
              templates: `__apply_template__("{prefix}/NAME", (P, Q), ...)`, P the subproblem's predicate and Q
              this node's.
              - Split by concern, as a Python program into functions, whatever the length: each part can be stated
              alone and checked on small inputs of its own (a structure computed from the input, a guess, a
              transition from step S to S+1, a check, the same logic applied twice, a general problem inside this
              one). No subproblem is almost the whole node.
              - A subproblem has its own predicates; this node's program maps them. A transition reads the state at
              S and defines the state at S+1 under another name (next); applied with (at, at), (next, at), it
              extends this node's state step by step.
              - Examples and code are optional: a subproblem without examples writes its own in its session, and
              this node's program can be written (write) once the subproblems are solved.
              - Each subproblem is written on its own: one with a mistake is reported and left out, the others are
              written.
              - Worth it also when the program keeps failing and you cannot see where: with split_program, the
              current program is split as it is (each part's "code" is its rules, "code" is this node's program
              applying them, and the split must behave as the program on the examples): the part that fails its
              own examples is the wrong one.
              - Not for a part that a template does exactly: apply the template.""",
              {"subproblems": {"type": "array", "items": SUBPROBLEM, "description": "usually 2 or 3"},
               "code": _string("optional (required with split_program): the whole program of this node, applying "
                               "the subproblems' templates and adding the rules that connect them"),
               "reason": _string("why this split"),
               "split_program": {"type": "boolean", "description": "true: the parts are the current program's "
                                 "rules, split as they are"}}, ["subproblems", "reason"]),
        _tool("ask", """Stop and ask a human, when only a human can decide. The session ends; the node waits for the
              answer.
              - For an example you believe is wrong (by the text), a text that is ambiguous, contradicts an example
              or leaves out something needed, an interface that cannot say what the text asks, or a part that keeps
              failing although text and examples look right.
              - Point at the smallest thing: one example, one sentence, one subproblem.
              - Not for what the text says: read it again first. When the draft gives what the text forbids, the
              draft is wrong, not the text.""",
              {"blocker": {"type": "string", "enum": BLOCKERS},
               "question": _string("what the human should decide or change, in one or two precise sentences"),
               "evidence": _string("what shows it, briefly")}, ["blocker", "question", "evidence"]),
        _tool("done", """End the session.
              - Only when the node's solution passes all its examples, or fails only examples you wrote and believe
              are wrong by the text, while it passes every example of the human.""",
              {"reason": _string("in a sentence")}, ["reason"]),
    ]
    if node.children:
        found.insert(-2, _tool("subproblem", """Work on a subproblem again, in a session of its own; you get its
                     outcome back.
                     - A subproblem that tiger blames for a failure here gets first the example this node needs
                     from it.""", {"name": _string("the subproblem's folder name"),
                                    "note": _string("what to look at there, if anything")}, ["name"]))
    return found


TOOL_NAMES = ("write", "edit", "read", "run", "template", "find_templates", "skill", "plan", "todo", "remember",
              "add_examples", "decompose", "subproblem", "ask", "done")


def _tool_function(name: str):
    async def call(ctx: RunContext["Workbench"], **arguments) -> str:
        return await ctx.deps.acall(name, arguments)
    call.__name__ = name
    return call


async def _prepare(ctx: RunContext["Workbench"], defs: list[ToolDefinition]) -> list[ToolDefinition]:
    """The tools offered at this request, as the workbench says now (plan until planned, subproblem once split,
    decompose when the node may be split), each with its schema."""
    return [ToolDefinition(name=d["function"]["name"], description=d["function"]["description"],
                           parameters_json_schema=d["function"]["parameters"], sequential=True)
            for d in ctx.deps.offered(ctx.deps.only) if d["function"]["name"] in TOOL_NAMES]


def toolset() -> AbstractToolset:
    """The tools, for a Pydantic AI agent whose deps is the session's Workbench: each passes its arguments to the
    workbench as given (acall), one at a time; which are offered is decided before each request."""
    tools = [Tool.from_schema(_tool_function(name), name, "", {"type": "object", "properties": {}},
                              takes_ctx=True, sequential=True) for name in TOOL_NAMES]
    return FunctionToolset(tools).prepared(_prepare)


def example_name(name) -> str:
    """A name as examples have them (lowercase letters, digits and _): "Empty-2x2" is empty_2x2."""
    return re.sub(r"_+", "_", re.sub(r"[^a-z0-9_]", "_", str(name).strip().lower())).strip("_") or str(name)


def reminder(text: str) -> str:
    """tiger's own finding, set apart from a tool's result, as Claude Code's system reminders are."""
    return f"<system-reminder>\n{text.strip()}\n</system-reminder>"


@dataclass
class Workbench:
    """The tools on one node. run_child solves a subproblem in a session of its own and says how it went (None:
    the subproblems are left for later)."""
    node: Node
    model: str = ""
    conversation: str = ""  # the file of the session, for the attempts it records
    run_child: Callable[[Node, str], Awaitable[str]] | None = None  # async: the child's session runs in the loop
    on_call: Callable[[str, dict], None] | None = None  # told of each call, and of its result (the display)
    on_result: Callable[[str, str], None] | None = None
    draft: str | None = None  # the program the model works on: the one left by a session, else the solution
    ended: str = ""  # "done" or "ask": the session is over
    ending: str = ""  # the reason given with it (done), or the question (ask)
    used: dict = field(default_factory=dict)
    tried: list = field(default_factory=list)  # the attempts recorded
    created: list = field(default_factory=list)  # the subproblems written
    skills_given: set = field(default_factory=set)  # the skills the session has had (asked or pushed): pushed once
    task: str = "solve"  # or "examples": a session that writes examples, ended by done whatever the solution does
    written: list = field(default_factory=list)  # the names of the examples written
    runs: int = 0  # run calls since the draft or the examples last changed: a loop when they pile up
    flat: int = 0  # changes of the draft in a row that ran and did no better than the best attempt
    plan_first: bool = False  # the node must be planned (plan) before its first draft
    planned: bool = False  # plan was called: one program, or a split made
    can_split: bool = True  # decompose and plan with split are offered (off: --decompose never, or too deep)
    must_split: bool = False  # plan must split (--decompose always, at the root)
    only: tuple[str, ...] | None = None  # the tools of the session, when not all (EXAMPLE_TOOLS)

    def __post_init__(self):
        if self.draft is None:
            self.draft = saved_draft(self.node).strip() and saved_draft(self.node) or self.node.solution or ""

    @property
    def unsubmitted(self) -> bool:
        """The draft is not the solution: an earlier session changed it, and it did no better."""
        return bool(self.draft.strip()) and self.draft.strip() != (self.node.solution or "").strip()

    def offered(self, only: tuple[str, ...] | None = None) -> list[dict]:
        """The tools offered now: plan while the node must be planned first."""
        return definitions(self.node, only, plan=self.plan_first and not self.planned, split=self.can_split)

    def _unplanned(self) -> str:
        if self.task == "decompose" and not self.created:
            return ("Not written: this session decomposes the node: call decompose first (the subproblems' names, "
                    "texts and interfaces). Write this node's program, applying them, once they are split.")
        if self.plan_first and not self.planned:
            return ("Not written: plan first. Call plan with the parts of this node and whether to split it into "
                    "subproblems; then write the draft.")
        return ""

    def _set_draft(self, code: str) -> None:
        self.draft = code
        scratch(self.node)
        (self.node.path / DRAFT).write_text(code)

    def call(self, name: str, arguments: dict) -> str:
        """A tool called by name, out of a session (tiger draft, tests)."""
        return asyncio.run(self.acall(name, arguments))

    async def acall(self, name: str, arguments: dict) -> str:
        """A tool called by the model: by name, its arguments as given (each tool says what is wrong with them). A
        tool that may start a session on a subproblem is a coroutine (a + its name). After done or ask, the calls
        left in the same answer are not made."""
        if self.ended:
            return f"Not done: the session ended ({self.ended}) before this call."
        self.used[name] = self.used.get(name, 0) + 1
        arguments = {k: v for k, v in (arguments or {}).items() if not k.startswith("_")}
        if self.on_call:
            self.on_call(name, arguments)
        method = getattr(self, f"a{name}", None) if name in ASYNC_TOOLS else getattr(self, name, None)
        if name.startswith("_") or name in NOT_TOOLS or not callable(method):
            text = f"There is no tool {name!r}."
        else:
            try:
                text = method(**arguments)
                if inspect.isawaitable(text):
                    text = await text
            except TypeError as e:
                text = f"{name}: {e}"
        text = text if len(text) <= TOOL_CHARS else text[:TOOL_CHARS] + "\n... (cut)"
        if self.ended:
            self.ending = str(arguments.get("reason") or arguments.get("question") or "")
        if self.on_result:
            self.on_result(name, text)
        return text

    # ------------------------------------------------------------ the draft
    def write(self, program: str = "") -> str:
        if refused := self._unplanned():
            return refused
        program = clean_code(str(program))
        if not program.strip():
            return 'No program given: put it in "program".'
        self._set_draft(program)
        self.runs = 0
        return f"The draft has {len(program.splitlines())} lines. " + self.results(record=True)

    def edit(self, old_text: str = "", new_text: str = "") -> str:
        if refused := self._unplanned():
            return refused
        old_text, new_text = str(old_text), str(new_text)
        if not old_text:
            return "old_text is empty: give the exact text to replace (write replaces the whole draft)."
        count = self.draft.count(old_text)
        if count == 0:
            return "old_text is not in the draft: read the draft and copy the text exactly, spaces included."
        if count > 1:
            return f"old_text occurs {count} times in the draft: include more of the lines around it."
        self._set_draft(self.draft.replace(old_text, new_text))
        self.runs = 0
        return "Edited. " + self.results(record=True)

    def read(self) -> str:
        if not self.draft.strip():
            return "The draft is empty."
        return "\n".join(f"{i:>4}  {line}" for i, line in enumerate(self.draft.splitlines(), 1))

    def results(self, record: bool = False) -> str:
        """The draft on every example, as a solution is tested; with record, the draft becomes an attempt (and the
        solution) when it does better than every attempt so far, or passes every example."""
        if not self.node.examples:
            return ("No examples yet: nothing tests the draft. Write examples from the text first (add_examples), "
                    "then change the draft until they pass.")
        outcomes = checks.check_all(self.node, code=self.draft)
        errors = run_errors(self.node, self.draft, outcomes)
        if errors:  # a mistake to fix, not a sign that the approach is wrong: the count of flat changes waits
            return "It does not run:\n" + "\n".join(f"- {e}" for e in errors)
        passed = sum(o.ok for o in outcomes)
        head = (f"All {passed} examples pass." if passed == len(outcomes)
                else f"{passed} of {len(outcomes)} examples pass.")
        recorded = self._record(outcomes) if record else None
        if record:
            self.flat = 0 if recorded is not None or passed == len(outcomes) else self.flat + 1
        if empty := empty_template_inputs(self.node, self.draft) + endless(self.draft):
            head += "\n" + reminder("\n".join(empty))
        if recorded is None:
            return head + "\n" + context.outcome_lines(outcomes) + self._pushed(outcomes) + self._flat(outcomes)
        head += f" Recorded as attempt {recorded.number}: the solution now."
        notes = self.notes(outcomes)
        return "\n".join([head, context.outcome_lines(outcomes)] + ([reminder("\n\n".join(notes))] if notes else []))

    def _record(self, outcomes: list[checks.Outcome], reason: str = "") -> "attempts.Attempt | None":
        """The draft as an attempt, when it is not the solution and does better than the best attempt, or passes
        every example (a draft that changes nothing the examples see is not recorded)."""
        if not self.unsubmitted:
            return None
        best = attempts.best(self.node)
        better = best is None or attempts.score_of(self.node, outcomes) > attempts.score(self.node, best)
        if not better and not (outcomes and all(o.ok for o in outcomes)):
            return None
        attempt = attempts.record(self.node, self.draft, "draft", outcomes, reason=reason, model=self.model,
                                  conversation=self.conversation)
        self.tried.append(attempt)
        now = attempts.current(self.node)
        return attempt if now is not None and now.number == attempt.number else None

    def _flat(self, outcomes: list[checks.Outcome]) -> str:
        """Every FLAT changes of the draft that ran and did no better: change the approach, not the rules
        (decompose)."""
        if not self.flat or self.flat % FLAT or self.task != "solve" or not self.can_split:
            return ""
        failing = [o.example for o in outcomes if not o.ok]
        return "\n" + reminder(
            f"{self.flat} changes of the draft in a row ran and did no better than the best attempt"
            + (f" (failing now: {', '.join(failing)})" if failing else "") + ". Another change of the same program "
            "is unlikely to find what is wrong. Decompose: split the node into parts that can each be stated and "
            "tested alone (decompose: names, texts and interfaces are enough), or, when you cannot see which rules "
            "are wrong, split the program as it is (decompose with split_program): the part that fails its own "
            "examples is the wrong one.")

    def _pushed(self, outcomes: list[checks.Outcome]) -> str:
        """The skills that the results call for (a timeout: grounding), as a reminder, once a session."""
        found = skills.pushed(skills.symptoms(self.node, outcomes), self.skills_given)
        return "\n" + reminder("\n\n".join(found)) if found else ""

    def run(self, input: str = "", show: list | str | None = None, rules: str = "", draft: bool = True) -> str:
        alone = draft is False or str(draft).lower() == "false"
        program = "\n".join(p for p in ("" if alone else self.draft, clean_code(str(rules or ""))) if p.strip())
        if not program.strip():
            return "Nothing to run: the draft is empty and no rules were given."
        if isinstance(show, str):
            show = [s for s in re.split(r"[,\s]+", show) if s]
        said = run_program(self.node, program, str(input), show or None)
        if empty := empty_template_inputs(self.node, program) + endless(program):
            said += "\n" + reminder("\n".join(empty))
        if said.startswith("No answer set"):
            said += ("\nBefore changing rules: does this input have a solution at all, by the text? (Some inputs "
                     "have none.) Try the rules on an input you know has one.")
        self.runs += 1
        if self.runs % RUNS == 0:
            said += "\n" + reminder(
                f"{self.runs} runs since the draft or the examples last changed. If they keep telling you the same "
                f"thing, change course: edit the draft with what you learned, write the rules yourself instead of "
                f"fitting a template, try an input that surely has a solution, or `ask`.")
        return said

    def template(self, name: str = "") -> str:
        return context.template_doc(self.node, str(name).strip().strip('"'))

    def todo(self, items: list | None = None) -> str:
        items = [{"text": " ".join(str(i.get("text", "")).split()), "status": str(i.get("status", "pending"))}
                 for i in items or [] if isinstance(i, dict) and str(i.get("text", "")).strip()]
        wrong = sorted({i["status"] for i in items} - set(TODO_STATES))
        if wrong:
            return f"Not saved: a status is one of {', '.join(TODO_STATES)} (not {', '.join(wrong)})."
        scratch(self.node)
        (self.node.path / TODO).write_text(yaml.safe_dump(items, sort_keys=False, allow_unicode=True))
        if not items:
            return "The to-do list is empty."
        doing = sum(i["status"] == "in_progress" for i in items)
        return ("The to-do list:\n" + todo_text(items)
                + ("\n" + reminder("More than one item is in progress: finish one first.") if doing > 1 else ""))

    def remember(self, note: str = "") -> str:
        try:
            line = memory.add(self.node, note, f"session on {self.node.template_name}")
        except ValueError:
            return 'No note given: put it in "note".'
        return f"Written to {memory.FILE}: {line}"

    def find_templates(self, query: str = "") -> str:
        return context.find_templates(self.node, str(query))

    def skill(self, name: str = "") -> str:
        self.skills_given.add(str(name).strip())
        return skills.text(name)

    # ------------------------------------------------------------ the node's folder
    def submit(self, reason: str = "") -> str:
        """The draft as an attempt, whatever it does (tiger draft --submit; the model's drafts are recorded by
        _record)."""
        code = self.draft
        if not code.strip():
            return "The draft is empty: write it first."
        outcomes = checks.check_all(self.node, code=code)
        if errors := run_errors(self.node, code, outcomes):
            return "Not recorded: the draft does not run.\n" + "\n".join(f"- {e}" for e in errors)
        attempt = attempts.record(self.node, code, "submit", outcomes, reason=str(reason).strip(), model=self.model,
                                  conversation=self.conversation)
        self.tried.append(attempt)
        now = attempts.current(self.node)
        head = (f"Recorded as attempt {attempt.number}: {attempt.passed} of {attempt.total} examples pass. "
                + ("It is the solution now." if now and now.number == attempt.number
                   else f"The solution stays attempt {now.number}, which does better." if now else ""))
        notes = self.notes(outcomes)
        return "\n".join([head, context.outcome_lines(outcomes)] + ([reminder("\n\n".join(notes))] if notes else []))

    def notes(self, outcomes: list[checks.Outcome] = ()) -> list[str]:
        """What tiger finds about the node now, said when a draft is recorded, as Claude Code's reminders are; with the skills
        that it calls for, not given yet."""
        found, seen = [], skills.symptoms(self.node, list(outcomes))
        if tree.solved(self.node):
            if untested := mutants.untested_cached(self.node):
                seen.add(skills.UNTESTED)
                found.append("The solution passes all the examples also without any one of these constraints: "
                             "either it is not needed, or no example tests it (one that only it rejects would). Add "
                             "such an example only if the text requires the constraint:\n"
                             + "\n".join(f"- `{c}`" for c in untested))
            found.append("The node passes all its examples: call done, unless something above needs an example.")
            return found + skills.pushed(seen, self.skills_given)
        if text := context.blame_text(self.node):
            found.append(text)
        if text := context.stuck_text(self.node):
            seen.add(skills.STUCK)
            found.append(text)
        if context.only_disputed_fail(self.node):
            found.append("It fails only examples you wrote, and passes every example of the human: if those "
                         "examples are wrong by the text, correct them (add_examples, same names), or call done to "
                         "keep them as disputed.")
        return found + skills.pushed(seen, self.skills_given)

    def add_examples(self, examples: list | None = None, reason: str = "") -> str:
        given = [dict(e, name=example_name(e.get("name", ""))) for e in examples or [] if isinstance(e, dict)]
        if not given:
            return "No examples given."
        self.runs = 0
        solved_before = checks.status(self.node) == "solved"
        lines = [f"- {p}" for p in ex.problems(given)]
        written = ex.write(self.node, given)
        names = [str(e.get("name", "")) for e in given]
        self.written += [n for n in names if n not in self.written
                         and (self.node.path / EXAMPLES / f"{n}.in.lp").exists() and not ex.problems(
                             [e for e in given if str(e.get("name", "")) == n])]
        if written:
            self.node.log(f"## New examples ({written})\n{str(reason).strip()}")
        lines.insert(0, f"{written} of {len(given)} written." + ("" if written == len(given) else
                     " (A name of the human's examples, or of one that passes, cannot be written again.)"))
        if solved_before and written:
            for o, outputs in ex.disputed(self.node, names):
                answers = "\n".join(f"  - {checks.facts_text(out) or '(empty)'}" for out in outputs) or "  (none)"
                lines.append(f"The solution, which passed all the others, fails {o.text()}\n  Its answer sets on it "
                             f"(up to 5):\n{answers}\nDecide by the text: correct the example (add it again, same "
                             f"name), or fix the solution.")
        elif self.task == "solve" and self.unsubmitted:
            lines.append("The draft on the examples now: " + self.results(record=True))
        elif self.node.solution is not None:
            outcomes = checks.check_all(self.node)
            lines.append(f"The solution passes {sum(o.ok for o in outcomes)} of {len(outcomes)} examples now.")
        return "\n".join(lines)

    def plan(self, parts: list | None = None, split: bool = False, reason: str = "") -> str:
        return asyncio.run(self.aplan(parts, split, reason))

    async def aplan(self, parts: list | None = None, split: bool = False, reason: str = "") -> str:
        split = split is True or str(split).lower() == "true"
        given, wrong = arguments.validate(arguments.Part, parts or [], "part")
        if wrong:
            return "Not planned: fix these, and call plan again.\n" + "\n".join(f"- {p}" for p in wrong)
        if not given:
            return "Not planned: name the parts of this node (parts)."
        if split and not self.can_split:
            return "Not planned: this node cannot be split (too deep, or decomposition is off): plan with split false."
        if not split and self.must_split:
            return ("Not planned: this run decomposes the problem (--decompose always): plan with split true, in 2 or "
                    "more parts.")
        if split:
            if len(given) < 2:
                return "Not planned: a split has at least 2 parts; with one, plan with split false."
            return await self.adecompose(given, "", reason)
        self.planned = True
        if len(given) > 1:
            self.todo([{"text": f"{p['name']}: {' '.join(p['description'].split())}", "status": "pending"}
                       for p in given])
        self.node.log(f"## Plan: one program ({', '.join(p['name'] for p in given)})\n{str(reason).strip()}")
        return ("Planned: one program for this node" + (", its parts in the to-do list" if len(given) > 1 else "")
                + ". Write the draft now.")

    def decompose(self, subproblems: list | None = None, code: str = "", reason: str = "",
                  split_program: bool = False) -> str:
        return asyncio.run(self.adecompose(subproblems, code, reason, split_program))

    async def adecompose(self, subproblems: list | None = None, code: str = "", reason: str = "",
                         split_program: bool = False) -> str:
        node = self.node
        if not self.can_split:
            return "This node cannot be split (too deep, or decomposition is off): write its program."
        extract = split_program is True or str(split_program).lower() == "true"
        if extract and node.solution is None:
            return "There is no program to split (split_program): write a draft first, or leave it out."
        given, wrong = arguments.validate(arguments.Subproblem, subproblems or [], "subproblem")
        for sub in given:  # names as examples have them: "two-cycle" is two_cycle
            sub["examples"] = [dict(e, name=example_name(e.get("name", ""))) if isinstance(e, dict) else e
                               for e in sub["examples"]]
        if not given and not wrong:
            return "No subproblems given."
        answer = {"subproblems": given, "code": clean_code(str(code)), "reason": str(reason)}
        problems = splits.problems(node, answer, extract) if given else []
        existing = {c.path.name for c in node.children}

        def own(name: str) -> list[str]:  # the problems of a subproblem itself, not of one of its examples
            return [p for p in problems if p.startswith(f"{name}:") and not p.startswith(f"{name}: example ")]

        code_wrong = [p for p in problems if p.startswith("code:")]
        rejected = wrong + [p for sub in given if sub["name"] not in existing for p in own(sub["name"])]
        writable = [sub for sub in given if sub["name"] not in existing and not own(sub["name"])]
        if extract and (rejected or code_wrong):  # the parts stand in for the program only together
            return "Nothing written: fix these, and call decompose again with all of it.\n" + "\n".join(
                f"- {p}" for p in rejected + code_wrong)
        if not writable and not any(sub["name"] in existing for sub in given):
            return "Nothing written: fix these, and call decompose again.\n" + "\n".join(
                f"- {p}" for p in rejected + code_wrong)
        lines = [f"Not written: {p}" for p in rejected] + [f"Left out: {p}" for p in problems if ": example " in p]
        shared = splits.from_parent(node, answer)
        children = []
        for sub in given:
            if sub["name"] in existing:
                lines.append(f"{sub['name']}: exists already, kept as it is")
                continue
            if sub not in writable:
                continue
            text = sub["description"].strip() + splits.parent_format(node, shared.get(sub["name"], {}))
            child = init(node.path / SUB / sub["name"], sub["title"].strip() or sub["name"], sub["input"],
                         sub["output"], text)
            written = ex.write(child, [e for e in sub["examples"] if isinstance(e, dict)
                                       and not splits.bad_example(sub["name"], e, problems)])
            children.append(child)
            line = f"{child.template_name}: written, with {written} examples" + (
                "" if written else " (its session writes them first)")
            if sub["code"].strip():  # its first attempt, tested on its examples: the rules taken from the program
                # (split_program), or a program proposed with it
                part = attempts.record(child, clean_code(sub["code"]), "extract" if extract else "submit",
                                       reason=f"rules taken from the solution of {node.template_name}" if extract
                                       else "proposed with the decomposition",
                                       model=self.model, conversation=f"../../{self.conversation}")
                line += (f"; its code passes {part.passed} of {part.total} of them" +
                         ("" if part.passed == part.total else
                          ": this part (or one of its examples) is wrong" if extract else ""))
            lines.append(line)
        self.created += children
        self.planned = self.planned or bool(children)  # a split made is the node's plan
        if children:
            node.log(f"## {'Split' if extract else 'Decomposition'} into {', '.join(c.path.name for c in children)}\n"
                     f"{answer['reason'].strip()}")
        if answer["code"].strip() and not code_wrong and not rejected:
            keep = tree.passes_human(node)  # a solution right on the human's examples stays until the split does
            attempt = attempts.record(node, answer["code"], "extract" if extract else "decompose",
                                      reason=answer["reason"].strip(), replace=not keep, model=self.model,
                                      conversation=self.conversation)
            self.tried.append(attempt)
            self._set_draft(attempt.code)
            if keep:
                lines.append("The current solution passes every example of the human: it stays until the split, "
                             "once its subproblems are solved, does as well.")
        elif answer["code"].strip():
            lines.append("This node's code was not recorded" + (": a subproblem it may apply was not written" if
                         rejected else "") + ":\n" + "\n".join(f"- {p}" for p in code_wrong)
                         + "\nWrite it (write) once the subproblems are solved.")
        return "\n".join(lines + [await self._solve(child, "") for child in children] + [self._standing()])

    def subproblem(self, name: str = "", note: str = "") -> str:
        return asyncio.run(self.asubproblem(name, note))

    async def asubproblem(self, name: str = "", note: str = "") -> str:
        child = next((c for c in self.node.children if c.path.name == str(name).strip()), None)
        if child is None:
            return (f"There is no subproblem {name!r}: they are "
                    f"{', '.join(c.path.name for c in self.node.children) or '(none)'}.")
        written = [line for line in ex.write_counterexamples(self.node) if line.startswith(child.template_name)]
        head = "".join(f"Written into it: {line}\n" for line in written)
        return head + await self._solve(child, str(note)) + "\n" + self._standing()

    async def _solve(self, child: Node, note: str) -> str:
        if self.run_child is None:
            return f"{child.template_name}: to be solved in a session of its own."
        said = self.run_child(child, note)
        return await said if inspect.isawaitable(said) else said

    def _standing(self) -> str:
        node = self.node
        if node.solution is None and not self.unsubmitted:
            if not node.children:
                return "This node has no program yet."
            calls = ", ".join(f'__apply_template__("{c.template_name}", ...)' for c in node.children)
            return (f"This node has no program yet: write it (write), applying its subproblems ({calls}, each "
                    f"predicate mapped as (theirs, this node's)), with the rules that connect them.")
        if node.solution is None:
            return "This node's program is the draft: its results come with each change (write, edit)."
        if checks.status(node) == "decomposed":
            return "This node's program waits for subproblems that are not solved."
        outcomes = checks.check_all(node)
        return (f"This node's program now passes {sum(o.ok for o in outcomes)} of {len(outcomes)} examples:\n"
                + context.outcome_lines(outcomes))

    # ------------------------------------------------------------ ending
    def ask(self, blocker: str = "other", question: str = "", evidence: str = "") -> str:
        question = " ".join(str(question).split())
        if not question:
            return "Say the question."
        node = self.node
        (node.path / tree.QUESTION).write_text(
            f"# A question on {node.template_name}\n\nWhat blocks it: {blocker}\n\n{question}\n\n## Evidence\n\n"
            f"{str(evidence).strip()}\n\n## To answer\n\nChange the text (problem.md) or the examples, or run `tiger "
            f"solve --hint \"...\"` with the answer, or delete this file.\n")
        node.log(f"## Question for a human ({blocker})\n{question}")
        self.ended = "ask"
        return "Asked: the node waits for a human."

    def done(self, reason: str = "") -> str:
        node = self.node
        if self.task == "examples":
            self.ended = "done"
            return "Done."
        if self.task == "decompose" and not self.created:  # the split asked for, not one made before
            return "Not done: this session decomposes the node: call decompose first."
        if self.unsubmitted and node.examples:
            self._record(checks.check_all(node, code=self.draft), reason=str(reason).strip())
        now = attempts.sync(node)
        if tree.solved(node):
            if now is not None and mutants.untested_cached(node):  # its untested constraints were seen: reviewed
                state.update(node, lambda s: setattr(s, "reviewed", sorted(set(s.reviewed) | {now.number})))
            self.ended = "done"
            return "Done."
        if now is not None and context.only_disputed_fail(node):
            failing = {o.example for o in checks.check_all(node) if not o.ok}
            state.update(node, lambda s: (setattr(s, "disputed", sorted(set(s.disputed) | failing)),
                                          setattr(s, "accepted", now.number)))
            node.log(f"## Accepted attempt {now.number}, against the examples the model kept "
                     f"({', '.join(sorted(failing))})\n{str(reason).strip()}")
            self.ended = "done"
            return f"Done: attempt {now.number} is accepted; {', '.join(sorted(failing))} stay disputed."
        status = checks.status(node)
        why = {"open": "it has no solution", "decomposed": "its program waits for subproblems not solved"}.get(
            status, "its solution fails examples of the human" if node.solution is not None else status)
        return f"Not done: {why}. Fix the draft, or ask a human."


# -------------------------------------------------------------------- the tools' work, usable alone (tiger run, ...)
def template_roles(node: Node, name: str) -> dict[str, tuple[str, int]]:
    """The predicates of a template, by name: ("input" or "output", arity); {} when unknown (a template of the
    shared library)."""
    if name.startswith("@dumbo/"):
        try:
            from dumbo_asp.primitives.templates import Template
            return {i.name: (i.role, i.arity) for i in Template.core_template(name).metadata.interface}
        except Exception:
            return {}
    sub = next((d for d in node.root.descendants() if d.template_name == name), None)
    if sub is None:
        return {}
    def split(s: str) -> tuple[str, int]:
        n, _, a = s.partition("/")
        return n, int(a or 0)
    return ({split(s)[0]: ("input", split(s)[1]) for s in sub.inputs}
            | {split(s)[0]: ("output", split(s)[1]) for s in sub.outputs})


def endless(program: str) -> list[str]:
    """Recursive rules whose numbers grow without bound: grounding never ends, so every example times out."""
    found = lint.unbounded_recursion(program)
    if not found:
        return []
    return ["Grounding never ends (every example would time out): " + "; ".join(found) + ". Bound the number in "
            "the rule (`L <= D`, with D given), or derive it from a finite domain (`step(N)`); for a shortest "
            "distance, compute it with a bound, or reach the targets with a recursion that carries no number."]


def empty_template_inputs(node: Node, program: str) -> list[str]:
    """Template calls that map a predicate the template reads to one that nothing defines with that arity (not the
    program, not the node's input, not another call): the template then reads nothing there. Two common mistakes:
    a mapping (A, B) read backwards, and a tuple written with one pair of parentheses too many (p(((R,C),V)) is
    p/1, not p/2)."""
    try:
        found = templates.calls(program)
        heads = lint.defined_and_used(program)[0]
    except Exception:
        return []
    given = {(n, int(a)) for n, _, a in (s.partition("/") for s in node.inputs) if a.isdigit()}
    roles = [(name, pairs, template_roles(node, name or "")) for name, pairs in found]
    made = {(b, role[a][1]) for _, pairs, role in roles for a, b in pairs if a and b and a in role
            and role[a][0] == "output"}
    defined = set(heads) | given | made
    said = []
    for name, pairs, role in roles:
        for a, b in pairs:
            if not (a and b and a in role and role[a][0] == "input"):
                continue
            arity = role[a][1]
            if (b, arity) in defined:
                continue
            other = sorted(n for p, n in defined if p == b)
            if other:
                said.append(f"`{name}` reads its {a}/{arity} from {b}/{arity}, but the program defines {b} with arity "
                            f"{', '.join(map(str, other))}: the template gets no {a}. A tuple is one argument: "
                            f"p((R,C),V) is p/2, p(((R,C),V)) is p/1.")
            else:
                said.append(f"`{name}` reads its {a} from {b}, which nothing defines: the template gets no {a}. In a "
                            f"mapping (A, B), A is the template's predicate and B the program's that gives it"
                            + (f"; the program defines {a} itself: map ({a}, {a}), or leave {a} out of the call"
                               if any(p == a for p, _ in heads) else "") + ".")
    return said


def run_errors(node: Node, code: str, outcomes: list[checks.Outcome]) -> list[str]:
    """What keeps code from running: clingo's errors (once each), template errors, lint errors of a solution, with
    the lines they point at and advice for a known mistake."""
    found = []
    for o in outcomes:
        if o.status == checks.ERROR:
            text = "\n".join([o.reason, *o.details])
            if text not in found:
                found.append(text)
    found += [i.text for i in lint.solution_errors(node, code)]
    if found:
        messages = "\n".join(found)
        try:
            expanded = templates.expand(node, code)
        except Exception:
            expanded = None
        lines = checks.quoted(messages, code, expanded)
        found += lines + checks.hints(messages, lines, code)
    return found


def is_shown(atom: str, show: list[str] | None) -> bool:
    """Whether run shows atom: one of the predicates asked for (name or name/arity), else any not named __x."""
    if not show:
        return not atom.startswith("__")
    name, _, rest = atom.partition("(")
    arity = _arity(atom) if rest else 0
    return any(s == name or s == f"{name}/{arity}" for s in (str(x).strip() for x in show))


def _arity(atom: str) -> int:
    """The number of arguments of a ground atom as clingo prints it."""
    depth, count = 0, 1
    for ch in atom[atom.index("(") + 1:-1]:
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        elif ch == "," and depth == 0:
            count += 1
    return count


def run_program(node: Node, program: str, given: str, show: list[str] | None = None) -> str:
    """The first answer sets of program on an example of node or on facts (the predicates asked for, or all but
    those named __x), or the error, with the lines it points at."""
    example = next((e for e in node.examples if e.name == given.strip()), None)
    if example is None and re.fullmatch(r"[A-Za-z_][\w-]*", given.strip()) and given.strip() not in node.inputs:
        return (f"There is no example {given.strip()!r}: the examples are "
                f"{', '.join(e.name for e in node.examples) or '(none)'}; or give facts.")
    facts = example.input.read_text() if example else given
    note = ""
    try:
        pasted = {f"{n}/{a}" for n, a in lint.defined_and_used(program)[0]} & set(node.inputs)
    except Exception:
        pasted = set()
    if pasted:
        note = (f"\n(The program defines {', '.join(sorted(pasted))}, input of this node: give an example's name as "
                f"input instead of copying its facts, and keep them out of the program you check.)")
    try:
        expanded = templates.expand(node, program)
    except ValueError as e:
        return f"It does not expand: {e}"
    result = asp.solve(expanded + "\n" + facts + "\n", RUN_MODELS, RUN_TIMEOUT)
    if result.status in ("ERROR", "TIMEOUT"):
        error = f"{result.status.lower()}: {result.error}"
        if result.status == "ERROR":
            lines = checks.quoted(result.error, program, expanded)
            error = "\n".join([error, *lines, *checks.hints(result.error, lines, program)])
        return error + note
    if result.status == "UNSAT":
        return f"No answer set (on {'example ' + example.name if example else 'the facts given'})." + note
    shown = []
    for i, m in enumerate(result.models, 1):
        text = checks.facts_text([a for a in m.atoms if is_shown(a, show)])
        shown.append(f"answer set {i}" + (f" (cost {m.cost})" if m.cost else "") + ": "
                     + (text if len(text) <= RUN_CHARS else text[:RUN_CHARS] + " ..."))
    more = " (the first ones)" if len(result.models) == RUN_MODELS else ""
    return (f"{len(result.models)} answer set{'s' if len(result.models) != 1 else ''}{more}:\n" + "\n".join(shown)
            + note)
