"""The tools of a session on one node: what the agent can do, as Claude Code does with its own tools. Each tool is a
method of Workbench that does the work (in the node's folder, through tiger's modules) and returns what the model
is told; `definitions` gives their schemas, for the model.

The model works on a draft, as Claude Code works on a file: it writes it once, then edits it, and every change comes
back with the draft's results on the examples. A draft that does better than every attempt so far, or passes every
example, is recorded as an attempt by tiger, and becomes the solution: the model never records it itself.

    write      the whole draft; its results on the examples come back
    edit       replace a piece of the draft (exact text); its results come back
    read       the draft, with line numbers
    check      the draft on every example again, as `tiger check` does (after add_examples, or to see the results)
    run        the draft (or some rules alone), plus rules of the moment, on one input: its answer sets
    template   the documentation of a template (never its rules)
    find_templates   the templates that best match the model's words (dumbo-asp's, the shared library's, the tree's)
    specify    at the root, optional: the problem said again, cleaned up (spec.md: vocabulary, requirements R1,
               R2, ... each quoting the text, objective, readings chosen)
    skill      a note on ASP for a kind of problem (tiger/skills.py); tiger also gives one when a result shows its issue
    todo       the model's plan for the node, as Claude Code's TodoWrite: the whole list each time, kept with the node
    remember   a note in the memory of the tree (memory.md), read by every later session
    add_examples   write examples (the human's are never replaced)
    decompose  write subproblems (or split the program into its parts), then solve each in a session of its own;
               examples and this node's program are optional (each subproblem written on its own)
    subproblem work on a subproblem again, in a session of its own (a blamed one gets its counterexample first)
    ask        a question for a human: the session ends, and the node waits for the answer
    done       end the session: refused unless the node passes its examples (or fails only those it disputes)

The model decides how to work; tiger checks what can be checked (clingo on the examples, an independent encoding
on generated inputs, constraints no example tests, which subproblem a failure comes from) and says it with the
results. Decomposition is a tool, not a procedure: decompose splits a node into subproblems, each solved in a session
of its own and then applied as a template. It is offered at the root, and in a subproblem once changes of it keep
failing (FLAT); nodes below SPLIT_LEVELS are not split. A split is refused when two of its subproblems have the
same interface (one subproblem, applied twice, says it), or one has the interface of a node of the tree.

tiger's findings come with the results, as reminders: constraints no example tests, a node stuck on the same
failures, a subproblem that cannot give what the node needs (blame).
"""

import asyncio
import functools
import inspect
import json
import os
import re
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Awaitable, Callable

import yaml
from pydantic_ai import RunContext, Tool
from pydantic_core import SchemaValidator, core_schema
from pydantic_ai.tools import ToolDefinition
from pydantic_ai.toolsets import AbstractToolset, FunctionToolset

from tiger import (arguments, asp, attempts, checks, context, lint, memory, mutants, skills, spec, splits, state,
                   templates, tree)
from tiger import compare as comparing  # "compare" is a tool
from tiger import debug as debugging
from tiger import delegate as delegating  # "delegate" is a tool
from tiger import review
from tiger import examples as ex  # "examples" is the argument of add_examples
from tiger.checks import clean_code
from tiger.node import BRIEF, CONVERSATIONS, EXAMPLES, QUESTION, REPORT, SUB, Node, init, set_interface

RUN_MODELS = 3  # answer sets shown by run
RUN_CHARS = 1500  # of each one
RUN_TIMEOUT = 10.0
REJECTING_SECONDS = 30.0  # the search for the constraints that reject every answer, at most
TOOL_CHARS = 6000  # a tool's answer, at most
SCRATCH = CONVERSATIONS  # in a node's folder, out of git: the conversations and the draft
DRAFT = f"{SCRATCH}/draft.lp"  # the draft, saved at each change: a session stopped loses nothing
TODO = f"{SCRATCH}/todo.yaml"  # the to-do list, kept as the draft is (a later session sees it)
TODO_STATES = ("pending", "in_progress", "done")
BLOCKERS = ["example", "text", "interface", "part", "other"]  # what an ask is about
RUNS = 6  # run calls in a row (no change to the draft or the examples) after which tiger says so, again every RUNS
SPLIT_LEVELS = 2  # the root and its subproblems may be split; a subproblem of a subproblem never is (TIGER_SPLIT_LEVELS)
HAS_ANSWER = re.compile(r"\d+\+? answer sets?\b")  # what run_program says when there is one
RAN_KEPT = 8  # the inputs of run kept, to find one that tells an untested constraint apart
TESTS_A_CONSTRAINT = (
    "an example tests a constraint when the solution without it fails the example: usually sat false (the input "
    "breaks only this rule of the text), or all / models (without it, the solution gives answer sets more). A "
    "rejects of an output that other rules reject too tests nothing. When no input of the text tells them apart, "
    "the other rules imply the constraint: leave it, no example is needed.")
FLAT = 5  # changes of the draft in a row with no improvement, before decompose is suggested
STUCK = 10  # changes in a row with no improvement, those that do not run included (in nono, 30 writes, most with
# errors, and FLAT never came)
ASYNC_TOOLS = ("decompose", "subproblem", "delegate")  # they may run a session on a subproblem
ROUND = 8  # changes of the draft in a row with no improvement, before the session (a round) ends: the next one
# starts from the best attempt, with a fresh context (TIGER_ROUND)
SAME_ERRORS = 3  # changes in a row that come back with the same errors, before a reminder (twice: the round ends)
LOOP = 3  # a call made again at once this many times in a row ends the session
READING = ("run", "check", "read", "template", "find_templates", "skill")  # tools that change nothing: the same call
# with nothing changed in between gives the same answer (in latin_diagonal, one run made 12 times in a row)
NOT_TOOLS = ("call", "acall", "notes", "results", "offered", "toolset")
EXAMPLE_TOOLS = ("run", "skill", "todo", "add_examples", "ask", "done")  # a session that writes examples (tiger examples)


SUBAGENTS = 3  # sessions on sibling subproblems at once, at most (TIGER_SUBAGENTS; 1: one after the other)


def subagents_from_env() -> int:
    value = os.environ.get("TIGER_SUBAGENTS", "").strip()
    return max(int(value), 1) if value.isdigit() else SUBAGENTS


def round_from_env() -> int:
    """Changes of the draft in a row that did no better, before a round ends: TIGER_ROUND (0: never), else ROUND."""
    value = os.environ.get("TIGER_ROUND", "").strip()
    return int(value) if value.isdigit() else ROUND


def split_levels_from_env() -> int:
    """The levels of the tree whose nodes may be split: TIGER_SPLIT_LEVELS, else SPLIT_LEVELS."""
    value = os.environ.get("TIGER_SPLIT_LEVELS", "").strip()
    return int(value) if value.isdigit() else SPLIT_LEVELS


STEP_HORIZON = 2  # the steps an incremental draft is solved at while it has no goal yet (what its step rules derive)
STEPWISE = 3  # parts of a plan (one program) from which they are written one step at a time (TIGER_STEPWISE)
STEP_ATOMS = 12  # atoms of each predicate a step defines, shown on the smallest example


def stepwise_from_env() -> int:
    """The parts a plan needs to be written step by step: TIGER_STEPWISE (0: never), else STEPWISE."""
    value = os.environ.get("TIGER_STEPWISE", "").strip()
    return int(value) if value.isdigit() else STEPWISE


def plan_from_env() -> bool:
    """A node with no program is planned (plan) before its first draft: TIGER_PLAN (0, false, no, off: not)."""
    return os.environ.get("TIGER_PLAN", "").strip().lower() not in ("0", "false", "no", "off")


def review_from_env() -> bool:
    """done at the root asks a reviewer who sees the whole tree (tiger/review.py): TIGER_REVIEW (0, false, no, off:
    not)."""
    return os.environ.get("TIGER_REVIEW", "").strip().lower() not in ("0", "false", "no", "off")


def compare_from_env() -> bool:
    """done asks for a comparison with an independent encoding (tiger/compare.py): TIGER_COMPARE (0, false, no, off:
    not)."""
    return os.environ.get("TIGER_COMPARE", "").strip().lower() not in ("0", "false", "no", "off")


def own_rules(code: str) -> int | None:
    """The rules of code, template calls not counted (lint.size); None when it does not parse."""
    try:
        return lint.size(code)[0]
    except ValueError:
        return None


def scratch(node: Node):
    """The node's folder for what is not to keep in git (made, with its .gitignore, when missing)."""
    folder = node.path / SCRATCH
    folder.mkdir(parents=True, exist_ok=True)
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
PLAN_PART = {"type": "object", "required": ["name", "does", "defines", "template"],
             "properties": {"name": _string("a few words"), "does": _string("what it computes or checks"),
                            "defines": {"type": "array", "items": {"type": "string"}, "description": (
                                "the predicates its rules define (name/arity); none for a check that only rejects")},
                            "template": _string("the template that does its step (\"@dumbo/...\", from the list of "
                                                "templates or from find_templates), or \"none: why no template does it\": rules of your own")}}
TERM = arguments.schema(arguments.Term)
REQUIREMENT = arguments.schema(arguments.Requirement)
EXPECTATIONS = """- The expectation comes from the text: never from what the draft gives, never from atoms worked out in your
head. Compute it with a scratch encoding (the text said as directly as you can, brute force is fine), run alone
(run with draft false) on the input, and check its answer sets against the text. Say what you are sure of: "sat",
"contains" or "rejects" a whole output, "cautious" / "never" an atom the text forces or forbids; "models" or
"all" for an input small enough that the scratch run lists every answer set.
- "expect": "sat" (false: no answer set), "models" (how many, on the output predicates), "contains" /
"rejects" (outputs that must / must not be answer sets), "all" (exactly these outputs), "optimum" (the optimal cost
per level), "cautious" / "brave" / "never" (atoms true in every / some / no answer set). An output is all the
output atoms of one answer set, in one string: "a(1). b(2)." ("" for an empty one); a list of outputs is a list of
answer sets (["a(1). b(2)."] is one, ["a(1).", "b(2)."] two). Atoms alone: cautious, brave or never.
- Include one that a program accepting too much would fail (sat false, rejects, models, all or never)."""


def definitions(node: Node, only: tuple[str, ...] | None = None, split: bool = True,
                delegate: bool = True, plan: bool = False, steps: bool = False) -> list[dict]:
    """The tools offered on node (subproblem only when it has some; specify at the root); no decompose without
    split (decomposition off, or too deep), no delegate without delegate, plan only with plan (a node with no
    program, before its first draft), next_step only with steps (a plan written step by step, a step open); with
    only, just those."""
    found = [d for d in _definitions(node) if (split or d["function"]["name"] != "decompose")
             and (plan or d["function"]["name"] != "plan")
             and (steps or d["function"]["name"] != "next_step")
             and (delegate or d["function"]["name"] != "delegate")
             and (node.parent is None or d["function"]["name"] != "specify")]
    return [d for d in found if d["function"]["name"] in only] if only else found


# decompose's code: required with TIGER_DECOMPOSE_CODE=1 (each subproblem's text shows how it is applied)
TIED = """- code is this node's program, applying every subproblem with the mapping it will use, and the rules
              that connect them (what each reads, made from this node's input; what each writes, used): each
              subproblem's session reads it, and examples are taken from this node's through it. It may be
              changed later. Examples are optional: a subproblem without examples writes its own in its session."""
UNTIED = """- Examples and code are optional: a subproblem without examples writes its own in its session, and
              this node's program can be written (write) once the subproblems are solved."""


def _definitions(node: Node) -> list[dict]:
    prefix = node.template_name
    found = [
        _tool("plan", f"""Before the first draft of this node: name its parts, the logic it needs more than once,
              and whether to split it into subproblems. write and edit are refused until it is planned.
              - A part is a piece that can be stated alone: a structure computed from the input, a guess, a check,
              an objective, a general problem inside this one (reachability, a matching, a path).
              - twice: each piece of logic the node needs more than once (the same check on rows and on columns,
              the same rules for every day), and how it is written once: one subproblem applied twice when it is
              hard to get right (a transition, a path, a recursive count: then split true), a
              template of the program (`__template__("NAME"). ... __end__.`, applied once per use) when it is a few
              easy rules (all different, at most K). Empty when there is none. Never a block, then a copy of it
              with other names.
              - split true when a part is hard to get right and can be stated and tested alone (the logic needed
              twice above, a general problem inside the node, a transition): then call decompose, each such part a
              subproblem whose template this node applies (`__apply_template__("{prefix}/NAME", (P, Q), ...)`);
              the easy parts stay rules of this node.
              - split false when one program says it all: the parts become your to-do list.
              - A part that a template does exactly is no subproblem: apply the template.""",
              {"parts": {"type": "array", "items": PLAN_PART, "description": "the parts, usually 2 to 4"},
               "twice": {"type": "array", "items": {"type": "string"}, "description": (
                   "the logic needed more than once, each with its uses and how it is written once (\"the same "
                   "limits on every day: a template of the program, applied per day\"); empty when none")},
               "split": {"type": "boolean", "description": "true: the parts become subproblems (decompose next)"},
               "reason": _string("why this split, or why one program")}, ["parts", "twice", "split", "reason"]),
        _tool("next_step", """Close the step of the plan that is open and open the next one, when the step's rules
              are in the draft and do what the step says. tiger checks the step first: the draft runs, each predicate
              the step defines has atoms on some example, the template the step planned is applied, no assertion
              fires; it refuses once for each, and a second call goes on (say why in reason).
              - After the last step, the draft answers to every example.""",
              {"reason": _string("what the step's rules do now, in a few words")}, ["reason"]),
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
        _tool("read", """The draft, with line numbers.
              - expanded true: the program as clingo gets it, each template call's rules under the call they come
              from: to see what a template does with your arguments, when its rules ground too much or reject an
              answer set. Read it, never copy it into the draft: change the call's arguments, or your own rules.""",
              {"expanded": {"type": "boolean", "description": "true: the template calls expanded (default false)"}},
              []),
        _tool("check", """Run the draft on every example, as `tiger check` does, and get the results: pass or fail
              for each, and for a failure what is wrong. write and edit do it after each change: call check after
              add_examples, or to see the results again.
              - This is how you know what the program does: never work it out by hand.""", {}, []),
        _tool("compare", """Compare the draft with an independent encoding of the text, on many small inputs
              that a generator makes: how to find the inputs no example has, where the draft is wrong.
              - encoding: the text said as directly as you can, written apart from the draft (not a copy of it):
              brute force is fine, the inputs are small. Same inputs and outputs as this node.
              - generator: a program whose answer sets are inputs of this node: choice rules over the input
              predicates within small bounds (the smallest sizes the text allows, and one or two more), constraints
              that keep only inputs the text allows. The smallest come first: an input predicate with no facts, a
              single fact. Where the draft works differently by size or value (one method for small inputs, another
              for larger ones), let it make inputs on both sides of where it switches.
              - Both are kept (oracle/): call it again with only the one you change.
              - Each input where they differ: decide it by the text. The draft wrong: fix it, and add the input as
              an example. The encoding wrong: fix the encoding.""",
              {"encoding": _string("the independent encoding (ASP); omit to keep the saved one"),
               "generator": _string("the program that makes the inputs (ASP); omit to keep the saved one")}, []),
        _tool("run", """Run the draft on one input, with rules of the moment added, and see its first answer sets:
              what a rule, a part or a template derives, instead of working it out in your head.
              - input: the name of an example (its facts are used), or a few facts of your own: a small case shows
              more than a large one.
              - show: the predicates to see (name or name/arity); without it, every atom but those of predicates
              named __x.
              - rules: added for this run only: a constraint to test an idea (`:- not reached(3).`), a template
              call to see what it does.
              - draft false: the rules alone, without the draft: a scratch encoding, to compute what an output should
              be (what an example expects) instead of working it out by hand.""",
              {"input": _string("an example's name, or facts"),
               "show": {"type": "array", "items": {"type": "string"}, "description": "predicates to see"},
               "rules": _string("rules added for this run only"),
               "draft": {"type": "boolean", "description": "false: run the rules alone (default true)"}},
              ["input"]),
        _tool("template", """The documentation of a template: what it does, the shape of each predicate it reads and
              defines, an example call.
              - Its rules are never needed: run it (draft false, with the call and a few facts) to see what it
              does with your mapping.""",
              {"name": _string('"@dumbo/...", "lib/..." or "@tiger/..."')}, ["name"]),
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
        _tool("specify", """Say the problem again, cleaned up, in spec.md (problem.md stays as it is): the
              vocabulary (each predicate, its role and what an atom of it means), the requirements one by one (R1, R2,
              ... in the order given), the objective, and the readings you chose where the text is ambiguous. Texts
              of contests are often long and tangled on purpose: here each condition becomes one plain sentence.
              - Every condition of the text is a requirement, also those the examples do not test. The input and
              output formats are requirements of the interface: say them in the vocabulary (what an atom means,
              the ranges of its arguments), not as R1, R2, ...: this node meets them by its mappings, and its
              subproblems use predicates of their own. The story is no requirement, nor "no answer when nothing
              satisfies the rules" (that is how ASP works: the constraints say it), nor the domains (rows,
              values 1..N), which are rules of the parts that need them.
              - quote: the words of the text a requirement comes from, copied exactly (pieces joined with ...):
              tiger checks them.
              - The vocabulary has the node's inputs and outputs with their roles; add the helpers the requirements
              speak of (a cell, a step, a distance).
              - Optional: worth it for a long or tangled text. Call it again to correct it: it replaces spec.md.""",
              {"vocabulary": {"type": "array", "items": TERM},
               "requirements": {"type": "array", "items": REQUIREMENT},
               "objective": _string("what to minimize or maximize, with priorities; empty when none"),
               "readings": {"type": "array", "items": {"type": "string"},
                            "description": "where the text is ambiguous: the reading chosen, and why"}},
              ["vocabulary", "requirements"]),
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
        _tool("remember", """Add a note to the memory of this tree (memory.md), which later sessions read: on this
              node and the nodes below it (and, from the root, on every node).
              - Only what later sessions need and neither the text nor the examples say: a reading of the text that
              the examples confirm, an encoding that grounds too much here, a template that fits.
              - One sentence. Not the state of this session: the draft and the to-do list are kept already.""",
              {"note": _string("the note, one sentence")}, ["note"]),
        _tool("add_examples", """Write examples into this node.
              - Only for a requirement of the text that no example tests, or to correct an example you wrote
              (same name). More examples are not better.
              - Simple and basic: one thing each, on the smallest input that shows it (2 or 3 items), its
              expected output read at a glance. A wrong example costs more than a missing one. More than 15
              input facts, or more than 4 answer sets, and it is left out.
              - Among the first ones, the edge cases: an input predicate with no facts while the others have some
              (a rule written for the usual case often accepts them: nothing is derived there to reject).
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
              - A subproblem has its own predicates, in the shape its concern needs, as general as it can be (a
              proper colouring of one day reads colour(X,C), not this node's paint(X,D,C)); this node's program
              remaps them, deriving the shape they take first when it differs (monday(X,C) :- paint(X,1,C).). The
              same concern twice (two days) is one subproblem, applied twice with different mappings.
              - A transition reads the state at
              S and defines the state at S+1 under another name (next); applied with (at, at), (next, at), it
              extends this node's state step by step.
              {TIED if code_required() else UNTIED}
              - Each subproblem is written on its own: one with a mistake is reported and left out, the others are
              written. A name that exists with the same interface keeps that subproblem; with another interface,
              it is redefined (its folder written anew), unless this node's program applies it.
              - A check has no output: its constraints reject. An output that only marks what passes is lost
              unless this node reads it.
              - Worth it also when the program keeps failing and you cannot see where: with split_program, the
              current program is split as it is (each part's "code" is its rules, "code" is this node's program
              applying them, and the split must behave as the program on the examples): the part that fails its
              own examples is the wrong one.
              - Not for a step that a template does: apply the template, with rules of this node around it.
              - Not for a part of a few easy rules applied once (a domain, a guess): it stays in this node's program.
              A subproblem costs a session of its own; it pays for logic applied more than once, or hard enough to
              be tested alone. With split_program too: such a part stays in this node's code.""",
              {"subproblems": {"type": "array", "items": SUBPROBLEM, "description": "usually 2 or 3"},
               "code": _string(("" if code_required() else "optional (required with split_program): ")
                               + "the whole program of this node, applying the subproblems' templates and adding the "
                               "rules that connect them"),
               "reason": _string("why this split"),
               "split_program": {"type": "boolean", "description": "true: the parts are the current program's "
                                 "rules, split as they are"}}, ["subproblems", "code", "reason"] if code_required() else ["subproblems", "reason"]),
        _tool("delegate", f"""Hand one block of the draft to a subagent, and go on: a subproblem (sub/NAME) starts
              from the block's rules and is solved in a session of its own, beside this one. When it ends, tiger
              puts its call, `__apply_template__("{prefix}/NAME").`, in place of the block if the draft then passes
              at least as many examples, and says so; else the block stays.
              - For a block where the failures point (the constraint that rejects, the rules that force what is
              wrong) after changes of it did not fix them: a session with only that block, its own examples and
              the parent's failures has a better chance than more changes here.
              - The block is rules of the draft, copied as they are (whole lines, one commented section is a good
              block). Its interface is inferred: what it defines and the rest reads is its output, what it reads
              and does not define is its input, the rest stays private. A block that shares many predicates with the
              rest is tangled: choose another.
              - Its examples: on each example the draft passes, the block's input and output there (they must
              keep passing); the session writes those that tell what the block gets wrong.
              - Meanwhile, leave the block as it is in the draft (its call replaces it only while it is there);
              work on the other parts.""",
              {"block": _string("the block's rules, copied from the draft exactly"),
               "name": _string("the subproblem's name: lowercase, digits and _"),
               "description": _string("what the block must compute or reject, in the problem's terms, as the "
                                      "subproblem's text"),
               "why": _string("what fails, and why you think the block is where")}, ["block", "name", "description"]),
        _tool("ask", """Ask a human, when only a human can decide. When one is at the terminal, the answer is this
              call's result and the session goes on; otherwise the session ends and the node waits for the answer.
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
              are wrong by the text, while it passes every example of the human.
              - In a subproblem, report to the parent that applies it (report): what each output holds and what
              each input must hold, the readings you chose, what it does not do. The parent reads only this and the
              status, not your conversation.""",
              {"reason": _string("in a sentence"),
               "report": _string("for whoever applies this node (a subproblem): its interface as solved, readings "
                                 "chosen, limits; a few lines")}, ["reason"]),
    ]
    if node.parent is not None:
        found.insert(-2, _tool("interface", """Add inputs to this subproblem's interface (problem.md), when it needs
                     data that its input does not give: a predicate its text or steps read (a count over facts that
                     it was not given, with only their size as its input).
                     - Never define such a predicate here (empty rules, a range 1..0): what comes from outside is an
                     input. With it, examples may give its facts.
                     - The parent that applies this node maps the new input (or passes its own predicate of that
                     name): it is told.""",
                     {"input": {"type": "array", "items": {"type": "string"},
                                "description": "the predicates to add, name/arity (edge/2)"},
                      "reason": _string("what the node reads them for, in a sentence"),
                      "meanings": {"type": "array", "items": {"type": "string"}, "description": (
                          "for each one, its atom with its arguments in order and what each is: \"lent(D,B,R): on "
                          "day D, book B is lent to reader R\" (the parent gives its facts in that order)")}},
                     ["input", "reason", "meanings"]))
    if node.children:
        found.insert(-2, _tool("subproblem", """Work on a subproblem again, in a session of its own; you get its
                     outcome back.
                     - A subproblem that tiger blames for a failure here gets first the example this node needs
                     from it.""", {"name": _string("the subproblem's folder name"),
                                    "note": _string("what to look at there, if anything")}, ["name"]))
    return found


TOOL_NAMES = ("plan", "next_step", "write", "edit", "read", "check", "compare", "run", "template", "find_templates", "skill", "specify", "todo", "remember",
              "add_examples", "decompose", "delegate", "subproblem", "interface", "ask", "done")


def _tool_function(name: str):
    async def call(ctx: RunContext["Workbench"], **arguments) -> str:
        return await ctx.deps.acall(name, arguments)
    call.__name__ = name
    return call


async def _prepare(ctx: RunContext["Workbench"], defs: list[ToolDefinition]) -> list[ToolDefinition]:
    """The tools offered at this request, as the workbench says now (subproblem once split, decompose when the
    node may be split), each with its schema."""
    return [ToolDefinition(name=d["function"]["name"], description=d["function"]["description"],
                           parameters_json_schema=d["function"]["parameters"], sequential=True)
            for d in ctx.deps.offered(ctx.deps.only) if d["function"]["name"] in TOOL_NAMES]


def toolset() -> AbstractToolset:
    """The tools, for a Pydantic AI agent whose deps is the session's Workbench: each passes its arguments to the
    workbench as given (acall), one at a time; which are offered is decided before each request."""
    tools = [Tool.from_schema(_tool_function(name), name, "", {"type": "object", "properties": {}},
                              takes_ctx=True, sequential=True) for name in TOOL_NAMES]
    for tool in tools:
        tool.function_schema.validator = ARGUMENTS
    return FunctionToolset(tools).prepared(_prepare)


def _object(arguments):
    """A tool call's arguments given as the JSON text of an object (encoded twice: qwen3.8 on vLLM, an edit's
    arguments as one string), as the object."""
    while isinstance(arguments, str):
        try:
            arguments = json.loads(arguments)
        except ValueError:
            break
    return arguments


# a tool's arguments: an object, or the JSON text of one; anything else goes back to the model as an error to fix
# (Pydantic AI's validator of a schema tool takes anything, and `call(**arguments)` then fails on a string: the run
# ended there, on 23 Dec)
ARGUMENTS = SchemaValidator(core_schema.no_info_before_validator_function(_object, core_schema.dict_schema()))


def example_name(name) -> str:
    """A name as examples have them (lowercase letters, digits and _): "Empty-2x2" is empty_2x2."""
    return re.sub(r"_+", "_", re.sub(r"[^a-z0-9_]", "_", str(name).strip().lower())).strip("_") or str(name)


def reminder(text: str) -> str:
    """tiger's own finding, set apart from a tool's result, as Claude Code's system reminders are."""
    return f"<system-reminder>\n{text.strip()}\n</system-reminder>"


PLAN_FOUND = 2  # templates suggested for each part of a plan, at most


def _decoded(method, arguments: dict) -> dict:
    """The arguments of a tool call, those a list or an object (by the method's annotation) given as JSON text
    decoded: some servers' tool-call parsers pass `"[{...}]"` for an array (qwen3.6 on vLLM, the plan's parts), and
    the tool then saw no parts and said only to name them, call after call."""
    import typing
    try:
        hints = typing.get_type_hints(method)
    except Exception:
        return arguments
    def wants(hint) -> bool:
        kinds = typing.get_args(hint) or (hint,)
        return any((typing.get_origin(k) or k) in (list, dict) for k in kinds)
    decoded = dict(arguments)
    for k, v in arguments.items():
        if isinstance(v, str) and v.strip()[:1] in ("[", "{") and k in hints and wants(hints[k]):
            try:
                value = json.loads(v)
            except ValueError:
                continue
            if isinstance(value, (list, dict)):
                decoded[k] = value
    return decoded


@dataclass
class Workbench:
    """The tools on one node. run_child solves a subproblem in a session of its own and says how it went (None:
    the subproblems are left for later)."""
    node: Node
    model: str = ""
    conversation: str = ""  # the file of the session, for the attempts it records
    run_child: Callable[..., Awaitable[str]] | None = None  # async (child, note, alone=True): the child's session
    # runs in the loop; alone false when it runs beside its siblings
    subagents: int = field(default_factory=lambda: subagents_from_env())  # sibling sessions at once, at most
    on_call: Callable[[str, dict], None] | None = None  # told of each call, and of its result (the display)
    on_progress: Callable | None = None  # told of each example a call checks (checks.check_all's progress)
    on_result: Callable[[str, str], None] | None = None
    draft: str | None = None  # the program the model works on: the one left by a session, else the solution
    ended: str = ""  # "done", "ask", or "loop" (the same call again and again): the session is over
    human: Callable[[Node, str], str | None] | None = None  # a human at the terminal, asked at once (None: none)
    reviewer: Callable[[Node], str | None] | None = None  # at the root: a review of the whole tree (None: none)
    reviewed: bool = False  # done asked the reviewer (once a session)
    answerer: str = "the human"  # who answers through human: the human, or the model (auto mode)
    ending: str = ""  # the reason given with it (done), or the question (ask)
    used: dict = field(default_factory=dict)
    untested_told: list = field(default_factory=list)  # the constraints no example tests, as the session was told
    redefining: set = field(default_factory=set)  # the subproblems decompose is redefining now
    solved_seen: dict = field(default_factory=dict)  # subproblem name -> its files when a session on it ended solved
    tried: list = field(default_factory=list)  # the attempts recorded
    created: list = field(default_factory=list)  # the subproblems written
    delegated: dict = field(default_factory=dict)  # name: (Block, task) of a block whose subagent runs beside
    skills_given: set = field(default_factory=set)  # the skills the session has had (asked or pushed): pushed once
    task: str = "solve"  # or "examples": a session that writes examples, ended by done whatever the solution does
    written: list = field(default_factory=list)  # the names of the examples written
    ran: list = field(default_factory=list)  # the inputs (facts) the session ran, the latest last
    apart_refused: bool = False  # done refused once for an input that tells an untested constraint apart
    slow: str = ""  # the last check's warning of a passing example near its time limit (checks.SLOW)
    slow_refused: bool = False  # done refused once for it
    compared: set = field(default_factory=set)  # (program, encoding, generator) done was refused for: once each
    compare_asked: bool = False  # done asked once for a comparison, with none kept
    runs: int = 0  # run calls since the draft or the examples last changed: a loop when they pile up
    last_call: tuple = ()  # (name, arguments) of the last call, when it only reads: made again at once, a loop
    repeats: int = 0  # the last call made again at once, in a row: LOOP of them end the session
    flat: int = 0  # changes of the draft in a row that ran and did no better than the best attempt
    errors_seen: tuple = ()  # the errors of the last change that did not run (line numbers left out)
    same_errors: int = 0  # changes in a row that came back with those same errors
    stuck: int = 0  # changes in a row, running or not, since the draft last did better: STUCK of them, a push
    can_split: bool = True  # decompose is offered (off: --decompose never, or too deep)
    plan_first: bool = False  # the node has no program: plan before its first draft (write, edit refused till then)
    planned: bool = False  # plan was called (or a split made)
    split_planned: bool = False  # the plan splits the node: decompose before writing
    steps: list = field(default_factory=list)  # the plan's parts, written one at a time (STEPWISE or more)
    step: int = -1  # the step open now (an index of steps); len(steps): all written; -1: no steps
    step_warned: set = field(default_factory=set)  # (step, what) next_step refused once for: a second call goes on
    step_seen: str = ""  # what the open step derived after the last change (a change that leaves it: a stall)
    step_calls: set = field(default_factory=set)  # the templates the draft applied when the open step began
    only: tuple[str, ...] | None = None  # the tools of the session, when not all (EXAMPLE_TOOLS)
    kind_refused: bool = False  # plan refused once for naming no template in a problem of a known kind
    restored: bool = False  # the steps of an earlier session's plan, gone on with (restore_plan)

    def __post_init__(self):
        if self.draft is None:
            self.draft = saved_draft(self.node).strip() and saved_draft(self.node) or self.node.solution or ""

    @functools.cached_property
    def kind(self):
        """The skill of the kind of problem the node is (skills.kind_of its text), or None."""
        try:
            return skills.kind_of(self.node.description)
        except Exception:  # noqa: BLE001 - no kind: the plan goes as without one
            return None

    @property
    def unsubmitted(self) -> bool:
        """The draft is not the solution: an earlier session changed it, and it did no better."""
        return bool(self.draft.strip()) and self.draft.strip() != (self.node.solution or "").strip()

    @property
    def stepping(self) -> bool:
        """A plan written step by step, with a step open."""
        return 0 <= self.step < len(self.steps)

    @property
    def building(self) -> bool:
        """A step open before the last: the draft is not the whole program yet."""
        return 0 <= self.step < len(self.steps) - 1

    @property
    def may_split(self) -> bool:
        """decompose is offered: always at the root (when it can be split at all); in a subproblem, once a draft was
        refused as too long, or changes of it keep failing, or the session was asked to decompose."""
        if not self.can_split:
            return False
        if self.node.parent is None or self.task == "decompose":
            return True
        return self.flat >= FLAT

    def offered(self, only: tuple[str, ...] | None = None) -> list[dict]:
        """The tools offered now: decompose when the node may be split now."""
        return definitions(self.node, only, split=self.may_split or self.split_planned,
                           delegate=self.can_split and self.task == "solve" and self.run_child is not None,
                           plan=self.plan_first and (not self.planned or (self.split_planned and not self.created)),
                           steps=self.stepping)

    def _split_first(self) -> str:
        """Why write and edit are refused: a session asked to decompose writes nothing before the split."""
        if self.task == "decompose" and not self.created:
            return ("Not written: this session decomposes the node: call decompose first (the subproblems' names, "
                    "texts and interfaces). Write this node's program, applying them, once they are split.")
        if self.plan_first and not self.planned and self.task == "solve":
            return ("Not written: this node has no program yet: plan it first (plan): its parts, the logic it needs "
                    "more than once and how it is written once, and whether to split it. Then write the draft.")
        if self.split_planned and not self.created and self.task == "solve":
            return ("Not written: the plan splits this node: call decompose with its parts (or plan again, split "
                    "false, to write one program).")
        return ""

    def _wrong_arguments(self, name: str, arguments: dict, error: TypeError) -> str:
        """What is wrong with the arguments of a call, by the tool's schema (in centered_door, a subproblem's fields
        given to decompose itself, twice, answered with Python's message)."""
        schema = next((d["function"]["parameters"] for d in _definitions(self.node) if d["function"]["name"] == name),
                      None)
        if schema is None:
            return f"{name}: {error}"
        properties = schema.get("properties", {})
        unknown = sorted(set(arguments) - set(properties))
        if not unknown:
            return f"{name}: {error}"
        nested = [p for p, d in properties.items() if d.get("type") == "array" and isinstance(d.get("items"), dict)
                  and set(unknown) <= set(d["items"].get("properties", {}))]
        return (f"Not done: {name} has no argument {', '.join(unknown)}. Its arguments: "
                + ", ".join(f"{p}{' (required)' if p in schema.get('required', []) else ''}" for p in properties) + "."
                + (f" {', '.join(unknown)} {'is a field' if len(unknown) == 1 else 'are fields'} of each item of "
                   f"{nested[0]}: {name}({nested[0]}=[{{{', '.join(unknown)}, ...}}], ...)." if nested else ""))

    def _unchanged(self, name: str, arguments: dict) -> bool:
        """A write or edit that leaves the draft as it is (in ball_sort, the same program written 9 times in a row,
        each time with the same errors): made again at once, it is a loop, as a reading call made again is."""
        if not self.draft.strip():
            return False
        if name == "write":
            after = clean_code(str(arguments.get("program", "")))
        elif name == "edit":
            old, new = str(arguments.get("old_text", "")), str(arguments.get("new_text", ""))
            if not old or self.draft.count(old) != 1:
                return False
            after = self.draft.replace(old, new)
        else:
            return False
        return uncommented(after) == uncommented(self.draft)  # in centered_door, edits of comments alone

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
        if said := next((s for text in _texts(arguments) if (s := asp.outside_said(text))), None):  # files out of
            # the node's reach stay so, and a script runs only if it is harmless
            text = f"Not made: {said}. Write the rules and the facts themselves."
            if self.on_result:
                self.on_result(name, text)
            return text
        key = ((name, yaml.safe_dump(arguments, sort_keys=True)) if name in READING
               else ("unchanged", uncommented(self.draft)) if self._unchanged(name, arguments) else ())
        if key and key == self.last_call:
            self.repeats += 1
            text = ("The same call as your last one, and nothing changed since: its answer is the one above. Making "
                    "it again will not change it. Change something (the draft, the input, the rules you run) or do "
                    "something else.")
            if self.repeats >= LOOP:  # in hashi, 12 more after this answer: a fresh session starts from the folder
                self.ended, self.ending = "loop", f"the same {name} call {self.repeats + 1} times in a row"
                text = f"The session ends: {self.ending}. The draft and the to-do list are kept for the next one."
            if self.on_result:
                self.on_result(name, text)
            return text
        self.last_call, self.repeats = key, 0
        if self.on_progress is not None:  # the examples this call checks: shown on this session's display
            checks.PROGRESS.set(self.on_progress)
        method = getattr(self, f"a{name}", None) if name in ASYNC_TOOLS else getattr(self, name, None)
        if name.startswith("_") or name in NOT_TOOLS or not callable(method):
            text = f"There is no tool {name!r}."
        else:
            try:
                text = method(**_decoded(method, arguments))
                if inspect.isawaitable(text):
                    text = await text
            except TypeError as e:
                text = self._wrong_arguments(name, arguments, e)
        text = text if len(text) <= TOOL_CHARS else text[:TOOL_CHARS] + "\n... (cut)"
        if landed := [self._landed(n) for n, (_, task) in list(self.delegated.items()) if task.done()]:
            text += "\n" + reminder("\n\n".join(landed))
        if self.ended and not self.ending:  # done, ask: what the model gave; a round's end says its own
            self.ending = str(arguments.get("reason") or arguments.get("question") or "")
        if self.on_result:
            self.on_result(name, text)
        return text

    # ------------------------------------------------------------ the plan
    def plan(self, parts: list | None = None, twice: list | None = None, split: bool = False,
             reason: str = "") -> str:
        """Before the first draft of a node with no program (v5's plan step, back: without it, in nono the model
        wrote the row rules, then a copy for the columns, and never thought of one line check applied twice)."""
        if not self.plan_first:
            return "Not planned: this node has a program already: change it (edit), or decompose it."
        split = split is True or str(split).lower() == "true"
        given = [p for p in parts or [] if isinstance(p, dict) and str(p.get("name", "")).strip()]
        if not given:
            return "Not planned: name the parts of this node (parts: name and what it does)."
        twice = [_said(t) for t in (twice if isinstance(twice, list) else [twice] if twice else []) if _said(t)]
        if split and not self.can_split:
            return "Not planned: this node cannot be split (too deep, or decomposition is off): plan with split false."
        if not split and (refused := self._kind_first(given)):
            return refused

        self.planned, self.split_planned = True, split
        kind = self.kind
        plan = {"parts": [_step(p) for p in given], "twice": twice, "reason": " ".join(str(reason).split()),
                "split": split, "stepwise": not split and 0 < stepwise_from_env() <= len(given), "step": 0,
                "session": self.conversation, "kind": kind.name if kind else "", "kind_refused": self.kind_refused,
                "set_aside": ""}

        def keep(s):
            s.twice, s.plan = twice, plan  # twice: a stalled round asks to split it (_flat)
        state.update(self.node, keep)
        items = [f"{p['name']}: {' '.join(str(p.get('does', '')).split())}" for p in given]
        items += [f"written once, applied per use: {t}" for t in twice]
        if len(items) > 1 and not split:
            self.todo([{"text": i, "status": "pending"} for i in items])
        self.node.log(f"## Plan: {'a split' if split else 'one program'} ({', '.join(p['name'] for p in given)})\n"
                      + "".join(f"- twice: {t}\n" for t in twice) + str(reason).strip())
        once = (" Write each piece of logic needed more than once as a template of the program "
                "(`__template__(\"NAME\").` its rules `__end__.`, before its first use), and apply it once per use "
                "with its own mapping (the skill templates)." if twice else "")
        if split:
            return ("Planned: a split. Call decompose now, each part a subproblem (a piece of logic needed twice is "
                    "one subproblem, applied twice)." + ("" if not twice else once.replace(" Write each", " Or write each")))
        if 0 < stepwise_from_env() <= len(given):
            self.steps = [_step(p) for p in given]
            self.step = 0
            self.step_calls = set(templates.CALLED.findall(self.draft or ""))
            self._step_todo()
            return (f"Planned: one program for this node, written in {len(self.steps)} steps, one at a time: "
                    + "; ".join(f"{i}. {st['name']}" for i, st in enumerate(self.steps, 1)) + "." + once + "\n\n"
                    + self._step_brief())
        return ("Planned: one program for this node" + (", its parts in the to-do list" if len(items) > 1 else "")
                + "." + once + self._templates_for(given) + " Write the draft now.")

    def _kind_first(self, parts: list[dict]) -> str:
        """A plan that names no template, for a problem of a kind with templates of its own: refused once, with
        them (and the kind's skill, when the session has not had it). '' when the plan goes on."""
        kind = self.kind
        if kind is None or not kind.topics or self.kind_refused or any(_step(p)["template"] for p in parts):
            return ""
        found = context.topic_templates(self.node, kind.topics)
        if not found:
            return ""
        self.kind_refused = True
        text = (f"Not planned yet: no part names a template, and this problem looks like one of the kind {kind.name} "
                f"({kind.description.rstrip('.')}). Its templates (dumbo-asp, {', '.join(kind.topics)}): tested pieces that do "
                f"parts of such problems, with the data mapped to their predicates:\n"
                + "\n".join(context._line(n, s) for n, s in found)
                + "\nFor each part, see whether one does it (`template` NAME shows its interface and an example "
                  "call), and plan again naming it in the part's template. To keep the plan as it is, call plan "
                  "again with the same parts and say why in reason.")
        if kind.name not in self.skills_given:
            self.skills_given.add(kind.name)
            text += f"\n\nThe skill {kind.name}:\n{skills.text(kind.name)}"
        return text

    # ------------------------------------------------------------ a plan, step by step
    def _plan_step(self) -> None:
        """The step reached, in the node's plan (state.json): a later session goes on from it."""
        def keep(s):
            if s.plan:
                s.plan["step"] = self.step
        state.update(self.node, keep)

    def restore_plan(self) -> bool:
        """An earlier session's plan written step by step and not finished: its steps again, from the step reached
        (a new session, a new round, --resume). False when there is none to go on with."""
        plan = state.load(self.node).plan
        parts = plan.get("parts") or []
        step = plan.get("step", -1)
        if (not plan.get("stepwise") or plan.get("set_aside") or plan.get("split")
                or not isinstance(step, int) or not 0 <= step < len(parts)):
            return False
        self.steps = [_step(p) for p in parts if isinstance(p, dict) and p.get("name")]
        if len(self.steps) != len(parts):
            self.steps = []
            return False
        self.step, self.planned, self.restored = step, True, True
        self.step_calls = set(templates.CALLED.findall(self.draft or ""))
        self._step_todo()
        return True

    def set_aside_plan(self, why: str) -> None:
        """The node's plan no longer followed (a new plan asked for): said in state.json, its steps out of the to-do
        list."""
        def keep(s):
            if s.plan and not s.plan.get("set_aside"):
                s.plan["set_aside"] = why
        state.update(self.node, keep)
        if self.steps:
            self.steps, self.step = [], -1
        items = [i for i in todo_items(self.node) if not str(i.get("text", "")).startswith("step ")]
        self.todo(items)

    def _plan_todo(self, passing: bool, ended: bool = False) -> None:
        """The items of a plan written whole, kept by tiger as _step_todo keeps a stepwise plan's: a part done when
        every example passes and the draft applies its template; every one of them done when the session ends with
        done. The other items (the model's, the human's) stay as they are; an item done is never undone."""
        if self.stepping or not (passing or ended):
            return
        plan = state.load(self.node).plan or {}
        if not plan or plan.get("split") or plan.get("stepwise") or plan.get("set_aside"):
            return
        applied = set(templates.CALLED.findall(self.draft or "")) if passing else set()
        ready = {f"written once, applied per use: {t}" for t in plan.get("twice") or [] if ended}
        for p in plan.get("parts") or []:
            name = " ".join(str(p.get("template") or "").split()).strip('"')
            if ended or (name and name.lower() != "none" and name in applied):
                ready.add(f"{p.get('name', '')}: {' '.join(str(p.get('does', '')).split())}")
        items = todo_items(self.node)
        if not any(isinstance(i, dict) and i.get("text") in ready and i.get("status") != "done" for i in items):
            return
        self.todo([dict(i, status="done") if isinstance(i, dict) and i.get("text") in ready else i
                   for i in items if isinstance(i, dict)])

    def _step_todo(self) -> None:
        """The to-do list: the steps, those before the open one done, the open one in progress."""
        self.todo([{"text": f"step {i}: {st['name']}", "status": "done" if i - 1 < self.step else
                    "in_progress" if i - 1 == self.step else "pending"} for i, st in enumerate(self.steps, 1)])

    def _step_brief(self) -> str:
        """The step open now: what it does, what it defines, and its template's interface (or the templates that may
        do it, when it planned none)."""
        st, n = self.steps[self.step], len(self.steps)
        lines = [f"Step {self.step + 1} of {n}: {st['name']}. {st['does']}"]
        if st["defines"]:
            lines.append("It defines: " + ", ".join(st["defines"]) + ".")
        name = st["template"]
        if name:
            doc = context.template_doc(self.node, name)
            if doc.startswith("There is no template"):
                lines.append(doc + " Write its rules, or apply a template that does the step.")
            else:
                lines.append(f"It applies {name}:\n{context.cut(doc, 2000)}")
        else:
            query = f"{st['name']}: {st['does']}"
            kind = self.kind
            if kind is not None and kind.topics and (found := context.matching(self.node, query, PLAN_FOUND + 1,
                                                                               topics=kind.topics)):
                lines.append(f"No template planned; of the templates for problems of this kind ({kind.name}), the "
                             f"closest to the step (`template` NAME shows the interface; apply one that does it, "
                             f"with the data mapped to its predicates): "
                             + "; ".join(f"{t} ({' '.join(summary.split())[:90]})" for t, summary in found) + ".")
                if found := [f for f in context.matching(self.node, query, PLAN_FOUND, context.SIMILAR_PLAN)
                             if f[0] not in {t for t, _ in found}]:
                    lines.append("Other templates that may do it: "
                                 + "; ".join(f"{t} ({' '.join(summary.split())[:90]})" for t, summary in found) + ".")
            elif found := context.matching(self.node, query, PLAN_FOUND, context.SIMILAR_PLAN):
                lines.append("No template planned; these may do it (tested: `template` NAME shows the interface): "
                             + "; ".join(f"{t} ({' '.join(summary.split())[:90]})" for t, summary in found) + ".")
            elif found := context.matching(self.node, query, PLAN_FOUND):
                lines.append("No template planned, and none matches it well; the closest (weak matches: apply one "
                             "only if `template` NAME shows that it does the step): "
                             + "; ".join(f"{t} ({' '.join(summary.split())[:90]})" for t, summary in found) + ".")
            lines.append(_step_skeleton(st))
        lines.append(f"Above its rules, write the line `% step: {st['name']} -> "
                     + (f"{name}`." if name else "TEMPLATE`, the one that does it; or `-> own template: why none of "
                        "those found does it`."))
        first = not self.draft.strip()
        lines.append(f"{'Write the draft with it' if first else 'Add it to the draft (edit: below the earlier steps)'}"
                     f". tiger shows what the step's predicates derive on the smallest example; when they do what the "
                     f"step says, call next_step."
                     + (" The examples test the whole program: they are for the last step." if self.building else
                        " This is the last step: the draft now answers to every example."))
        return "\n".join(lines)

    @staticmethod
    def _partial(program: str) -> "asp.Result":
        """A draft not complete yet, solved for what its steps derive: an incremental one that has an answer set at
        0 steps (no goal yet: its step rules never run) at STEP_HORIZON steps instead, when it has one there."""
        result = asp.solve(program, 1, RUN_TIMEOUT)
        if asp.incremental(program) and result.status == "SAT" and result.horizon == 0 and STEP_HORIZON:
            fixed = asp.solve(program, 1, RUN_TIMEOUT, horizon=STEP_HORIZON)
            if fixed.status == "SAT" and fixed.models:
                fixed.horizon = STEP_HORIZON
                return fixed
        return result

    def _step_view(self) -> str:
        """What the step open now derives on the smallest example: the atoms of each predicate it defines (some),
        the assertions that fire. The draft before the last step is not the whole program: this is what tells."""
        st = self.steps[self.step]
        if not self.node.examples:
            return ""
        example = min(self.node.examples, key=lambda e: e.input.stat().st_size)
        try:
            program = templates.expand(self.node, self.draft)
        except ValueError as e:
            return f"Step {self.step + 1} ({st['name']}): the draft does not expand: {e}"
        result = self._partial(program + "\n" + example.input.read_text())
        head = f"Step {self.step + 1} of {len(self.steps)} ({st['name']}), on the smallest example ({example.name})" + (
            f" at {STEP_HORIZON} steps (incremental: the first number of steps with an answer set is 0 while no goal "
            f"asks for more)" if result.horizon == STEP_HORIZON and asp.incremental(program) else "") + ":"
        if result.status == "UNSAT":
            if found := self._rejecting(example.name):
                return (head + " no answer set: the rules so far reject every answer there. Without any one of these "
                        "constraints of the draft there is an answer set: " + "; ".join(found) + ". Fix the one that "
                        "is wrong (run, with show, its body's atoms) before going on.")
            return (head + " no answer set: the rules so far reject every answer there. Find the constraint (run, "
                    "with show) before going on.")
        if result.status != "SAT" or not result.models:
            return head + f" {result.status.lower()}: " + result.error[:300]
        atoms = result.models[0].atoms
        lines = [head]
        for sig in st["defines"]:
            name, arity = _signature_of(sig)
            named = [a for a in atoms if asp.predicate(a)[0] == name]
            found = sorted(a for a in named if arity is None or asp.predicate(a)[1] == arity)
            other = sorted({asp.predicate(a)[1] for a in named} - {arity}) if not found and arity is not None else []
            if other:  # the program defines it with another arity than the plan said: shown as it is
                found = sorted(named)
            shown = " ".join(f"{a}." for a in found[:STEP_ATOMS]) + (f" ... ({len(found)} atoms)"
                                                                      if len(found) > STEP_ATOMS else "")
            said = (f"{sig} (the draft defines {', '.join(f'{name}/{k}' for k in other)}, not /{arity} as planned)"
                    if other else sig)
            lines.append(f"- {said}: {shown or 'none'}")
        if fired := [a for a in atoms if a.startswith("__debug__(")]:
            lines.append("- assertions that fire: " + "; ".join(fired[:3]))
        return "\n".join(lines)

    def _step_stall(self, view: str) -> str:
        """Changes of the draft in a step that leave what the step derives as it was: a stall, as changes that do no
        better are on the whole program (FLAT a reminder, ROUND the end of the round)."""
        self.flat = self.flat + 1 if view == self.step_seen else 0
        self.step_seen = view
        if not self.flat:
            self.stuck = 0
            return ""
        if self.task == "solve" and (limit := round_from_env()) and self.flat >= limit and not self.ended:
            self.ended, self.ending = "round", (f"{self.flat} changes of the draft in a row left what step "
                                                f"{self.step + 1} derives as it was")
            return "\n" + reminder(f"The round ends: {self.ending}. The next round starts from the best attempt, "
                                    "with a fresh look at the plan.")
        if self.flat % FLAT:
            return ""
        st = self.steps[self.step]
        return "\n" + reminder(
            f"{self.flat} changes of the draft in a row left what step {self.step + 1} ({st['name']}) derives as it "
            "was: they do not touch what is wrong. Run the step's rules alone on a small input of your own (run, "
            "draft false, show its predicates) and compare with what the step should give; or the step does "
            "what it should already: call next_step (an example cannot pass before the last step).")

    def next_step(self, reason: str = "") -> str:
        if not self.stepping:
            return "No step is open: the plan is written whole (or there is no plan written step by step)."
        st = self.steps[self.step]
        if not self.draft.strip():
            return f"Not done: the draft is empty: write the rules of step {self.step + 1} ({st['name']}) first."
        outcomes = checks.check_all(self.node, code=self.draft)
        if errors := run_errors(self.node, self.draft, outcomes):
            return "Not done: the draft does not run:\n" + "\n".join(f"- {e}" for e in errors)
        doubts = []
        everywhere = set()
        for e in self.node.examples:
            try:
                result = self._partial(templates.expand(self.node, self.draft) + "\n" + e.input.read_text())
            except ValueError:
                continue
            if result.models:
                everywhere |= set(result.models[0].atoms)
        for sig in st["defines"]:
            name, arity = _signature_of(sig)
            if not any(asp.predicate(a)[0] == name for a in everywhere):  # another arity than planned: defined
                doubts.append(("empty " + sig, f"{sig}, which the step defines, has no atom in the first answer set "
                               "of any example: is the rule missing, or does it never fire?"))
        if st["template"] and not context.template_doc(self.node, st["template"]).startswith("There is no") \
                and st["template"] not in templates.CALLED.findall(self.draft):
            doubts.append(("template", f"the step planned {st['template']}, and the draft does not apply it"))
        if not st["template"]:
            doubts += self._step_template_doubts(st)
        if any(a.startswith("__debug__(") for a in everywhere):
            doubts.append(("debug", "an assertion fires on an example (check shows which)"))
        new = [(k, text) for k, text in doubts if (self.step, k) not in self.step_warned]
        if new:
            self.step_warned |= {(self.step, k) for k, _ in new}
            return ("Not done yet: " + "; ".join(text for _, text in new) + ". Fix it, or call next_step again "
                    "to go on as it is (say why).\n" + self._step_view())
        self.node.log(f"## Step {self.step + 1} of {len(self.steps)} written: {st['name']}\n{str(reason).strip()}")
        self.step += 1
        self.flat, self.stuck, self.step_seen = 0, 0, ""
        self.step_calls = set(templates.CALLED.findall(self.draft))
        self._step_todo()
        self._plan_step()
        if self.step == len(self.steps):
            return (f"All {len(self.steps)} steps are written. The draft on every example now: "
                    + self.results(record=True))
        return f"Step {self.step} done.\n\n" + self._step_brief()

    def _close_last_step(self) -> str:
        """The plan's last step, closed by the change that makes every example pass."""
        st = self.steps[self.step]
        self.node.log(f"## Step {self.step + 1} of {len(self.steps)} written: {st['name']}\n"
                      "closed by the change that made every example pass")
        self.step += 1
        self.flat, self.stuck, self.step_seen = 0, 0, ""
        self.step_calls = set(templates.CALLED.findall(self.draft))
        self._step_todo()
        self._plan_step()
        return f"All {len(self.steps)} steps are written: the last one ({st['name']}) is closed with this change."

    def _step_template_doubts(self, st: dict) -> list[tuple[str, str]]:
        """A step with no planned template is a template of the program (or applies one it found): defined, applied,
        its outputs those the plan says it defines."""
        name = _step_template(st)
        applied = set(templates.CALLED.findall(self.draft))
        block = re.search(r'__template__\(\s*"' + re.escape(name) + r'"\s*\)\s*\.(.*?)__end__\s*\.', self.draft,
                          re.DOTALL)
        if block is None:
            if applied - self.step_calls:  # it applies a template of its own choice: the step is that
                return []
            return [("local template", f'the step is not a template of the program: write its rules inside '
                                       f'`__template__("{name}"). ... __end__.` with its interface, and apply it')]
        doubts = []
        if name not in applied:
            doubts.append(("not applied", f'the template "{name}" is defined and never applied: add '
                                          f'`__apply_template__("{name}").`'))
        declared = {(p, int(n)) for p, n in  # the name a constant (dumbo-asp 0.16) or a string
                    re.findall(r'__output__\(\s*"?(\w+)"?\s*,\s*(\d+)', block.group(1))}
        missing = [sig for sig in st["defines"]  # by name: the arity the template declares is its interface
                   if not any(d[0] == _signature_of(sig)[0] for d in declared)]
        if missing:
            doubts.append(("outputs", f'the template "{name}" declares no `__output__` for {", ".join(missing)}, '
                                      f"which the step defines"))
        return doubts

    def _templates_for(self, parts: list[dict]) -> str:
        """The templates whose words or meaning match each part of a plan (context.matching), at most PLAN_FOUND each,
        none twice: tested logic the draft may apply instead of writing it (v6 searches templates in its plan too)."""
        seen, lines = set(), []
        for part in parts:
            query = f"{part['name']}: {' '.join(str(part.get('does', '')).split())}"
            found = [(n, summary) for n, summary in context.matching(self.node, query, PLAN_FOUND, context.SIMILAR_PLAN)
                     if n not in seen][:PLAN_FOUND]
            seen |= {n for n, _ in found}
            if found:
                lines.append(f"- {part['name']}: " + "; ".join(f"{n} ({' '.join(summary.split())[:90]})"
                                                                for n, summary in found))
        if not lines:
            return ""
        return ("\nTemplates that may do a part (tested: apply one with `__apply_template__` instead of writing its "
                "rules, after `template` NAME shows its interface; a part none of them fits stays rules of yours):\n"
                + "\n".join(lines) + "\n")

    # ------------------------------------------------------------ the draft
    def write(self, program: str = "") -> str:
        if refused := self._split_first():
            return refused
        program = clean_code(str(program))
        if not program.strip():
            return 'No program given: put it in "program".'
        self._set_draft(program)
        self.runs = 0
        said = f"The draft has {len(program.splitlines())} lines. " + self.results(record=True)
        return said + ("\n" + reminder(told) if (told := self._applied_meanings(self.draft)) else "")

    def edit(self, old_text: str = "", new_text: str = "") -> str:
        if refused := self._split_first():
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
        said = "Edited. " + self.results(record=True)
        return said + ("\n" + reminder(told) if (told := self._applied_meanings(self.draft)) else "")

    def read(self, expanded: bool = False) -> str:
        if not self.draft.strip():
            return "The draft is empty."
        if expanded is True or str(expanded).lower() == "true":
            try:
                view = templates.expanded_view(self.node, self.draft)
            except ValueError as e:
                return f"The draft does not expand: {e}"
            return ("The draft as clingo gets it, its template calls expanded (to read: the calls stay in the draft; "
                    "a template's rules change through its arguments):\n" + view)
        return "\n".join(f"{i:>4}  {line}" for i, line in enumerate(self.draft.splitlines(), 1))

    def check(self) -> str:
        if not self.draft.strip():
            return "The draft is empty: write it first."
        return self.results(record=True)

    def results(self, record: bool = False) -> str:
        """The draft on every example, as a solution is tested; with record, the draft becomes an attempt (and the
        solution) when it does better than every attempt so far, or passes every example."""
        if not self.node.examples:
            return ("No examples yet: nothing tests the draft. Write examples from the text first (add_examples), "
                    "then change the draft until they pass.")
        outcomes = checks.check_all(self.node, code=self.draft)
        self.slow = next((d for o in outcomes for d in o.details if d.startswith(checks.SLOW)), "")
        errors = run_errors(self.node, self.draft, outcomes)
        if errors:  # a mistake to fix, not a sign that the approach is wrong: the count of flat changes waits
            text = "It does not run:\n" + "\n".join(f"- {e}" for e in errors)
            if record:
                self.stuck += 1
            return text + (self._same_errors(errors) + self._stuck() if record else "")
        if record:
            self.errors_seen, self.same_errors = (), 0
        passed = sum(o.ok for o in outcomes)
        if self.building and passed < len(outcomes):  # not the whole program yet: what the open step derives
            view = self._step_view()
            pushed = ""
            if record:
                self._record(outcomes)
                pushed = self._step_stall(view)
            return (f"It runs. ({passed} of {len(outcomes)} examples pass: they test the whole program, which is "
                    f"not complete before the last step.)\n" + view + pushed)
        head = (f"All {passed} examples pass." if passed == len(outcomes)
                else f"{passed} of {len(outcomes)} examples pass.")
        if record and passed == len(outcomes) and self.stepping and self.step == len(self.steps) - 1:
            head += " " + self._close_last_step()  # no turn spent on next_step: the whole program passes
        recorded = self._record(outcomes) if record else None
        if record and passed == len(outcomes):
            self._plan_todo(passing=True)
        if record:
            self.flat = 0 if recorded is not None or passed == len(outcomes) else self.flat + 1
            self.stuck = 0 if not self.flat else self.stuck + 1
            if self.task == "solve" and (limit := round_from_env()) and self.flat >= limit and not self.ended:
                self.ended, self.ending = "round", (f"{self.flat} changes of the draft in a row did no better than "
                                                    f"the best attempt")
                return (head + "\n" + context.outcome_lines(outcomes) + "\n" + reminder(
                    f"The round ends: {self.ending}. The next round starts from the best attempt, with a fresh "
                    f"look at the failures."))
        if empty := empty_template_inputs(self.node, self.draft) + endless(self.draft):
            head += "\n" + reminder("\n".join(empty))
        if recorded is None:
            return (head + "\n" + context.outcome_lines(outcomes) + self._pushed(outcomes)
                    + (self._flat(outcomes) or self._stuck()))
        head += f" Recorded as attempt {recorded.number}: the solution now."
        notes = self.notes(outcomes)
        return "\n".join([head, context.outcome_lines(outcomes)] + ([reminder("\n\n".join(notes))] if notes else []))

    def _applied_meanings(self, program: str) -> str:
        """The first time the program applies a subproblem with a mapping: what that subproblem reads and writes,
        argument by argument, beside the predicates it is given (a subproblem that reads out(D,B,R), given this
        program's out(B,R,D), reads a book as a day and checks nothing)."""
        shown = getattr(self, "meanings_shown", set())
        new = {k: v for k, v in splits.applied_meanings(self.node, program).items() if k not in shown}
        self.meanings_shown = shown | set(new)
        if not new:
            return ""
        return ("What the subproblems you apply read and write: the predicate you give each must hold the same, "
                "its arguments in the same order (else derive one that does, and give that):\n" + "\n".join(
                    f"{name}:\n" + "\n".join(lines) for (name, _), lines in new.items()))

    def _same_errors(self, errors: list[str]) -> str:
        """The same errors after another change (in nono, 20 changes of the aggregates around a bare `K`, the error
        before it): a reminder at SAME_ERRORS, and the end of the round at twice that."""
        seen = tuple(re.sub(r"at column \d+", "", line.strip()) for e in errors for line in e.splitlines()
                     if line.strip().startswith("error"))  # the messages, not the line: it changes with each edit
        self.same_errors = self.same_errors + 1 if seen and seen == self.errors_seen else 0
        self.errors_seen = seen
        if self.same_errors + 1 >= 2 * SAME_ERRORS and self.task == "solve" and round_from_env() and not self.ended:
            self.ended, self.ending = "round", f"the same error after {self.same_errors + 1} changes in a row"
            return "\n" + reminder(f"The round ends: {self.ending}. The next round starts from the best attempt.")
        if self.same_errors + 1 >= SAME_ERRORS:
            return "\n" + reminder(
                f"The same error, {self.same_errors + 1} changes in a row: they do not touch its cause. Read only "
                "the place it points at (the line, the column, what stands just before it) and fix that; or remove "
                "the rule and write it again in another way.")
        return ""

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
        if outcomes and all(o.ok or o.status == checks.SKIP for o in outcomes):
            checks.holdout_ahead(self.node, self.draft)  # for the end and tiger status: never shown here
        trusted = state.human(self.node)
        if self.node.children and any(o.ok and o.example in trusted for o in outcomes):
            ex.write_derived(self.node, self.draft)  # its parts' examples, from the trusted ones it passes now
        now = attempts.current(self.node)
        return attempt if now is not None and now.number == attempt.number else None

    def _flat(self, outcomes: list[checks.Outcome]) -> str:
        """Every FLAT changes of the draft that ran and did no better: change the approach, not the rules
        (decompose)."""
        if not self.flat or self.flat % FLAT or self.task != "solve" or not self.can_split:
            return ""
        failing = [o.example for o in outcomes if not o.ok]
        if twice := self._twice_unsplit():
            return "\n" + reminder(
                f"{self.flat} changes of the draft in a row did no better than the best attempt"
                + (f" (failing now: {', '.join(failing)})" if failing else "") + ". Your plan named logic this node "
                "needs more than once: " + "; ".join(twice) + ". Written here among the other rules, it cannot be "
                "tested alone. Split it now: decompose, that logic one subproblem (in predicates of its own, on one "
                "generic line, day or layer) with small examples of its own, and this node applies it once per use "
                "with its own mapping; the rest stays rules of this node.")
        return "\n" + reminder(
            f"{self.flat} changes of the draft in a row ran and did no better than the best attempt"
            + (f" (failing now: {', '.join(failing)})" if failing else "") + ". Another change of the same program "
            "is unlikely to find what is wrong. When the failures point at one block of the draft (the constraint "
            "that rejects, the rules that force what is wrong), hand it to a subagent (delegate) and go on with the "
            "rest; when the approach itself is wrong, split the node into parts that can each be stated and tested "
            "alone (decompose)."
            + (f" After {round_from_env()} such changes the round ends, and the next starts from the best attempt."
               if round_from_env() else "") + self._suggested(outcomes))

    def _stuck(self) -> str:
        """Every STUCK changes in a row with no improvement, those that do not run included: change the approach. The
        FLAT reminder counts only changes that run, and a session whose drafts keep failing to run never gets it."""
        if not self.stuck or self.stuck % STUCK or self.task != "solve" or not self.can_split:
            return ""
        twice = self._twice_unsplit()
        return "\n" + reminder(
            f"{self.stuck} changes of the draft in a row did no better than the best attempt (some did not even "
            "run). The program is too big to get right in one piece: "
            + (("split it now: decompose, the logic your plan said this node needs more than once ("
                + "; ".join(twice) + ") one subproblem, tested alone on small examples of its own and applied once "
                "per use.") if twice else
               "split it (decompose) into parts that can each be stated and tested alone, the hardest first; or "
               "rewrite it in small steps, a few rules at a time, each checked with run before the next."))

    def _twice_unsplit(self) -> list[str]:
        """The logic needed twice that the node's plan named, while the node is not split and may be, and the draft
        does not write it once either (no template of its own): what a stalled node should make a subproblem (in
        nono, the line check written for rows, then copied for columns). A draft with its own template follows the
        plan already: its stall is elsewhere (in sudoku, pushed to split an all-different it had written once)."""
        if not self.can_split or self.node.children or self.task != "solve" or "__template__(" in self.draft:
            return []
        return list(state.load(self.node).twice)

    @property
    def can_delegate(self) -> bool:
        return self.can_split and self.task == "solve" and self.run_child is not None

    def _suggested(self, outcomes: list[checks.Outcome]) -> str:
        """The block the failures point at, offered to delegate (in round 7, delegate was never called)."""
        if not self.can_delegate or self.delegated:
            return ""
        found = delegating.pointed(self.node, self.draft, outcomes)
        if found is None:
            return ""
        text, block, count = found
        return (f"\n\nThe failures point at this block: its constraints reject the expected answer set of {count} "
                f"failing example{'s' if count > 1 else ''}:\n```\n{text.strip()}\n```\nInput {', '.join(block.inputs)}"
                f"; output {', '.join(block.outputs) or '- (a check)'}. Delegate it (delegate, with this block, the "
                f"name {delegating.name_for(self.node, block)} and what it must do), and go on with the rest"
                + ("; if you do not, tiger delegates it when the round ends." if round_from_env() else "."))

    async def auto_delegate(self) -> str:
        """At the end of a round that stalled: the block the failures of the best attempt point at, delegated by
        tiger (the round then waits for it, and the next starts from what came of it)."""
        if not self.can_delegate or self.delegated or self.ending.startswith("the same error"):
            return ""
        if self._twice_unsplit():  # the next round is asked to split it instead (session: split_now)
            return ""
        if self.unsubmitted and self.node.solution is not None:
            self._set_draft(self.node.solution)  # the next round starts from it
        outcomes = checks.check_all(self.node, code=self.draft)
        found = delegating.pointed(self.node, self.draft, outcomes)
        if found is None:
            return ""
        text, block, count = found
        name = delegating.name_for(self.node, block)
        said = await self.adelegate(text, name, delegating.description_of(block),
                                    f"tiger delegated it when a round stalled: its constraints reject the expected "
                                    f"answer set of {count} failing examples")
        return said if said.startswith("Delegated") else ""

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
        said = run_program(self.node, program, str(input), show or None, judge=not alone and not str(rules or "").strip())
        if "(" in str(input) and str(input).strip() not in self.ran:
            self.ran = [*self.ran, str(input).strip()][-RAN_KEPT:]
        if empty := empty_template_inputs(self.node, program) + endless(program):
            said += "\n" + reminder("\n".join(empty))
        if said.startswith("No answer set"):
            if not alone and self.draft.strip() and str(rules or "").strip():
                said += "\n" + self._draft_rejects(str(input), clean_code(str(rules)))
            said += ("\nBefore changing rules: does this input have a solution at all, by the text? (Some inputs "
                     "have none.) Try the rules on an input you know has one.")
        self.runs += 1
        if self.runs % RUNS == 0:
            said += "\n" + reminder(
                f"{self.runs} runs since the draft or the examples last changed. If they keep telling you the same "
                f"thing, change course: edit the draft with what you learned, write the rules yourself instead of "
                f"fitting a template, try an input that surely has a solution, or `ask`.")
        return said

    def told_apart(self, untested: list[str]) -> list[tuple[str, str]]:
        """The untested constraints that an input the session ran tells apart (the solution has no answer set on it,
        without the constraint it has some), each with the latest such input. In nono, a session found that a
        line with a clue and nothing filled was accepted, put back the constraint that rejects it, and kept no
        example of it: the constraint stayed untested."""
        code = self.node.solution
        if not untested or not self.ran or code is None:
            return []
        try:
            statements = templates.statements(code)
        except ValueError:
            return []
        found = []
        for constraint in untested:
            rest = [str(s) for s in statements if str(s) != constraint]
            if len(rest) == len(statements):
                continue
            for given in reversed(self.ran):
                if (run_program(self.node, code, given, None).startswith("No answer set")
                        and HAS_ANSWER.match(run_program(self.node, "\n".join(rest) + "\n", given, None))):
                    found.append((constraint, given))
                    break
        return found

    def _told_apart_text(self, pairs: list[tuple[str, str]]) -> str:
        return "\n".join(f"- `{c}`: the input you ran `{' '.join(i.split())[:300]}` has no answer set with it, and "
                         f"some without it" for c, i in pairs)

    def _draft_rejects(self, input: str, rules: str) -> str:
        """Why draft and rules together have no answer set, when the draft's constraints are the cause: those whose
        removal gives one (up to a few), with how to run the rules alone."""
        said = ("The draft ran too (draft true), with your rules: its constraints apply. To try your rules alone, "
                "run with draft false.")
        if found := self._rejecting(input, rules):
            said += " Without any one of these constraints of the draft there is an answer set: " + "; ".join(found)
        return said

    def _rejecting(self, input: str, rules: str = "", seconds: float = REJECTING_SECONDS) -> list[str]:
        """The constraints of the draft whose removal gives an answer set on input (with rules), up to a few, tried
        for at most seconds in all (one clingo run each)."""
        try:
            statements = templates.statements(self.draft)
        except ValueError:
            return []
        found, start = [], time.monotonic()
        for i, s in enumerate(statements):
            if not mutants.removable(s) or len(found) >= 3:
                continue
            if time.monotonic() - start > seconds:
                break
            rest = "\n".join(str(t) for j, t in enumerate(statements) if j != i)
            if not run_program(self.node, rest + "\n" + rules, input, None).startswith("No answer set"):
                found.append(f"`{s}`")
        return found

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
        return f"Written to {Path(memory.FILE).name}: {line}"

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
                self.untested_told = list(untested)
                found.append("The solution passes all the examples also without any one of these constraints: "
                             "either the other rules imply it, or no example tests it. Add an example only if the "
                             "text requires the constraint, on an input where only it decides: " + TESTS_A_CONSTRAINT
                             + "\n" + "\n".join(f"- `{c}`" for c in untested))
                if pairs := self.told_apart(untested):
                    found.append("An input you ran tells a constraint apart: if the text rejects it, it is an "
                                 "example (sat: false), so that the constraint is tested:\n"
                                 + self._told_apart_text(pairs))
            if missing := spec.untagged(self.node):
                found.append("No rule is tagged with " + ", ".join(missing) + " of the requirements: tag the rules "
                             "that say each (`% R2: ...`), or write the ones missing; done is refused until then.")
            if cuts := mutants.pruning_cached(self.node):
                found.append("The examples pass also without these constraints, but each cuts the search (the other "
                             "rules imply it on the examples; it prunes what the solver tries): keep them, no example "
                             "is needed:\n" + "\n".join(f"- `{c}` ({how})" for c, how in cuts.items()))
            found.append("The node passes all its examples: call done, unless something above needs an example "
                         "(done closes the to-do list and the plan: no need to update them first).")
            return found + skills.pushed(seen, self.skills_given)
        if text := context.blame_text(self.node):
            found.append(text)
        if text := context.stuck_text(self.node):
            seen.add(skills.STUCK)
            found.append(text)
        if context.failing_only_own(self.node):
            found.append(f"It fails only examples you wrote, and passes every example "
                         f"{state.trusted_words(self.node)}: if those examples are wrong by the text, correct them "
                         "(add_examples, same names), or call done to keep them as disputed.")
        return found + skills.pushed(seen, self.skills_given)

    def add_examples(self, examples: list | None = None, reason: str = "") -> str:
        given = [dict(e, name=example_name(e.get("name", ""))) for e in examples or [] if isinstance(e, dict)]
        if not given:
            return "No examples given."
        self.runs = 0
        big = ex.too_big(given) + (ex.by_hand(given) if self.node.parent is not None else [])
        given = [e for e in given if not any(b.startswith(f"example {e['name']}:") for b in big)]
        solved_before = checks.status(self.node) == "solved"
        lines = [f"- {p}" for p in big + ex.problems(given, self.node.inputs, self.node.outputs)]
        written = ex.write(self.node, given)
        lines += ex.kept(self.node, given)  # after writing: those whose stored text is not the one given
        names = [str(e.get("name", "")) for e in given]
        self.written += [n for n in names if n not in self.written
                         and (self.node.path / EXAMPLES / f"{n}.in.lp").exists() and not ex.problems(
                             [e for e in given if str(e.get("name", "")) == n])]
        if written:
            self.node.log(f"## New examples ({written})\n{str(reason).strip()}")
        lines.insert(0, f"{written} of {len(given) + len(big)} written.")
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
        if written and (said := self._tests_now([n for n in names if n in self.written])):
            lines.append(said)
        return "\n".join(lines)

    def _tests_now(self, names: list[str]) -> str:
        """Whether the examples just written test the constraints the session was told no example tests: those
        still untested are named, with what an example that tests one looks like."""
        told = self.untested_told
        if not told or not names or not tree.solved(self.node):
            return ""
        now = mutants.untested_cached(self.node)
        still = [c for c in told if c in now]
        tested = [c for c in told if c not in now]
        self.untested_told = still
        said = []
        if tested:
            said.append("Tested now (the solution without it fails an example): "
                        + ", ".join(f"`{c}`" for c in tested) + ".")
        if still:
            said.append(f"{', '.join(names)} pass{'es' if len(names) == 1 else ''} also without "
                        + ("it" if len(still) == 1 else "each of these") + ", so no example tests "
                        + ("it" if len(still) == 1 else "them") + " yet: " + TESTS_A_CONSTRAINT
                        + "\n" + "\n".join(f"- `{c}`" for c in still))
        return "\n".join(said)

    def specify(self, vocabulary: list | None = None, requirements: list | None = None, objective: str = "",
                readings: list | None = None) -> str:
        if self.node.parent is not None:
            return "Not written: only the root is specified; a subproblem's problem.md is its specification."
        terms, wrong = arguments.validate(arguments.Term, vocabulary or [], "predicate")
        found, wrong_r = arguments.validate(arguments.Requirement, requirements or [], "requirement")
        if wrong or wrong_r:
            return "Not written: fix these, and call specify again.\n" + "\n".join(f"- {p}" for p in wrong + wrong_r)
        text, problems = spec.write(self.node, terms, found, str(objective or ""),
                                    [str(r) for r in readings or []])
        if problems:
            return "Not written: fix these, and call specify again.\n" + "\n".join(f"- {p}" for p in problems)
        self.node.log(f"## Specification ({len(found)} requirements)")
        return (f"Written to {Path(spec.FILE).name}:\n\n{text}\n"
                + "Tag the rules that say each requirement with its id, in a comment (`% R1: ...`).")

    def _coverage(self, parts: list[dict], complete: bool) -> list[str]:
        """What is wrong with the requirements the parts cover, when the node has some: an unknown id, a part that
        covers none, and (complete) a requirement in no part."""
        wanted = spec.requirements(self.node)
        if not wanted:
            return []
        found = []
        for p in parts:
            ids = spec.ids(p.get("covers"))
            p["covers"] = ids
            for r in [r for r in ids if r not in wanted]:
                there = spec.owner(self.node, r)
                found.append(f"{p['name']}: covers {r}, which is no requirement of this node (its requirements: "
                             f"{', '.join(wanted)})" + (
                                 f"; {there.template_name} says {r} already: it is not this node's work, and when "
                                 f"this node needs it, it applies __apply_template__(\"{there.template_name}\", ...)"
                                 f" (reshaping its data first)" if there is not None else ""))
            if not ids and not p.get("input"):  # a subproblem may be a helper of the part that applies it: in
                # nono, the parts of a check of runs all claimed the root's requirements, and took them literally
                found.append(f"{p['name']}: it covers no requirement: say which ones it says (covers), or make it a "
                             f"few rules of the part that needs it")
        if complete:
            covered = {r for p in parts for r in p["covers"]}
            if missing := [r for r in wanted if r not in covered]:
                found.append(f"in no part: {', '.join(f'{r} ({wanted[r]})' for r in missing)}")
        return found

    def decompose(self, subproblems: list | None = None, code: str = "", reason: str = "",
                  split_program: bool = False) -> str:
        return asyncio.run(self.adecompose(subproblems, code, reason, split_program))

    async def adecompose(self, subproblems: list | None = None, code: str = "", reason: str = "",
                         split_program: bool = False) -> str:
        node = self.node
        if not self.can_split:
            return "This node cannot be split (too deep, or decomposition is off): write its program."
        if not self.may_split:
            return ("Not split: a subproblem is written as one program first. Write it; split it only when changes "
                    "of it keep failing.")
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
        redefined, applied_now = self._redefined(given)
        problems += [f"{name}: it exists, with another interface, and this node's program (its solution or "
                     f"draft) applies it: remove those calls first (or give the new one another name)"
                     for name in applied_now]
        existing -= redefined | applied_now
        self.redefining = redefined
        problems += [f"{sub['name']}: no input: say the predicates it reads (name/arity), in its own terms; this "
                     f"node maps its own onto them" for sub in given if not sub["input"]]
        shared_early = splits.from_parent(node, answer)
        for sub in given if meanings_required() else []:  # the arguments of a predicate nothing describes: two
            # sessions may read them otherwise (in ball_sort, one subproblem read at(B,P,C,Day), another at(S,B,P,C))
            if unsaid := splits.unsaid(node, sub, shared_early.get(sub["name"], {})):
                problems.append(
                    f"{sub['name']}: {'; '.join(unsaid)}. Give meanings: for each predicate of its input and output, "
                    f"its atom with its arguments in order and what each is (\"lent(D,B,R): on day D, book B is "
                    f"lent to reader R\"). Its session reads only its own text: what it is not told it guesses, and "
                    f"this node's program, or another subproblem, may read the arguments otherwise")
        sound = [sub for sub in given if not any(p.startswith(f"{sub['name']}:") and ": example " not in p
                                                 for p in problems)]
        problems += self._same_interfaces(sound)
        problems += [p for p in self._coverage(given, complete=False) if ": it covers no requirement" not in p]

        def own(name: str) -> list[str]:  # the problems of a subproblem itself, not of one of its examples
            return [p for p in problems if p.startswith(f"{name}:") and not p.startswith(f"{name}: example ")]

        code_wrong = [p for p in problems if p.startswith("code:")]
        if not extract and given and code_required() and (code_wrong or not answer["code"].strip()):
            # the subproblems are tied to how this node uses them: their text shows the program, their examples
            # are derived through it (in ball_sort, sessions that wrote the parts first read the step of a move
            # otherwise than the program that applied them later)
            return ("Nothing written: give code, this node's program applying every subproblem with the mapping it "
                    "will use, and the rules that connect them; each subproblem's session reads it, and its "
                    "examples are taken from this node's through it.\n" + "\n".join(
                        f"- {p}" for p in (code_wrong or ["code: missing"]) + wrong
                        + [p for sub in given for p in own(sub["name"])]))
        rejected = wrong + [p for sub in given if sub["name"] not in existing for p in own(sub["name"])]
        writable = [sub for sub in given if sub["name"] not in existing and not own(sub["name"])]
        if extract and (rejected or code_wrong):  # the parts stand in for the program only together
            return "Nothing written: fix these, and call decompose again with all of it.\n" + "\n".join(
                f"- {p}" for p in rejected + code_wrong)
        if not writable and not any(sub["name"] in existing for sub in given):
            return "Nothing written: fix these, and call decompose again.\n" + "\n".join(
                f"- {p}" for p in rejected + code_wrong)
        lines = [f"Not written: {p}" for p in rejected] + [f"Left out: {p}" for p in problems if ": example " in p]
        for name in sorted(redefined & {sub["name"] for sub in writable}):
            # in nono, compute_runs had a wrong interface and its parent could not change it
            old = Node(node.path / SUB / name)
            node.log(f"## Redefined {old.template_name}\nIt was: input {', '.join(old.inputs) or '-'}; output "
                     f"{', '.join(old.outputs) or '-'}. {' '.join(old.description.split())[:300]}")
            shutil.rmtree(old.path)
            state.update(node, lambda s: (s.counterexamples.pop(name, None),
                                          setattr(s, "unused", [u for u in s.unused if u != name])))
            lines.append(f"{name}: redefined (its old folder removed: its examples were for the old interface)")
        shared = splits.from_parent(node, answer)
        children = []
        for sub in given:
            if sub["name"] in existing:
                lines.append(f"{sub['name']}: exists already, kept as it is")
                continue
            if sub not in writable:
                continue
            steps = [" ".join(str(x).split()) for x in sub.get("steps") or [] if str(x).strip()]
            text = (sub["description"].strip()
                    + ("\n\n## Its steps, as the parent sees them (refine them as you need)\n\n"
                       + "\n".join(f"- {x}" for x in steps) if steps else "")
                    + spec.section(node, sub.get("covers") or [])
                    + splits.parent_format(node, shared.get(sub["name"], {}), splits.meanings_section(sub))
                    + (splits.applied_section(node, sub["name"], answer["code"]) if code_required() else ""))
            child = init(node.path / SUB / sub["name"], sub["title"].strip() or sub["name"], sub["input"],
                         sub["output"], text)
            if str(sub.get("brief") or "").strip():
                child.place(BRIEF).write_text(str(sub["brief"]).strip() + "\n")
            mine = [e for e in sub["examples"] if isinstance(e, dict)]
            big = [] if extract else ex.too_big(mine) + ex.by_hand(mine)  # split_program's: the parent's, as they are
            written = ex.write(child, [e for e in mine if not splits.bad_example(sub["name"], e, problems)
                                       and not any(b.startswith(f"example {e.get('name', '')}:") for b in big)])
            children.append(child)
            line = f"{child.template_name}: written, with {written} examples" + (
                "" if written else " (its session writes them first)") + "".join(f"\n  left out: {b}" for b in big)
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
        self.planned = True  # a split made is the node's plan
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
        if children and answer["code"].strip() and not code_wrong and not rejected:
            lines += ex.write_derived(node, answer["code"])  # before their sessions: they count first there
        wanted = spec.requirements(node)
        kept = [r for r in wanted if r not in {i for sub in sound for i in spec.ids(sub.get("covers"))}
                and spec.owner(node, r) is None]
        if kept:
            lines.append("This node's own program says what no subproblem covers: " + "; ".join(
                f"{r} ({wanted[r]})" for r in kept) + ". Tag its rules with them.")
        solved = await self._solve_all(children)
        standing = self._standing()
        if (answer["code"].strip() and not code_wrong and not rejected and children
                and standing.startswith("This node's program now passes")):
            outcomes = checks.check_all(self.node)
            is_solution = (self.node.solution or "").strip() == (self.draft or "").strip()
            if is_solution and outcomes and all(o.ok for o in outcomes):  # nothing left: said, not checked again
                standing += ("\nThe draft is the code given here, applying the subproblems (read shows it), and it is "
                             "the solution: nothing is left to write or check. Call done.")
        return "\n".join(lines + solved + [standing])

    async def adelegate(self, block: str = "", name: str = "", description: str = "", why: str = "") -> str:
        node = self.node
        if not self.can_split or self.run_child is None:
            return "Not delegated: this node cannot have subproblems (too deep, or decomposition is off)."
        name = str(name).strip()
        if not delegating.NAME.match(name):
            return f"Not delegated: {name!r} is no name: lowercase letters, digits and _, starting with a letter."
        if (node.path / SUB / name).exists():
            return f"Not delegated: a subproblem {name} exists already: choose another name."
        if not str(description).strip():
            return "Not delegated: say what the block must compute or reject (description): it is its text."
        found, problems = delegating.interface(node, self.draft, str(block))
        if found is None:
            return "Not delegated: " + "; ".join(problems) + "."
        outcomes = checks.check_all(node, code=self.draft)
        if run_errors(node, self.draft, outcomes):
            return "Not delegated: the draft does not run: fix it first (its results come with write and edit)."
        failing = [o for o in outcomes if not o.ok]
        child = init(node.path / SUB / name, name, found.inputs, found.outputs,
                     delegating.text(str(description), found, node, failing, str(why)))
        written = ex.write(child, delegating.regressions(node, self.draft, found, outcomes))
        attempts.record(child, found.code, "extract", reason=f"the block delegated by {node.template_name}",
                        model=self.model, conversation=f"../../{self.conversation}")
        node.log(f"## Delegated a block to {child.template_name}\ninput {', '.join(found.inputs) or '-'}; output "
                 f"{', '.join(found.outputs) or '-'}. {' '.join(str(why).split())[:300]}")
        self.created.append(child)
        note = ("Delegated by the parent: start from the rules you have (your first attempt). The parent_* examples "
                "pass and must keep passing; write examples of what the rules get wrong (the text says where the "
                "parent fails), then fix them.")
        self.delegated[name] = (found, asyncio.ensure_future(self._solve(child, note, alone=False)))
        return (f"Delegated to {child.template_name}: input {', '.join(found.inputs) or '-'}; output "
                f"{', '.join(found.outputs) or '-'}"
                + (f"; private {', '.join(found.private)}" if found.private else "")
                + f"; {written} regression examples (from the examples the draft passes). Its session runs beside "
                "this one: go on with the other parts, and leave the block as it is in the draft. When it ends, "
                "tiger tries its call in place of the block and says so here.")

    def _landed(self, name: str) -> str:
        """What a delegated block's subagent came to, and its call in place of the block when the draft does as
        well with it."""
        block, task = self.delegated.pop(name)
        child = Node(self.node.path / SUB / name)
        try:
            outcome = str(task.result())
        except Exception as e:  # the subagent's session failed: the block stays
            outcome = f"{child.template_name}: its session failed ({e})"
        call = delegating.call(name, self.node)
        if child.solution is None:
            return f"{outcome}\nIt has no solution: the block stays in the draft."
        new, before, after = delegating.swap(self.node, self.draft, block, name)
        if before < 0:
            return (f"{outcome}\nThe block is no longer in the draft as it was: to use the subproblem, put `{call}` "
                    f"in place of its rules yourself.")
        if new is None:
            return (f"{outcome}\nWith `{call}` in place of the block, the draft passes {after} examples, {before} "
                    f"with the block: the block stays.")
        self._set_draft(new)
        self.node.log(f"## {child.template_name} in place of its block\n{after} examples pass ({before} before)")
        return (f"{outcome}\nIts call, `{call}`, is in the draft in place of the block: {after} examples pass "
                f"({before} with the block).\n" + self.results(record=True))

    async def settle(self) -> list[str]:
        """The subagents of delegated blocks, waited for (the session is over), and what came of them."""
        if not self.delegated:
            return []
        await asyncio.gather(*(task for _, task in self.delegated.values()), return_exceptions=True)
        return [self._landed(name) for name in list(self.delegated)]

    def cancel_delegated(self) -> None:
        for _, task in self.delegated.values():
            task.cancel()
        self.delegated.clear()

    def _redefined(self, given: list[dict]) -> tuple[set, set]:
        """The subproblems given under the name of an existing one with another interface: those this node's program
        does not apply (redefined), and those it does (refused). The same interface keeps the existing one."""
        node = self.node
        calls = set(templates.CALLED.findall((node.solution or "") + "\n" + (self.draft or "")))
        redefined, applied = set(), set()
        for sub in given:
            old = next((c for c in node.children if c.path.name == sub["name"]), None)
            if old is None:
                continue
            same = (sorted(map(str, old.inputs)) == sorted(map(str, sub["input"]))
                    and sorted(map(str, old.outputs)) == sorted(map(str, sub["output"])))
            if not same:
                (applied if old.template_name in calls else redefined).add(sub["name"])
        return redefined, applied

    def _same_interfaces(self, given: list[dict]) -> list[str]:
        """The subproblems of a split that say again what another one says: one with the interface of another of
        the split, or of a solved subproblem below this node (the templates it can apply). With an output, the same
        interface is enough (one subproblem, applied twice with different mappings, does it; or apply the one there
        is); a check (no output) only when the texts are alike too, as two different checks may read the same
        input (connected, acyclic). Two of the split with alike texts on interfaces of the same shape (the same
        arities, some predicates renamed: row_clue, col_clue) are the same logic on other data: one subproblem. The interface of this node or of an ancestor is allowed: a general problem that the node
        specializes with rules of its own (a node that is only the call is refused, _wrapper)."""
        def key(inputs, outputs) -> tuple:
            return frozenset(map(str, inputs)), frozenset(map(str, outputs))

        def same(k, text: str, other_text: str) -> bool:
            return bool(k[1]) or alike(text, other_text)
        found, seen = [], []  # (key, name, text) of the split's subproblems so far
        existing = {c.path.name for c in self.node.children}
        ancestors, up = [], self.node
        while up is not None:
            ancestors.append(up)
            up = up.parent
        # what this node can apply instead: its own subproblems (a node applies only the templates below it, each
        # solved before the node is); a node elsewhere in the tree cannot be pointed to
        others = [n for n in self.node.descendants() if n not in ancestors
                  and not any(n.path.is_relative_to(self.node.path / SUB / r) for r in self.redefining)]

        def shape(inputs, outputs) -> tuple:
            def arities(ps):
                return tuple(sorted(str(p).rsplit("/", 1)[-1] for p in ps))
            return arities(inputs), arities(outputs)
        for sub in given:
            if sub["name"] in existing:
                continue
            k, text = key(sub["input"], sub["output"]), sub["description"]
            twin = next((name for k2, name, t in seen if k2 == k and same(k, text, t)), None)
            renamed = None if twin else next(
                ((name, sorted((set(k[0]) | set(k[1])) ^ (set(k2[0]) | set(k2[1]))))
                 for k2, name, t in seen if k2 != k and shape(*k2) == shape(*k) and alike(text, t)), None)
            other = next((n for n in others if key(n.inputs, n.outputs) == k and same(k, text, n.description)), None)
            alike_other = None if other is not None else next(
                (n for n in others if alike(text, n.description.split("\n## ")[0])), None)
            if twin:
                found.append(f"{sub['name']}: it says what {twin} says, on the same interface: make one subproblem, "
                             f"in predicates of its own and in the shape that concern needs (a proper colouring of "
                             f"one day reads colour(X,C)), and apply it twice; this node derives the shape each "
                             f"application reads (monday(X,C) :- paint(X,1,C).) and maps it. If they differ, say how.")
            elif renamed is not None:
                found.append(f"{sub['name']}: it says what {renamed[0]} says, on data of the same shape (only "
                             f"{', '.join(renamed[1])} differ): the same logic twice is one subproblem, in predicates "
                             f"of its own (a line, a group, an item), applied twice by this node with different "
                             f"mappings, deriving the shape each application reads (by_day(X,C) :- paint(X,1,C).).")
            elif other is not None:
                found.append(f"{sub['name']}: it has the interface of {other.template_name}, a subproblem already: if "
                             f"it says the same thing, apply it (__apply_template__(\"{other.template_name}\", "
                             f"...)) instead; if not, give {sub['name']} the interface it needs. {FIX_IT}")
            elif alike_other is not None:
                found.append(f"{sub['name']}: it says what {alike_other.template_name} says already (its interface: "
                             f"{context.interface(alike_other)}): apply that one, __apply_template__("
                             f"\"{alike_other.template_name}\", ...), deriving first the predicates it reads in its "
                             f"shape; do not solve it again. {FIX_IT}")
            seen.append((k, sub["name"], text))
        return found

    def subproblem(self, name: str = "", note: str = "") -> str:
        return asyncio.run(self.asubproblem(name, note))

    async def asubproblem(self, name: str = "", note: str = "") -> str:
        child = next((c for c in self.node.children if c.path.name == str(name).strip()), None)
        if child is None:
            return (f"There is no subproblem {name!r}: they are "
                    f"{', '.join(c.path.name for c in self.node.children) or '(none)'}.")
        written = [line for line in ex.write_counterexamples(self.node) if line.startswith(child.template_name)]
        code = self.draft if self.draft.strip() else (self.node.solution or "")
        written += [line for line in ex.write_derived(self.node, code) if line.startswith(child.template_name)]
        files = _files_of(child)
        shown = (f"Its interface: {', '.join(child.inputs) or '-'} -> {', '.join(child.outputs) or '-'}\n"
                 f"Its program:\n{child.solution or ''}")
        if not written and tree.solved(child) and self.solved_seen.get(child.path.name) == files \
                and not str(note).strip():
            # in nono, the root called compute_domains 7 times ("show the solution"): 7 sessions of 1 turn, done.
            # A note is always run: in the next nono run, a refused note asked compute_runs to drop a check
            return (f"Not run: {child.template_name} is solved and nothing changed since its last session (no "
                    f"example, no counterexample, no note): a session would say done again. If this node fails, the "
                    f"failure is in this node's rules or in how it applies {child.path.name} (the mapping, the data "
                    f"it passes). If {child.path.name} is wrong, call subproblem with a note that says what is "
                    f"wrong, with a case: an input in its terms and what it must give.\n" + shown)
        said = await self._solve(child, str(note))
        if tree.solved(child):
            after = _files_of(child)
            self.solved_seen[child.path.name] = after
            if after == files:  # nothing changed: what the parent may have asked to look at
                said += f"\n{child.template_name} is as it was. " + shown
        return head_of(written) + said + "\n" + self._standing()

    async def _solve(self, child: Node, note: str, alone: bool = True) -> str:
        if self.run_child is None:
            return f"{child.template_name}: to be solved in a session of its own."
        said = self.run_child(child, note) if alone else self.run_child(child, note, alone=False)
        return await said if inspect.isawaitable(said) else said

    async def _solve_all(self, children: list[Node]) -> list[str]:
        """A session on each new subproblem, as Claude Code runs subagents: up to subagents at once (each then with
        its own display, shown when it ends), in their order otherwise; their outcomes in the order given."""
        if self.subagents <= 1 or len(children) <= 1 or self.run_child is None:
            return [await self._solve(child, "") for child in children]
        limit = asyncio.Semaphore(self.subagents)

        async def one(child: Node) -> str:
            async with limit:
                return await self._solve(child, "", alone=False)
        return list(await asyncio.gather(*(one(c) for c in children)))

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

    def interface(self, input: list | None = None, reason: str = "", meanings: list | None = None) -> str:
        """A subproblem's input, extended: what it needs from outside is an input, never defined here; what each
        new predicate holds is written in its text, for the parent that maps it."""
        node = self.node
        if node.parent is None:
            return "Not changed: the root's interface is the human's (ask, if it is wrong)."
        given = [str(s).strip() for s in (input if isinstance(input, list) else [input] if input else [])]
        wrong = [s for s in given if not re.fullmatch(r"[a-z][A-Za-z0-9_]*/\d+", s)]
        if not given or wrong:
            return ("Not changed: give the predicates as name/arity (edge/2)"
                    + (f"; not so: {', '.join(wrong)}" if wrong else "") + ".")
        names = {asp.signature(s)[0] for s in node.outputs}
        clash = [s for s in given if asp.signature(s)[0] in names]
        if clash:
            return f"Not changed: {', '.join(clash)} {'is an output' if len(clash) == 1 else 'are outputs'} of this node."
        new = [s for s in given if s not in node.inputs]
        if not new:
            return f"Nothing to change: the input is {', '.join(node.inputs)} already."
        told = splits.given_meanings({"input": new, "meanings": meanings if isinstance(meanings, list) else
                                      [meanings] if meanings else []})
        if meanings_required() and (unsaid := [p for s in new
                                               if (p := splits.meaning_problem(s, told.get(s, "")))]):
            return (f"Not changed: {'; '.join(unsaid)}. Give meanings: for each new predicate, its atom with its "
                    f"arguments in order and what each is (\"lent(D,B,R): on day D, book B is lent to reader R\"): "
                    f"the parent gives its facts in that order.")
        parent = node.parent
        theirs = {asp.signature(s)[0] for s in [*parent.inputs, *parent.outputs]}
        above, up = {}, parent
        while (up := up.parent) is not None:
            for s in [*up.inputs, *up.outputs]:
                above.setdefault(asp.signature(s)[0], up.template_name)
        foreign = [s for s in new if asp.signature(s)[0] in above and asp.signature(s)[0] not in theirs]
        if foreign:
            # in nono, verify_runs/compute_runs added the root's row_clue/3 and col_clue/3, which verify_runs
            # (input line/1, pos/1, clue/3, filled_in_line/2) does not have: the requirements were in the root's words
            return (f"Not changed: {', '.join(foreign)} {'is a predicate' if len(foreign) == 1 else 'are predicates'} "
                    f"of {above[asp.signature(foreign[0])[0]]}, above the node that applies this one "
                    f"({parent.template_name}: input {', '.join(parent.inputs) or '-'}; output "
                    f"{', '.join(parent.outputs) or '-'}), which cannot pass {'it' if len(foreign) == 1 else 'them'}. "
                    f"The requirements are in the words of the whole problem: here they hold of this node's own "
                    f"predicates. Read what you need from your input; add an input only for data your parent has.")
        set_interface(node, node.inputs + new, node.outputs)
        lines = splits.meanings_section({"input": new, "meanings": list(told.values())})
        splits.add_meanings(node, lines)
        self.node = Node(node.path)  # the problem.md read again
        # the parent's counterexamples were its input projected on the old interface: without the new inputs, and
        # what they expect may be wrong now (in nono, max_run_row(R,0) everywhere, the clues left out); blame
        # writes them again if the parent still needs them
        stale = state.load(node.parent).counterexamples.get(node.path.name, [])
        for name in stale:
            for suffix in (".in.lp", ".expect.yaml"):
                (node.path / EXAMPLES / f"{name}{suffix}").unlink(missing_ok=True)
        if stale:
            state.update(node.parent, lambda s: s.counterexamples.pop(node.path.name, None))
        why = " ".join(str(reason).split())
        note = f"## Interface: input + {', '.join(new)} (by the session on it)\n{why}"
        if stale:
            note += f"\nRemoved the parent's counterexamples, made on the old interface: {', '.join(stale)}"
        self.node.log(note)
        node.parent.log(f"## Interface of {self.node.template_name}: input + {', '.join(new)}\n{why}\n{lines}\nMap "
                        f"{'it' if len(new) == 1 else 'them'} where this node applies it.")
        removed = (f" The parent's counterexamples were made on the old interface, without "
                   f"{'it' if len(new) == 1 else 'them'}: removed ({', '.join(stale)})." if stale else "")
        return (f"The input is now {', '.join(self.node.inputs)}. Add examples that give facts of "
                f"{', '.join(new)} (the node is not solved until one does), and check the examples you have: they "
                f"were written without {'it' if len(new) == 1 else 'them'}. The parent maps "
                f"{'it' if len(new) == 1 else 'them'} when it applies this node. Remove any rule that defined "
                f"{'it' if len(new) == 1 else 'them'} here.{removed}")

    # ------------------------------------------------------------ ending
    def ask(self, blocker: str = "other", question: str = "", evidence: str = "") -> str:
        question = " ".join(str(question).split())
        if not question:
            return "Say the question."
        node = self.node
        named = [e.name for e in node.examples if re.search(rf"\b{re.escape(e.name)}\b", f"{question} {evidence}")]
        mine = set(state.model_written(node))
        if blocker == "example" and named and all(n in mine for n in named):
            return (f"Not asked: {', '.join(named)} {'is an example' if len(named) == 1 else 'are examples'} that "
                    f"this node's sessions wrote, not the human's: decide by the text yourself. Settle what it "
                    f"should be with a scratch encoding of the text, run alone on its input (run, draft false), then "
                    f"correct it (add_examples, same name) or the program, and go on.")
        asked = [s for s in node.inputs + node.outputs  # a predicate of its interface named in the question
                 if re.search(rf"\b{re.escape(asp.signature(s)[0])}\b\s*(/|\(|`)", f"{question} {evidence}")]
        if asked and node.parent is not None and blocker in ("interface", "other", "text"):
            said = splits.meanings(node)
            known = [f"- {s}: {said[s]}" for s in asked if said[s]]
            unknown = [s for s in asked if not said[s]]
            return ("Not asked: what this node's predicates hold is for its text and its parent, not a human."
                    + ("\nIts text says:\n" + "\n".join(known) if known else "")
                    + (f"\nNothing says what {', '.join(unknown)} {'holds' if len(unknown) == 1 else 'hold'}: choose "
                       f"the order of the arguments (the one its examples use, if they give facts of it), keep to it, "
                       f"and say it in the report of done ({asp.signature(unknown[0])[0]}(...): what each argument is): "
                       f"the parent reads the report before it applies this node." if unknown else ""))
        if blocker == "interface" and node.parent is not None:
            return ("Not asked: this node's input may be extended by this session: call interface with the "
                    "predicates it needs (name/arity). An output that is wrong, or one to remove, is the parent's: "
                    "say it in the report of done.")
        below = [n for c in node.children for n in tree.all_waiting(c)]
        if below:  # one question per problem: the human sees that one, and its answer goes there
            return (f"Not asked: {below[0].template_name} asks a human already, and the human sees that question "
                    f"(its answer goes to it). Do not ask about it again: go on with what this node can do, or end the "
                    f"session (done when it passes; else stop here) and it is taken up when the answer comes.")
        node.place(QUESTION).write_text(
            f"# A question on {node.template_name}\n\nWhat blocks it: {blocker}\n\n{question}\n\n## Evidence\n\n"
            f"{str(evidence).strip()}\n\n## To answer\n\nChange the text (problem.md) or the examples, or run `tiger "
            f"solve --hint \"...\"` with the answer, or delete this file.\n")
        node.log(f"## Question for a human ({blocker})\n{question}")
        if self.human is not None:  # someone at the terminal: the answer comes back now, the session goes on
            said = self.human(node, (node.path / QUESTION).read_text().split("## To answer")[0].strip())
            if said and said.strip():
                by = getattr(said, "by", "") or self.answerer  # a proposal the human accepted says so
                tree.answered(node, f"by {by}: {said.strip()}", said, by=by)
                return (f"{by[0].upper() + by[1:]} answers: {said.strip()}\nAct on it: correct what it concerns (an example, your "
                        f"reading of the text), then go on. If the answer changes how the text reads for every node, "
                        f"remember it.")
        self.ended = "ask"
        return "Asked: the node waits for a human."

    def _facts(self) -> None:
        """What tiger knows of the node as it is done, written by tiger, not by the model: in the log, and after the
        model's report (report.md), which the parent reads. The model's report may say otherwise (in nono, that two
        constraints no example tests were "necessary")."""
        node = self.node
        facts = []
        if untested := mutants.untested_cached(node):
            facts.append("Constraints no example tests (the other rules imply them, or no example checks them): "
                         + "; ".join(f"`{c}`" for c in untested))
        if cuts := mutants.pruning_cached(node):
            facts.append("Constraints implied on the examples that cut the search (kept for speed): "
                         + "; ".join(f"`{c}` ({how})" for c, how in cuts.items()))
        if disputed := state.load(node).disputed:
            facts.append("Examples the model wrote and kept against the solution, which fails them: "
                         + ", ".join(disputed))
        if aside := [c.path.name for c in node.children if state.unused(c)]:
            facts.append("Subproblems set aside (no program applies them): " + ", ".join(aside))
        if not facts:
            return
        text = "## What tiger checked\n\n" + "\n".join(f"- {f}" for f in facts)
        node.log(text)
        if node.parent is not None:
            file = node.path / REPORT
            mine = file.read_text().split("## What tiger checked")[0].rstrip() if file.exists() else ""
            file.write_text((mine + "\n\n" if mine else "") + text + "\n")

    def _set_aside(self) -> str:
        """The subproblems the solution does not apply, set aside now (tree.set_aside), as done says them."""
        new = tree.set_aside(self.node)
        if not new:
            return ""
        return (f" Set aside, as no program applies {'it' if len(new) == 1 else 'them'}: {', '.join(new)} (kept in "
                f"sub/, not solved further, not offered as templates).")

    def compare(self, encoding: str = "", generator: str = "") -> str:
        node = self.node
        if not node.inputs:
            return "Not compared: this node has no input, so there are no inputs to generate."
        if not self.draft.strip():
            return "The draft is empty: write it first."
        kept = comparing.saved(node) or ("", "")
        encoding = clean_code(str(encoding)) if str(encoding or "").strip() else kept[0]
        generator = clean_code(str(generator)) if str(generator or "").strip() else kept[1]
        if not encoding.strip() or not generator.strip():
            return ("Not compared: give " + " and ".join(w for w, v in (("the encoding", encoding),
                                                                       ("the generator", generator)) if not v.strip())
                    + " (none is kept yet).")
        comparing.save(node, encoding, generator)
        result = comparing.compare(node, self.draft, encoding, generator)
        node.log(f"## Compared with an independent encoding\n{result.text()}")
        if result.differences:
            return (result.text() + "\nDecide each by the text (run it, to see why): the draft wrong, fix it and add "
                    "the input as an example (add_examples); the encoding wrong, fix it and compare again.")
        return result.text()

    def _reviewed(self) -> str:
        """Why done is refused by the review of the whole tree (once a session, at the root): the inputs the reviewer
        proposed that the solution disagrees with, by the reviewer's reading of the text."""
        if self.reviewer is None or self.reviewed or self.node.parent is not None or not self.node.children:
            return ""  # the reviewer looks where parts meet: a program of one node has none (compare checks it)
        self.reviewed = True
        answer = self.reviewer(self.node)
        found = review.cases(answer or "")
        said = review.disagreements(self.node, found)
        self.node.log(f"## Review of the whole tree\n{len(found)} inputs proposed, the solution disagrees with "
                      f"{len(said)}" + ("".join(f"\n{s}" for s in said)))
        if not said:
            return ""
        return ("Not done: a reviewer who saw the whole tree (every part's text, interface and program, not your "
                "work) proposed inputs where the solution disagrees with its reading of the text:\n" + "\n".join(said)
                + "\nDecide each by the text (the reviewer may misread it): where the solution is wrong, add the input "
                "as an example (add_examples) and fix the part it points at (subproblem, with a note, for a part "
                "of a subproblem); where the reviewer is wrong, call done again.")

    def _not_compared(self) -> str:
        """Why done is refused by the comparison with an independent encoding: none kept (asked once), or one that
        disagrees with the solution (once for each program, encoding and generator)."""
        node = self.node
        if not compare_from_env() or not node.inputs or node.solution is None:
            return ""
        kept = comparing.saved(node)
        if kept is None:
            if self.compare_asked:
                return ""
            self.compare_asked = True
            return ("Not done: compare the solution with an independent encoding first (compare): examples test the "
                    "inputs someone thought of; the generated inputs test the others. Then call done again. When an "
                    "independent encoding would be as long as the program (a process simulated step by step), call "
                    "done again now.")
        key = (node.solution, *kept)
        if key in self.compared:
            return ""
        result = comparing.compare(node, node.solution, *kept)
        if not result.differences and not result.contested:
            return ""
        self.compared.add(key)
        node.log(f"## Compared with an independent encoding, at done\n{result.text()}")
        return ("Not done: the solution and the encoding kept (oracle/) differ.\n" + result.text() + "\nDecide each "
                "by the text: the solution wrong, fix it and add the input as an example; the encoding wrong, fix it "
                "(compare). Then call done again.")

    def done(self, reason: str = "", report: str = "") -> str:
        node = self.node
        if str(report).strip() and node.parent is not None:
            node.place(REPORT).write_text(str(report).strip() + "\n")  # kept for later sessions of the parent
        if self.task == "examples":
            self.ended = "done"
            return "Done."
        if self.task == "decompose" and not self.created:  # the split asked for, not one made before
            return "Not done: this session decomposes the node: call decompose first."
        if self.unsubmitted and node.examples:
            self._record(checks.check_all(node, code=self.draft), reason=str(reason).strip())
        now = attempts.sync(node)
        if tree.solved(node) and (missing := spec.untagged(node)):
            wanted = spec.requirements(node)
            return ("Not done: no rule says " + "; ".join(f"{r} ({wanted[r]})" for r in missing) + ". Tag the rules "
                    "that say each requirement with its id, in a comment (`% R2: ...`); a requirement no rule says "
                    "is missing from the program: write it, and an example that tests it.")
        if tree.solved(node) and not self.apart_refused and (pairs := self.told_apart(mutants.untested_cached(node))):
            self.apart_refused = True  # once: the model may know that the text accepts those inputs
            return ("Not done: no example tests these constraints, and an input you ran tells each apart:\n"
                    + self._told_apart_text(pairs) + "\nAdd it as an example (add_examples, sat: false) if the text "
                    "rejects it; if the text accepts it, the constraint is wrong: remove it. Then call done again.")
        if tree.solved(node) and self.task == "solve" and self.slow and not self.slow_refused:
            self.slow_refused = True  # once: the instances scored may be no larger than the examples
            return (f"Not done: the solution is too slow for larger instances. {self.slow[len(checks.SLOW):].strip()}"
                    f"\nCall done again to finish with it as it is.")
        if tree.solved(node) and self.task == "solve" and (refused := self._not_compared() or self._reviewed()):
            return refused
        if tree.solved(node):
            if now is not None and mutants.untested_cached(node):  # its untested constraints were seen: reviewed
                state.update(node, lambda s: setattr(s, "reviewed", sorted(set(s.reviewed) | {now.number})))
            self.ended = "done"
            self._plan_todo(passing=False, ended=True)
            said = "Done." + self._set_aside()
            self._facts()
            return said
        if now is not None and (failing := context.failing_only_own(node)):
            state.update(node, lambda s: (setattr(s, "disputed", sorted(set(s.disputed) | failing)),
                                          setattr(s, "accepted", now.number)))
            node.log(f"## Accepted attempt {now.number}, against the examples the model kept "
                     f"({', '.join(sorted(failing))})\n{str(reason).strip()}")
            self.ended = "done"
            self._plan_todo(passing=False, ended=True)
            said = (f"Done: attempt {now.number} is accepted; {', '.join(sorted(failing))} stay disputed."
                    + self._set_aside())
            self._facts()
            return said
        status = checks.status(node)
        why = {"open": "it has no solution", "decomposed": "its program waits for subproblems not solved"}.get(
            status, status)
        if status == "solved":  # it passes, but the node has errors no example shows
            errors = [i.line() for i in lint.lint(node) if i.level == lint.ERROR]
            why = ("its solution passes every example, but the node has errors to fix first:\n"
                   + "\n".join(f"- {e}" for e in errors))
            if any("an input" in e for e in errors):
                why += ("\n(An example's input has only facts of the node's inputs; a fact it needs of another "
                        "predicate means that predicate is an input: say so in the text, or leave the facts out.)")
        if node.solution is not None and status == "failing":
            failing = [o.example for o in checks.check_all(node) if not o.ok and o.status != checks.SKIP]
            human = state.human(node)
            mine = [e for e in failing if e not in human]
            why = "its solution fails " + "; ".join(x for x in (
                f"examples {state.trusted_words(node)}: {', '.join(e for e in failing if e in human)}"
                if set(failing) & human else "",
                f"examples you wrote: {', '.join(mine)} (when one is wrong by the text, correct it with add_examples, "
                f"same name; a solution that passes every example {state.trusted_words(node)} may then end with it "
                f"disputed)" if mine
                else "") if x)
        return f"Not done: {why}. Fix the draft or the examples, or ask a human."


# -------------------------------------------------------------------- the tools' work, usable alone (tiger run, ...)
def template_roles(node: Node, name: str) -> dict[str, tuple[str, int]]:
    """The predicates of a template, by name: ("input" or "output", arity); {} when unknown (a template of the
    shared library)."""
    if name.startswith("@dumbo/"):
        try:
            from tiger.templates import Template  # with tiger's generated templates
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


STOP_WORDS = {"the", "a", "an", "of", "in", "and", "or", "to", "is", "are", "be", "each", "every", "that", "it",
              "its", "for", "on", "with", "by", "as", "this", "must", "once", "exactly", "one"}
ALIKE = 0.5  # the share of words two texts have in common, at least, to say the same thing


FIX_IT = ("If it is wrong (an input where it gives what its text forbids), fix it instead of writing another: call "
          "subproblem with its name and a note that gives that input and what its text expects there: its session "
          "adds it as an example and corrects it.")


def _step(part: dict) -> dict:
    """A part of a plan as a step: its name, what it does, the predicates it defines, its template ("" for none)."""
    defines = part.get("defines") or []
    defines = [defines] if isinstance(defines, str) else defines
    template = " ".join(str(part.get("template") or "").split()).strip('"')
    return {"name": " ".join(str(part["name"]).split()), "does": " ".join(str(part.get("does", "")).split()),
            "defines": [" ".join(str(d).split()) for d in defines if str(d).strip()],
            "template": "" if template.lower() in ("", "none", "no", "-") or template.lower().startswith("none")
            else template}


def _step_template(st: dict) -> str:
    """The name of the template of the program a step with no planned template is written as: the step's name."""
    return " ".join(str(st["name"]).replace('"', "").replace("\\", "").split()).lower() or "step"


def _step_skeleton(st: dict) -> str:
    """How a step with no planned template is written: a template of the program, with its interface, applied once
    (dumbo-asp's syntax); its predicates stay global, the helpers only it uses start with __."""
    name = _step_template(st)
    outputs = []
    for sig in st["defines"]:
        pred, arity = _signature_of(sig)
        outputs.append(f'    __output__({pred}, {arity if arity is not None else "N"}, "what it holds").')
    doc = " ".join(str(st["does"]).replace('"', "'").split())
    return ("Write the step as a template of the program, with its interface, and apply it right after:\n"
            f'__template__("{name}").\n'
            f'    __doc__("{doc}").\n'
            '    __input__(p, N, "what it reads: an input of the problem, or what another step defines").\n'
            + "\n".join(outputs or ['    __output__(q, N, "what it defines").']) + "\n"
            "    % its rules\n"
            "__end__.\n"
            f'__apply_template__("{name}").\n'
            "What it declares (__input__, __output__) is shared with the rest of the program, under the same names; "
            "every other predicate in it is its own, as in a subproblem. What it reads from another step, earlier "
            "or later, is an __input__. (A template that does the step instead: apply it, and no template of your "
            "own is needed.)")


def _signature_of(text: str) -> tuple[str, int | None]:
    """name/arity, or a bare name (any arity)."""
    name, _, arity = text.strip().partition("/")
    return name.strip(), int(arity) if arity.strip().isdigit() else None


def head_of(written: list[str]) -> str:
    return "".join(f"Written into it: {line}\n" for line in written)


def _files_of(node: Node) -> dict:
    """What a session on node reads that may change: its problem, its program, its examples."""
    files = [node.path / "problem.md", node.path / "solution.lp"]
    folder = node.path / EXAMPLES
    files += sorted(folder.iterdir()) if folder.is_dir() else []
    return {f.name: f.read_text() for f in files if f.is_file()}


DOMAIN = re.compile(r"^\s*(define|derive|compute|generate|list|create|enumerate)\b", re.I)
RANGE = re.compile(r"\.\.|\bdomains?\b|\b(from|for) 1 to\b", re.I)


APPLYING = re.compile(r"__apply_template__|@(dumbo|tiger)/|\blib/|^\s*(apply|call)\b", re.I)


def alike(a: str, b: str) -> bool:
    """Whether two texts say the same thing, by their words (stop words aside): their overlap over the smaller."""
    def words(t: str) -> set[str]:
        return {w for w in re.findall(r"[a-z]+", t.lower()) if w not in STOP_WORDS and len(w) > 1}
    wa, wb = words(a), words(b)
    return bool(wa and wb) and len(wa & wb) / min(len(wa), len(wb)) >= ALIKE


def endless(program: str) -> list[str]:
    """Recursive rules whose numbers grow with nothing in the rule to bound them: grounding never ends if the
    recursion can go round a cycle (lint cannot tell; one that cannot, as a walk to the edge of a grid, ends). Of an
    incremental program, its base part only (a step's rules are grounded once per horizon)."""
    found = lint.unbounded_recursion(program)
    if not found:
        return []
    return ["Grounding may never end: " + "; ".join(found) + ". It ends only if the recursion can never go round "
            "a cycle; if it can, bound the number in the rule (`L <= D`, with D given), or derive it from a finite "
            "domain (`step(N)`); for a shortest distance, compute it with a bound, or reach the targets with a "
            "recursion that carries no number."]


def code_required() -> bool:
    """Whether decompose requires this node's program applying the subproblems (TIGER_DECOMPOSE_CODE=1; off by
    default: in 10 runs with decompose always it did worse than no decomposition)."""
    return os.environ.get("TIGER_DECOMPOSE_CODE", "0") == "1"


def meanings_required() -> bool:
    """Whether decompose and interface require what each predicate of a subproblem's interface holds
    (TIGER_MEANINGS, on unless 0)."""
    return os.environ.get("TIGER_MEANINGS", "1") != "0"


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
        if not role:
            continue
        def signature(p: str) -> str:
            return f"{p}/{role[p][1]}"
        if unknown := sorted({a for a, _ in pairs if a and a not in role}):
            backwards = [(a, b) for a, b in pairs if a in unknown and b in role]  # in strawberry_vanilla, written
            # backwards four times after the rule alone was said
            said.append(f"`{name}` has no predicate {', '.join(unknown)}: its predicates are "
                        + ", ".join(f"{signature(p)} ({role[p][0]})" for p in sorted(role))
                        + ". In a mapping (A, B), A is the template's predicate and B the program's"
                        + (": " + "; ".join(f"write ({b}, {a}), not ({a}, {b})" for a, b in backwards)
                           if backwards else "") + ".")
        mapped = {a for a, _ in pairs if a}
        for a in sorted(p for p in role if role[p][0] == "input" and p not in mapped
                        and (p, role[p][1]) not in defined):
            said.append(f"`{name}` reads {signature(a)}, which the call does not map and nothing defines: the "
                        f"template gets no {a}. Map it, ({a}, your_predicate).")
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


def uncommented(code: str) -> str:
    """The code without its comments and blank lines (a `%` in a string is no comment)."""
    code = re.sub(r"%\*.*?\*%", "", code, flags=re.S)
    kept = []
    for line in code.splitlines():
        out, quoted = [], False
        for ch in line:
            if ch == '"':
                quoted = not quoted
            elif ch == "%" and not quoted:
                break
            out.append(ch)
        if "".join(out).strip():
            kept.append(" ".join("".join(out).split()))
    return "\n".join(kept)


def run_errors(node: Node, code: str, outcomes: list[checks.Outcome]) -> list[str]:
    """What keeps code from running: clingo's errors (once each), template errors, lint errors of a solution, with
    the lines they point at and advice for a known mistake."""
    clingo = []
    for o in outcomes:
        if o.status == checks.ERROR:
            text = "\n".join([o.reason, *o.details])
            if text not in clingo:
                clingo.append(text)
    found = [i.text for i in lint.solution_errors(node, code)]
    if clingo or found:
        try:
            expanded = templates.expand(node, code)
        except Exception:
            expanded = None
        messages = "\n".join(clingo + found)
        lines = checks.quoted(messages, code, expanded)
        explained = checks.explain(messages, code, expanded)
        if explained:  # one item per line, the error in plain words: not clingo's messages as they are
            unlocated = [m for m in clingo if not checks.ERROR_LINE.search(m)]
            return (unlocated + [f for f in found if not checks.ERROR_LINE.search(f)] + explained
                    + [h for h in checks.hints(messages, lines, code) if not h.startswith("hint: safety")])
        found = clingo + found + lines + checks.hints(messages, lines, code)
    return found


def _relaxed_debug(expanded: str, facts: str) -> str:
    """With no answer set: the debug messages of the rules without their constraints, on the same input."""
    try:
        rules, constraints = checks._constraints(expanded)
    except RuntimeError:
        return ""
    if not constraints:
        return ""
    result = asp.solve("\n".join(rules) + "\n" + facts + "\n", 1, RUN_TIMEOUT)
    said = debugging.messages(result.models[0].atoms) if result.status == "SAT" and result.models else []
    return ("\nWithout the constraints there is one, and its debug messages say:\n"
            + "\n".join(f"  debug: {d}" for d in said[:debugging.SHOWN])) if said else ""


def _said(item) -> str:
    """An item of a list the model was asked to give as strings, as one line: models send objects too (in sudoku,
    {"logic": ..., "how": ...})."""
    if isinstance(item, dict):
        return "; ".join(f"{k}: {' '.join(str(v).split())}" for k, v in item.items() if str(v).strip())
    return " ".join(str(item).split())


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


def run_program(node: Node, program: str, given: str, show: list[str] | None = None, judge: bool = False) -> str:
    """The first answer sets of program on an example of node or on facts (the predicates asked for, or all but
    those named __x), or the error, with the lines it points at. judge: program is the solution (no rules added),
    and on facts the problem's judge, when it has one, says whether its answer sets are right."""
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
        what = checks.expansion_error(program)
        hint = " (does every rule end with a period?)" if "unexpected EOF" in str(e) else ""
        return (f"It does not run: {what}: {e}{hint}" if what != "template expansion"
                else f"It does not expand: {e}{hint}")
    result = asp.solve(expanded + "\n" + facts + "\n", RUN_MODELS + 1, RUN_TIMEOUT)  # one more: are there more?
    if result.status in ("ERROR", "TIMEOUT"):
        error = f"{result.status.lower()}: {result.error}"
        if result.status == "TIMEOUT" and not lint.unbounded_recursion(program):  # else lint says why already
            error = "\n".join([error, *asp.profile(expanded + "\n" + facts + "\n", RUN_TIMEOUT, program,
                                                    templates.origins(node, program)).lines()])
        if result.status == "ERROR":
            explained = checks.error_lines(result.error, program, expanded + "\n" + facts)  # clingo ran both
            error = ("error:\n" + "\n".join(f"- {e}" if e.startswith("line ") else e for e in explained)
                     if explained[0] != result.error else "\n".join([error, *explained[1:]]))
        return error + note
    if result.status == "UNSAT":
        return (f"No answer set (on {'example ' + example.name if example else 'the facts given'})."
                + _relaxed_debug(expanded, facts) + note)
    shown, seen = [], {}
    for i, m in enumerate(result.models[:RUN_MODELS], 1):
        text = checks.facts_text([a for a in m.atoms if is_shown(a, show)])
        cost = f" (cost {m.cost})" if m.cost else ""
        if text in seen:  # in graeco_latin, two answer sets alike on the predicates shown read as one
            shown.append(f"answer set {i}{cost}: the same as answer set {seen[text]} on the predicates shown (they "
                         f"differ in others)")
            continue
        seen[text] = i
        shown.append(f"answer set {i}{cost}: " + (text if len(text) <= RUN_CHARS else text[:RUN_CHARS] + " ..."))
        if said := debugging.messages(m.atoms):  # shown whatever show says: an assertion of the program broke
            shown += [f"  debug: {d}" for d in said[:debugging.SHOWN]]
    if judge and example is None:  # facts of the agent's own: is the solution right on them?
        for i, m in enumerate(result.models[:checks.JUDGED], 1):
            if (verdict := checks.judge_of_facts(node, facts, m.atoms)) is None:
                break
            accepted, said = verdict
            shown.append(f"the problem's judge accepts answer set {i}" if accepted
                         else f"the problem's judge rejects answer set {i}: {said}")
    count = len(result.models)
    head = (f"{RUN_MODELS + 1}+ answer sets (more than {RUN_MODELS}: the first {RUN_MODELS} shown; check counts "
            f"them on the output predicates)" if count > RUN_MODELS  # in graeco_latin, "3 (the first ones)" was
            # read as exactly 3 for two sessions, against check's "4 or more"
            else f"{count} answer set{'s' if count != 1 else ''} (all of them)" if count > 1
            else "1 answer set")
    return head + ":\n" + "\n".join(shown) + note


def _texts(value) -> list[str]:
    """Every string in a tool's arguments, nested ones included."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [t for v in value.values() for t in _texts(v)]
    if isinstance(value, (list, tuple)):
        return [t for v in value for t in _texts(v)]
    return []
