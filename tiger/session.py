"""The agent: a session per node, as Claude Code works. One conversation with the model, which calls tools (tiger/
tools.py) until it calls done or ask, or its turns run out. A subproblem is solved in a session of its own (as Claude
Code's Agent tool runs a subagent), and its outcome comes back as the tool's result.

The node's folder stays the source of truth: a session starts from what the folder says (context.describe), so a
new session goes on where an earlier one stopped, and a human may change the folder in between.
"""

import asyncio
import copy
import json
import os
import signal
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from pydantic_ai import Agent
from pydantic_ai.messages import (ModelRequest, RetryPromptPart, TextPart, ToolCallPart, ToolReturnPart,
                                  UserPromptPart)

from tiger import attempts, checks, context, memory, review, skills, spec, tree
from tiger.display import Display, fork
from tiger.llm import CONVERSATION_SUFFIXES, Client, Conversation, Cut, LLMError, TimeUp, as_message, load_conversation
from tiger.node import CONVERSATIONS, REPORT, Node, node_of_conversation
from tiger.tools import (DRAFT, EXAMPLE_TOOLS, TODO, Workbench, plan_from_env, reminder, review_from_env, saved_draft, scratch,
                         split_levels_from_env,
                         subagents_from_env,
                         todo_items, todo_text, toolset)

TURNS = 40  # answers of the model in one session, at most
DEPTH = 4  # sessions inside sessions (subproblems of subproblems), at most
ROUNDS = 4  # sessions (rounds) on a node in one run, at most: a round that stalls (round) or loops is followed by
# another, with a fresh context, from the best attempt (TIGER_ROUNDS)
ROUNDS_AGAIN = ("round", "loop")
TURNS_ENV = "TIGER_TURNS"
DECOMPOSE_ENV = "TIGER_DECOMPOSE"
DECOMPOSE = ("auto", "always", "never")  # the model decides whether to split a node; the root is split first;
# nothing is split (no decompose)


def turns_from_env() -> int:
    value = os.environ.get(TURNS_ENV, "").strip()
    return int(value) if value.isdigit() and int(value) > 0 else TURNS


def timeouts_only(node: Node) -> list[checks.Outcome]:
    """The failing examples of the best attempt, when it fails only by timeouts (else [])."""
    best = attempts.best(node)
    failing = [o for o in best.outcomes if not o.ok and o.status != checks.SKIP] if best is not None else []
    return failing if failing and all(o.status == checks.TIMEOUT for o in failing) else []


def rounds_from_env() -> int:
    value = os.environ.get("TIGER_ROUNDS", "").strip()
    return max(int(value), 1) if value.isdigit() else ROUNDS


def attempts_summary(node: Node, at_most: int = 6) -> str:
    """The attempts on node, the latest at_most, one line each, and which is the best (the solution)."""
    found = attempts.all_of(node)
    if not found:
        return ""
    now = attempts.current(node)
    lines = []
    for a in found[-at_most:]:
        reason = " ".join(a.reason.split())[:160]
        lines.append(f"- attempt {a.number} ({a.info.get('action', '?')}): {a.passed} of {a.total} pass"
                     + (" (the solution, the best so far)" if now is not None and a.number == now.number else "")
                     + (f"; {reason}" if reason else ""))
    return (f"Attempts so far ({len(found)}" + (f", the latest {at_most}" if len(found) > at_most else "") + "):\n"
            + "\n".join(lines))


def decompose_mode(value: str = "") -> str:
    """The decomposition mode: value, else TIGER_DECOMPOSE, else auto; ValueError for an unknown one."""
    mode = (value or os.environ.get(DECOMPOSE_ENV, "") or "auto").strip().lower()
    if mode not in DECOMPOSE:
        raise ValueError(f"decompose: one of {', '.join(DECOMPOSE)} (got {mode})")
    return mode


@dataclass
class Report:
    """How a session went."""
    node: Node
    ended: str = ""  # done, ask, turns (ran out), minutes (the deadline), waiting (a human must answer first), error
    reason: str = ""
    lines: list[str] = field(default_factory=list)  # what tiger did by itself
    tools: dict = field(default_factory=dict)  # tool: calls
    tried: list = field(default_factory=list)  # attempts recorded
    created: list = field(default_factory=list)  # subproblems written
    children: list["Report"] = field(default_factory=list)  # sessions on subproblems
    turns: int = 0
    seconds: float = 0.0
    conversation: str = ""
    compactions: int = 0
    examples: list[str] = field(default_factory=list)  # the examples written (tiger examples)

    def outcome(self) -> str:
        """For the parent session: how it went, in a few lines."""
        node = self.node
        status = checks.status(node)
        if tree.accepted(node):
            status = "accepted (it fails only examples it disputes)"
        text = f"{node.template_name}: {status}, after {self.turns} turns ({self.ended})"
        if self.ended == "ask" or tree.waiting(node):
            text += f"; it waits for a human: {(node.path / tree.QUESTION).read_text().split('## Evidence')[0].strip()}"
        elif self.reason:
            text += f": {' '.join(self.reason.split())}"
        if status in ("solved", "accepted (it fails only examples it disputes)") and node.parent is not None:
            text += (f"\n  apply it: __apply_template__(\"{node.template_name}\", (its predicate, this node's), ...); "
                     f"{context.interface(node)}")
            if (node.path / REPORT).exists():
                text += "\n  its report: " + "\n  ".join((node.path / REPORT).read_text().strip().splitlines())
        return text


COMPACT_AT = 0.75  # of the context window (TIGER_NUM_CTX) used by the last call: the conversation is compacted
ENDINGS_SAID = ("done", "ask")  # how a session ended that a session going on from it is told (the others: stopped)
CHAT = ("You work with the user in a chat: they read what you write and answer. Answer with text and no tool call "
        "when you want them to read or to decide something: your turn ends, and they answer; done and ask also give "
        "them the turn. When their message is a question, or asks you to wait, answer it with text alone: they "
        "decide what comes next. When it asks for work, work with the tools as in any session.")
SOLVING = ("Solve this node: a program that passes all its examples (applying its subproblems, when it is split), "
           "then `done`. The draft starts as the node's current solution (empty when it has none), or as the draft an "
           "earlier session left.")
DECOMPOSING = ("Decompose this node: split it into subproblems first (decompose, with this node's program applying "
               "them), each solved and tested in a session of its own; then correct this node's program until it "
               "passes all its examples; then "
               "`done`. The draft (the node's current program, if any) is not changed before the split: read it for "
               "ideas, but the program you write applies the subproblems.")
SPLIT_FIRST = ("This session decomposes the node: call decompose before anything else (the subproblems' names, texts "
               "and interfaces, and this node's program applying them; their examples and code are optional). write "
               "and edit are refused until the node is "
               "split. A hint of the user that names the parts is the split to make.")
PLAN_FIRST = ("This node has no program yet: plan it first (plan): name its parts, the logic it needs more than once "
              "(rows and columns, every day) and how that is written once (one subproblem when it is hard to get "
              "right, a template of the program when it is a few easy rules), and whether to split it. write and "
              "edit are refused until it is planned.")
SPLIT_RULE = """2. **Reuse, and split when it pays.** Logic that the node needs more than once (rows and columns, two
   days, two layers) is written once and applied once per use, each use's data mapped to its predicates. When it
   is hard to get right (a transition, a path, a recursive count), it is one
   subproblem (`decompose`), tested alone on small examples of its own, then applied twice; when it is a few easy
   rules (all different, at most K), a template of the program (`__template__("NAME").` its rules `__end__.`; the
   skill `templates`). Decide it in the plan, before the first draft (`plan`): never write a block, then a copy of
   it with other names.
   Otherwise a node is one program while it stays short and clear. When a part can be stated and tested alone and
   is hard to get right (a general problem inside this one, a transition from step S to S+1, a tricky check),
   `decompose` it: each part becomes a subproblem, solved and tested on small examples of its own in a session of
   its own, then a template that this node applies and connects with a few rules. A step that a template already
   does is applied, not written again.
"""  # in the system prompt, when the node may be split (${split_rule})
SUB_RULE = """2. **One concern, and reused.** This node is a subproblem: one concern of its parent, solved and tested
   alone, then applied by the parent as a template (maybe more than once, with different mappings). Write it as
   one program, in its own predicates, with `__debug__` assertions on what it assumes of its input (they fire in
   the parent when it maps data of another shape). When changes of it keep failing, `decompose` is offered. A part that a
   template already does is applied, not written again; logic needed twice is written once, as a template of the
   program (`__template__("NAME"). ... __end__.`) applied twice.
"""  # in the system prompt of a subproblem that may be split
ONE_RULE = """2. **Small steps.** Write a few rules at a time and check them before adding more. A part that a template
   already does is applied, not written again; logic needed twice is written once, as a template of the program
   (`__template__("NAME"). ... __end__.`) applied twice.
"""  # in the system prompt of a node that cannot be split
DECOMPOSITION = """- A subproblem's interface is its contract: its input is all the data it needs (a bound such as `size/1`
  included, when it speaks of 1..N), its output what it produces or checks; every other predicate is its own.
- This node's input and output are requirements of its interface, which its own program meets. A subproblem is
  stated in predicates of its own, in the shape its concern needs and as general as it can be: a proper colouring
  of one day reads `colour(X,C)`, not this node's `paint(X,D,C)` over days D. This node's program remaps them with
  `__apply_template__`, and derives the shape they take when it differs:
      monday(X,C) :- paint(X,1,C).    tuesday(X,C) :- paint(X,2,C).
      __apply_template__("PREFIX/proper", (colour, monday)).
      __apply_template__("PREFIX/proper", (colour, tuesday)).
- Putting the parts together (each part applied, the rules across parts, the output defined) is this node's own
  program, written after the split: never a subproblem (`main`, `combine`), whose session would not see the other
  parts. The guess may be either: a subproblem of its own (the choice and the rules that restrict it), or rules of
  this node.
- The same logic twice (two days, two layers, rows and columns) is written once and applied twice with different
  mappings: one subproblem when it is hard to get right (it is then tested alone, on small examples of its own), a
  template of the program when it is a few easy rules; never two copies of the rules, never two subproblems that
  say the same thing.
- A transition reads the state at S (`at(S,...)`) and defines the next (`next(S+1,...)`); applied with
  `(at, at), (next, at)` it extends the state step by step.
- A session is one round: when changes stop doing better, the round ends and the next one starts from the best
  attempt, with a fresh context. When the failures keep pointing at one block of the draft (a commented section),
  hand it to a subagent (`delegate`): it starts from the block's rules, keeps what already passes, and its call
  replaces the block when the draft does at least as well with it. Meanwhile, work on the rest. To find which
  part is wrong when you cannot see it, `decompose` the program as it is (split_program).
"""  # in the system prompt, when the node may be split ($decomposition)
STOPPED = ("This session was stopped, and goes on now where it was (the turns start again). The draft is as it "
           "was; its results now:")
GOING_ON = {  # how a session that ended goes on (--resume), by how it ended
    "stopped": STOPPED,
    "done": ("This session ended with done, and goes on now in the same conversation (the turns start again). The "
             "draft is as it was; its results now:"),
    "ask": ("This session ended with a question for the human, and goes on now in the same conversation (the turns "
            "start again). The draft is as it was; its results now:")}


STOPPED_TOGETHER = 10.0  # seconds: conversations written this close stopped together (a delegate's, with its caller's)


def last_conversation(root: Node) -> Path | None:
    """The conversation of the tree written last, however its session ended (done and ask too: --resume goes on with
    it, and shows it first); not one that was compacted, whose summary goes on in the next file. Of the sessions
    stopped together (a subproblem's, delegated, with the session that delegated it), the outermost one's: it goes on,
    and delegates again what it needs."""
    found = {f: f.stat().st_mtime for f in root.path.rglob(f"{CONVERSATIONS}/*{CONVERSATION_SUFFIXES[0]}")
             if f.name[:3].isdigit() and (load_conversation(f).get("ended") or "") != "compacted"}
    if not found:
        return None
    last = max(found, key=found.get)
    up = len(Path(CONVERSATIONS).parts)  # a conversation's node: that many folders above its folder
    outer = [f for f, at in found.items() if at >= found[last] - STOPPED_TOGETHER
             and f.parents[up] in last.parents[up].parents]  # a node above the last one's, stopped with it
    return min(outer, key=lambda f: (len(f.parents[up].parts), -found[f])) if outer else last


PROPOSE_SECONDS = 90.0  # how long the human waits for a proposed answer before the question comes alone
PROPOSE_ENV = "TIGER_PROPOSE"  # interactive mode: a proposed answer with each question (0, false, no, off: none)


def propose_from_env() -> bool:
    return os.environ.get(PROPOSE_ENV, "").strip().lower() not in ("0", "false", "no", "off")


AUTO_REVIEWER = """You answer, in place of the human who wrote a problem, a question that an agent asks while it writes
an answer set program (ASP, clingo) for one part of that problem. You see the whole problem; the agent sees only its
part. Answer as the author would:
- Decide by the problem's text (quote the words that decide). When the question is whether an example is right,
  check it against the text: what the text requires of that input.
- The decision first, in one sentence (yes / no / which reading), then why, in at most three more sentences.
- When the text does not decide, choose the most plausible reading, and say that it is a choice.
- No code, no plan: only the answer to the question."""
AUTO_QUESTION = """# The whole problem (the root's text)

{problem}

# Its specification

{spec}

# The part that asks: {node}

Interface: {interface}

{description}

## Its examples

{examples}

## Its program now

{program}

# The question

{question}"""


def cut_text(text: str, chars: int) -> str:
    text = str(text or "").strip()
    return text if len(text) <= chars else text[:chars] + "\n... (cut)"


def _examples_text(node: Node, at_most: int = 8) -> str:
    lines = []
    for e in node.examples[:at_most]:
        facts = cut_text(e.input.read_text(), 400)
        expect = e.expect.read_text().strip() if e.expect is not None and e.expect.exists() else "(none)"
        lines.append(f"- {e.name}: input `{' '.join(facts.split())}`; expects: {' '.join(cut_text(expect, 300).split())}")
    return "\n".join(lines) or "(none)"


class Session:
    def __init__(self, llm: Client | None, display: Display | None = None, turns: int = 0, depth: int = DEPTH,
                 deadline: float | None = None, resume: Path | None = None, decompose: str = "",
                 human: Callable[[Node, str], str | None] | None = None, auto: bool = False):
        self.llm = llm
        self.human = human  # asks a human at the terminal (a question of ask): the answer, or None (it waits)
        self.auto = False
        if auto:
            self.auto_mode()
        self.decompose = decompose_mode(decompose)  # auto, always or never (DECOMPOSE)
        self.resume = resume  # a conversation to go on with, in the session on its node (last_conversation)
        self.deadline = deadline  # time.monotonic() after which no turn starts (the session ends: minutes)
        self.display = display or Display()  # what the work shows as it happens (tiger.display)
        self.turns = turns or turns_from_env()
        self.depth = depth

    @property
    def deadline(self) -> float | None:
        return self._deadline

    @deadline.setter
    def deadline(self, value: float | None) -> None:
        self._deadline = value
        if hasattr(self.llm, "deadline"):
            self.llm.deadline = value  # nor does an answer go on past it (TimeUp)

    def late(self) -> bool:
        return self.deadline is not None and time.monotonic() > self.deadline

    def note(self, text: str) -> None:
        self.display.note(text)

    @staticmethod
    def conversation_file(node: Node) -> str:
        """_tiger/.trace/conversations/NNN-session.yaml: the next number of the node's conversations."""
        folder = node.path / CONVERSATIONS
        numbers = [int(p.name[:3]) for p in folder.glob("*") if p.suffix in CONVERSATION_SUFFIXES
                   and p.name[:3].isdigit()] if folder.exists() else []
        return f"{CONVERSATIONS}/{max(numbers, default=0) + 1:03d}-session.yaml"

    def beside(self) -> "Session":
        """The same settings, for a session that runs beside others (a sibling subproblem): its own display, and
        no conversation to resume (that is the first session's)."""
        other = copy.copy(self)
        other.display = fork(self.display)
        other.resume = None
        return other

    def beside_on(self, child: Node) -> "Session":
        """beside, for the session on child: the conversation to resume goes with it when it is in child's tree."""
        other = self.beside()
        if self.resume is not None and child.path in self.resume.parents:
            other.resume, self.resume = self.resume, None
        return other

    def run(self, node: Node, hint: str = "", level: int = 0, by: str = "the user", task: str = "solve") -> Report:
        """A session on node: its subproblems that are not settled first (each in a session of its own), then the
        node itself, unless it is solved already (and no hint or task asks for more) or waits for a human. task:
        solve, or decompose (tiger solve --decompose always on a node with a program: the session splits the node, solved or not)."""
        return asyncio.run(self.arun(node, hint, level, by, task))

    async def arun(self, node: Node, hint: str = "", level: int = 0, by: str = "the user",
                   task: str = "solve") -> Report:
        start = time.monotonic()
        report = Report(node)
        if waiting := tree.waiting_in(node):
            report.ended = "waiting"
            report.reason = f"{waiting.template_name} waits for a human ({waiting.path / tree.QUESTION})"
            return report
        resumed_here = self.resume is not None and self.resume.parent == scratch(node)  # --resume: shown, and goes on
        if level < self.depth and not self.late() and not resumed_here:  # resumed: the session goes on first (it
            # delegates its subproblems again when it needs them)
            open_ = [c for c in tree.in_use(node) if not tree.settled(c)]
            if len(open_) > 1 and subagents_from_env() > 1:  # at once, as subagents, each with its own display
                limit = asyncio.Semaphore(subagents_from_env())

                async def one(child: Node) -> Report:
                    async with limit:
                        return await on[child].arun(child, level=level + 1)
                on = {c: self.beside_on(c) for c in open_}  # before any runs: the resume goes to its own
                done_all = list(await asyncio.gather(*(one(c) for c in open_)))
            else:
                done_all = []
                for child in open_:
                    done_all.append(await self.arun(child, level=level + 1))
                    if done_all[-1].ended in ("ask", "waiting", "error", "minutes"):
                        break
            report.children += done_all
            if stopped := next((d for d in done_all if d.ended in ("ask", "waiting", "error", "minutes")), None):
                report.ended, report.reason = "waiting", stopped.outcome()
                return report
        report.lines += tree.reconsider(node)
        if tree.settled(node) and not hint and task == "solve" and not resumed_here:
            report.ended, report.reason = "done", "already solved"
        else:
            await self.session(node, hint, report, level, by, task=task)
            for round_ in range(2, rounds_from_env() + 1):  # a round that stalled: another, from the best attempt
                if report.ended not in ROUNDS_AGAIN or self.late() or tree.settled(node):
                    break
                previous = f"The last round ended: {report.reason or report.ended}."
                await self.session(node, hint, report, level, by, round_=round_, previous=previous)
        report.lines += tree.share(node)
        report.seconds = time.monotonic() - start
        return report

    def examples(self, node: Node, hint: str = "", count: int = 0) -> Report:
        """A session that writes examples for node from its text (tiger examples): no program, no subproblems."""
        start = time.monotonic()
        report = Report(node)
        asyncio.run(self.session(node, hint, report, 0, "the user", task="examples", count=count))
        report.seconds = time.monotonic() - start
        return report

    def chat(self, node: Node, listen: Callable[[], str | None]) -> Report:
        """tiger chat: a session on node with the user, as Claude Code's. listen gives the user's next message (None:
        they leave; "/compact": compact the conversation). The model's turn ends when it answers with text and no
        tool, or calls done or ask; the turns count from each message of the user."""
        start = time.monotonic()
        report = Report(node)
        asyncio.run(self.session(node, "", report, 0, "the user", listen=listen))
        report.seconds = time.monotonic() - start
        return report

    def auto_mode(self) -> None:
        """Auto mode on: the questions of ask are answered by the model (auto_answer), not by a human."""
        self.auto, self.human = True, self.auto_answer

    def auto_answer(self, node: Node, question: str) -> str | None:
        """Auto mode: the question a session asks (ask) answered by the model instead of a human, as a reviewer who
        sees the whole problem (the root's text and specification) and the node (its text, interface, examples,
        program). Called from within the ask tool, so on a thread of its own with its own event loop."""
        self.note(f"auto mode: the model answers the question of {node.template_name}")
        said, error = self._review(node, question)
        if error:
            self.note(f"auto mode: no answer ({error[:200]}): the node waits for a human")
        if said:
            self.display.result("auto answer", said)
        return said

    def propose(self, node: Node, question: str) -> str | None:
        """Interactive mode: the answer the reviewer of auto mode would give, proposed to the human, who accepts it
        or answers otherwise; None when it does not come within PROPOSE_SECONDS (the question is asked as it is)."""
        said, _ = self._review(node, question, PROPOSE_SECONDS)
        return said

    def _review(self, node: Node, question: str, timeout: float | None = None) -> tuple[str | None, str]:
        """The reviewer's answer to a question of node (auto mode, a proposal): (the answer, or None; the error)."""
        text = AUTO_QUESTION.format(problem=cut_text(node.root.description, 6000),
                                    spec=cut_text(spec.text(node.root), 4000) if spec.exists(node.root) else "(none)",
                                    node=node.template_name, interface=context.interface(node),
                                    description=cut_text(node.description, 3000), examples=_examples_text(node),
                                    program=cut_text(node.solution or saved_draft(node) or "(none yet)", 3000),
                                    question=question)
        return self.once(AUTO_REVIEWER, text, timeout)

    def once(self, system: str, text: str, timeout: float | None = None) -> tuple[str | None, str]:
        """One answer of the model, with no tools, to text: (the answer, or None; the error). Called from within a
        tool, so on a thread of its own with its own event loop."""
        found: dict = {}

        def answer() -> None:
            async def ask() -> str:
                llm = self.llm.fresh()  # this thread's loop: the session's connections are bound to the session's
                brief = Conversation(system=system)
                await llm.turn(self.agent(system, tools=False, llm=llm), brief, text, None)
                last = as_message(brief.messages[-1]) if brief.messages else {}
                return (last.get("content") or "").strip()
            try:
                found["answer"] = asyncio.run(ask())
            except Exception as e:
                found["error"] = str(e)
        worker = threading.Thread(target=answer, daemon=True)
        worker.start()
        worker.join(timeout)
        if worker.is_alive():  # left to end on its own: its answer is no longer wanted
            return None, f"no answer within {timeout:.0f} seconds"
        return found.get("answer") or None, found.get("error", "")

    def review_tree(self, root: Node) -> str | None:
        """The answer of a reviewer who sees the whole tree (tiger/review.py), or None."""
        self.note("review: the model looks at the whole tree with fresh eyes")
        said, error = self.once(review.SYSTEM, review.view(root))
        if error:
            self.note(f"review: no answer ({error[:200]})")
        return said

    def agent(self, system: str, tools: bool = True, llm: Client | None = None) -> Agent:
        """The Pydantic AI agent of a session: the model (of llm, else the session's), the instructions, and the
        tools on its Workbench."""
        return Agent((llm or self.llm).model, deps_type=Workbench, instructions=system, output_type=str, retries=RETRIES,
                     toolsets=[toolset()] if tools else [])

    def _opened(self, node: Node, folder: Path, report: Report) -> tuple[str, Conversation, str]:
        """The conversation of the session: the one to go on with (--resume), when it is this node's, else a new one;
        and how the one gone on with had ended (a key of GOING_ON), "" for a new one."""
        if self.resume is not None and self.resume.parent == folder:
            file, self.resume = self.resume, None
            try:
                ended = load_conversation(file).get("ended") or ""
                conversation = Conversation.load(file)
            except (LLMError, ValueError) as e:
                self.note(f"{file.name} cannot be resumed ({e}): a new session starts")
                report.lines.append(f"not resumed: {e}")
            else:
                if conversation.close_calls("Not done: the session was stopped before this call."):
                    self.note("the calls the session was stopped before are answered as not done")
                return (f"{CONVERSATIONS}/{file.name}", conversation,
                        ended if ended in ENDINGS_SAID else "stopped")
        return self.conversation_file(node), Conversation(), ""

    def workbench(self, node: Node, level: int, task: str, name: str, resumed: str,
                  run_child: Callable | None = None, on_result: Callable | None = None) -> Workbench:
        """The tools of a session on node, set as the session's settings say (tiger replay sets them up alike)."""
        only = EXAMPLE_TOOLS if task == "examples" else None
        bench = Workbench(node, model=self.llm.settings.model if self.llm else "", conversation=name,
                          run_child=run_child, task=task, only=only, on_call=self.display.call, on_result=on_result)
        bench.human = self.human
        bench.on_progress = getattr(self.display, "progress", None)  # the examples its tools check, shown
        if node.parent is None and self.llm is not None and review_from_env():
            bench.reviewer = self.review_tree
        bench.answerer = "the model (auto mode)" if self.auto else "the human"
        bench.can_split = ((self.decompose != "never" or task == "decompose") and level < self.depth
                           and level < split_levels_from_env()
                           and task != "examples")  # a session asked to decompose splits whatever the mode
        if (bench.can_split and task == "solve" and not resumed and self.decompose == "always" and level == 0
                and not node.children):  # --decompose always: the root is split before anything is written
            bench.task = "decompose"
        # a node with no program is planned before its first draft (as in v5): its parts, the logic needed twice
        bench.plan_first = (plan_from_env() and bench.task == "solve" and not resumed and node.solution is None and not node.children
                            and not saved_draft(node).strip())
        if bench.task == "solve" and not bench.plan_first:  # a plan written step by step, not finished: go on
            bench.restore_plan()
        return bench

    async def session(self, node: Node, hint: str, report: Report, level: int, by: str, task: str = "solve",
                      count: int = 0, listen: Callable[[], str | None] | None = None, round_: int = 1,
                      previous: str = "") -> None:
        folder = scratch(node)
        name, conversation, resumed = self._opened(node, folder, report)
        report.conversation = name
        self.display.session(node, level, name, ("chat " if listen else "") + resumed)
        if resumed:  # what it said and did so far, before it goes on
            self.display.history(conversation.messages)
        self.display.preparing("preparing the session: checking the draft on the examples" if task != "examples"
                               else "preparing the session")

        async def child_session(child: Node, note: str, alone: bool = True) -> str:
            if level + 1 > self.depth:
                return f"{child.template_name}: not solved (too deep: a human may run tiger solve on it)."
            runner = self if alone else self.beside()
            done = await runner.arun(child, note, level + 1, by=f"the session on the parent, {node.template_name}")
            report.children.append(done)
            return done.outcome()

        def told(name: str, text: str) -> None:
            self.display.result(name, text)
            self.llm.tool_result(name, text)

        bench = self.workbench(node, level, task, name, resumed, run_child=child_session, on_result=told)
        start = ""
        if task == "solve" and not resumed and listen is None:  # a new round: from the best attempt
            slow = timeouts_only(node) if round_ > 1 else []
            if slow:  # the last round changed a program that is too slow, and none of it helped: another encoding
                bench.set_aside_plan(f"round {round_}: the best attempt fails only by timeouts, another encoding "
                                     f"and a new plan")
                bench._set_draft("")
                bench.plan_first, bench.planned = plan_from_env(), False  # a new plan before the new draft
            elif bench.unsubmitted and node.solution is not None:
                bench._set_draft(node.solution)
                start = ("A new round, with a fresh context: the draft is the best attempt so far (the solution); "
                         "the last round's draft did no better and is set aside.")
            summary = attempts_summary(node)
            if summary or round_ > 1:
                twice = bench._twice_unsplit()
                start = "\n".join(x for x in (start, previous, summary) if x) + (
                    "" if round_ == 1 else
                    ("\nThe last round changed a program that is too slow, and no change helped: the best attempt "
                     "fails only by timeouts (" + ", ".join(o.example for o in slow) + "). This round starts from an "
                     "empty draft: write the program again with another encoding, not a variation of the best "
                     "attempt. Revise the plan first (plan): another representation of what grows (fewer variables "
                     "in the atoms the profile names, another guess, the counts derived another way). `run` the "
                     "first rules on the slowest example as soon as they are written, before the rest. The best "
                     "attempt stays the solution until a draft passes more examples." + "".join(
                         f"\nIts grounding on {o.example}: {d}" for o in slow[:1] for d in o.details
                         if d.startswith("grounding profile"))) if slow else
                    ("\nThe last round stalled on one program. Your plan named logic this node needs more than "
                     "once: " + "; ".join(twice) + ". Split it now (decompose): that logic one subproblem, in "
                     "predicates of its own, tested alone on small examples of its own, applied once per use; the "
                     "rest stays rules of this node.") if twice else
                    "\nLook at the failures again with fresh eyes: what the text asks, the rules that break it. "
                    "A block the failures keep pointing at can go to a subagent (delegate).")
        conversation.system = context.prompt(
            "system", turns=str(self.turns),
            decomposition=DECOMPOSITION.replace("PREFIX", node.template_name) if bench.can_split else "",
            split_rule=(SPLIT_RULE if node.parent is None or bench.task == "decompose" else SUB_RULE)
            if bench.can_split else ONE_RULE)
        agent = self.agent(conversation.system)
        if task == "examples" and not resumed:
            text = context.prompt("examples", context=context.describe(node), skills=skills.listing(without=(skills.DECOMPOSITION,)),
                                  memory=memory.section(node), hint=context.hint_text(hint, by),
                                  count=f"Write at most {count} new examples." if count else "")
        else:
            text = self.opening(node, bench, hint, by, GOING_ON.get(resumed, ""), start=start)
            if node.examples and bench.draft.strip():  # the state the session starts from, on the screen too
                try:
                    self.display.examples(node, checks.check_all(node, code=bench.draft))  # the opening's: cached
                except Exception:  # noqa: BLE001 - only shown: the session goes on
                    pass
        if listen is not None:
            text = text + "\n" + reminder(CHAT)
        over = listen is not None  # chat: the turn is the user's (first: their message joins the opening)
        used = 0  # turns since the last message of the user (all the session's, without a chat)
        try:
            while True:
                if over:  # chat: the model waits for the user
                    over = False
                    conversation.save(node.path / name)
                    said = _listening(listen)
                    while said is not None and said.strip() == "/compact":
                        conversation, name = await self.compact(node, conversation, name, bench, report)
                        said = _listening(listen)
                    if said is None:  # the user leaves
                        report.ended = report.ended or "stopped"
                        break
                    if report.ended == "ask" and (node.path / tree.QUESTION).exists():
                        tree.answered(node, f"in the chat: {said.strip()}", said)
                    text = "\n\n".join(x for x in (text, said.strip()) if x) or "Go on."
                    used = 0
                if self.late():
                    report.ended = "minutes"
                    break
                if listen is None and getattr(self.display, "stop_wanted", lambda: False)():
                    raise KeyboardInterrupt  # asked on the screen (and not undone): stopped before the next turn
                if used >= self.turns:
                    if listen is None:
                        report.ended = "turns"
                        break
                    self.note(f"{self.turns} turns since your message: the model waits for you")
                    over = True
                    continue
                if said := self._heard():  # written while the model worked (tiger solve's box, /btw)
                    text = "\n\n".join(x for x in (text, said) if x)
                used += 1
                report.turns += 1
                report.ended = ""
                last = conversation.calls[-1] if conversation.calls else {}
                self.display.turn(used, self.turns, (last.get("prompt_tokens") or 0) + (last.get("tokens") or 0))
                try:
                    try:
                        turn = await self.llm.turn(agent, conversation, text, bench, self.display.stream,
                                                   self.display.answer)
                    except Cut as e:
                        if not e.window:
                            raise
                        conversation, name = await self.compact(node, conversation, name, bench, report)
                        turn = await self.llm.turn(agent, conversation, text, bench, self.display.stream,
                                                   self.display.answer)
                    text = None
                    if not turn.calls:  # an answer with no tool call: the model is finished, lost its way, or talks
                        if listen is not None:  # to the user, who answers (as in Claude Code)
                            over = True
                            continue
                        self.note("no tool called: the model is reminded to go on with the tools")
                        text = reminder("No tool was called. Go on with the tools: change the draft until it "
                                        "passes every example, then call done; ask when only a human can decide.")
                        continue
                except (KeyboardInterrupt, asyncio.CancelledError) as e:
                    if listen is None:
                        raise
                    if isinstance(e, asyncio.CancelledError) and (task_now := asyncio.current_task()):
                        task_now.uncancel()  # Ctrl-C in a chat: the turn stops, the chat goes on
                    conversation.close_calls("Not done: the user stopped the session before this call.")
                    text = None
                    self.note("interrupted: say what to do")
                    over = True
                    continue
                if bench.ended:
                    report.ended, report.reason = bench.ended, bench.ending
                    if bench.ended == "done" and (said := self._heard()):  # written as it
                        bench.ended = bench.ending = ""  # ended: the session goes on with it
                        text = said + "\n" + reminder("You had called done; this message came as you did. Act on "
                                                        "it, then call done again.")
                        continue
                    if listen is None:
                        break
                    bench.ended = bench.ending = ""  # in a chat, done and ask give the turn to the user
                    over = True
                    continue
                if used == self.turns - 1 and listen is None:
                    text = reminder("One turn left: call done if the solution passes every example; else the "
                                    "draft is kept for the next session.")
                conversation.save(node.path / name)  # at each turn: a session killed can go on (--resume)
                if self.full(conversation):  # before the window is reached, as Claude Code compacts
                    conversation, name = await self.compact(node, conversation, name, bench, report)
            if bench.ended == "round" and (said := await bench.auto_delegate()):  # a round that stalled
                self.note(" ".join(said.split())[:300])
                report.lines.append(said.splitlines()[0])
            for line in await bench.settle():  # the subagents of delegated blocks, waited for
                said = " ".join(line.split("\n<system-reminder>")[0].split())[:300]
                report.lines.append(said)
                self.note(said)
        except TimeUp:
            report.ended = "minutes"
        except LLMError as e:
            report.ended, report.reason = "error", str(e)
        except (KeyboardInterrupt, asyncio.CancelledError):
            report.ended = "stopped"
            raise
        finally:
            bench.cancel_delegated()
            scratch(node)
            conversation.save(node.path / name, report.ended)
            report.conversation = name
            if report.ended == "done":  # the draft is recorded, or the node accepted: nothing to go on with
                (node.path / DRAFT).unlink(missing_ok=True)
                (node.path / TODO).unlink(missing_ok=True)
            report.tools = bench.used
            report.tried = bench.tried
            report.created = bench.created
            report.examples = bench.written
            self.display.end(report)
            node.log(f"## Session ({report.ended}, {report.turns} turns"
                     + (f", compacted {report.compactions} times" if report.compactions else "") + ")\n"
                     + ", ".join(f"{k} {v}" for k, v in bench.used.items()) + (f"\n{report.reason}" if report.reason
                                                                                else ""))
            attempts.sync(node)

    def _heard(self) -> str:
        """What the user wrote while the model worked (tiger solve's box, /btw in a chat), as a message to it; "" if
        nothing."""
        said = [x.strip() for x in getattr(self.display, "heard", lambda: [])() if x.strip()]
        if said:
            self.note("your message goes to the model with its next turn")
        return ("The user wrote, while you worked:\n" + "\n".join(f"> {x}" for x in said)) if said else ""

    def opening(self, node: Node, bench: Workbench, hint: str = "", by: str = "the user", went_on: str = "",
                start: str = "") -> str:
        """The first message of a session: the node, its templates, skills and memory, then what tiger finds now,
        the draft left and the to-do list. went_on: the session goes on from a conversation (GOING_ON: only the
        reminder; compacted: the summary comes with the node)."""
        notes = bench.notes()
        if bench.unsubmitted and not went_on:
            notes.insert(0, "The draft is not the solution: an earlier session left it, and it did no better. Its "
                         "results:\n" + bench.results() + ("\nRead it for ideas: the program written after the split "
                         "applies the subproblems." if bench.task == "decompose" else "\nRead it, and go on from it; "
                         "or start again with write."))
        if went_on:
            notes.insert(0, went_on + "\n" + bench.results())
        if start:
            notes.insert(0, start)
        if bench.restored and bench.stepping:  # the plan of an earlier session, from the step it reached
            notes.append("The plan of an earlier session goes on, written step by step, from the step it reached "
                         "(the draft is the program so far):\n" + bench._step_brief())
        if (items := todo_items(node)) and any(i.get("status") != "done" for i in items):
            notes.append("Your to-do list, as it was left:\n" + todo_text(items))
        if bench.task == "decompose":
            notes.insert(0, SPLIT_FIRST)
        elif bench.plan_first and not bench.planned:
            notes.insert(0, PLAN_FIRST)
        if went_on in GOING_ON.values():  # the conversation has the node already
            return reminder("\n\n".join(notes) + (context.hint_text(hint, by) if hint else ""))
        notes = skills.pushed(skills.symptoms(node), bench.skills_given) + notes
        text = context.prompt("session", task=DECOMPOSING if bench.task == "decompose" else SOLVING,
                              context=context.describe(node), templates=context.catalogue(node),
                              skills=skills.listing(without=() if bench.can_split else (skills.DECOMPOSITION,)),
                              memory=memory.section(node), hint=context.hint_text(hint, by))
        return text + ("\n" + reminder("\n\n".join(notes)) if notes else "")

    def full(self, conversation: Conversation) -> bool:
        """The last call used most of the context window: time to compact."""
        settings = getattr(self.llm, "settings", None)
        last = conversation.calls[-1] if conversation.calls else {}
        used = (last.get("prompt_tokens") or 0) + (last.get("tokens") or 0)
        return bool(settings and settings.num_ctx) and used >= COMPACT_AT * settings.num_ctx

    async def compact(self, node: Node, conversation: Conversation, name: str, bench: Workbench,
                      report: Report) -> tuple[Conversation, str]:
        """The conversation summarized by the model, as Claude Code compacts: the old one is saved as it was (ended
        "compacted", with the summary), and the session goes on in a new conversation (the next file) that starts with
        the node as it is now and the summary. The draft and the to-do list are kept as they are."""
        self.note("compacting the conversation: the model summarizes it")
        brief = Conversation(system=conversation.system)
        prompt = "The conversation so far:\n\n" + transcript(conversation.messages) + "\n\n" + context.prompt("compact")
        await self.llm.turn(self.agent(conversation.system, tools=False), brief, prompt, None, self.display.stream)
        last = as_message(brief.messages[-1]) if brief.messages else {}
        summary = (last.get("content") or "").strip() or (last.get("thinking") or "").strip()[-3000:]
        conversation.calls += brief.calls
        conversation.stopped.append({"stopped": "compacted", "summary": summary})
        conversation.save(node.path / name, "compacted")
        report.compactions += 1
        went_on = (f"The conversation went on too long for the context window, and was compacted: the earlier one "
                   f"is {name}. Your summary of it:\n\n{summary}\n\nThe draft is as it was; its results now:")
        name = self.conversation_file(node)
        bench.conversation = name
        fresh = Conversation(messages=[ModelRequest(parts=[UserPromptPart(self.opening(node, bench, went_on=went_on))])],
                             system=conversation.system)
        fresh.save(node.path / name)
        return fresh, name

    def compact_file(self, file: Path) -> Path:
        """`tiger solve --resume --compact`: the conversation in file compacted, so that --resume goes on from its summary."""
        node = node_of_conversation(file)
        conversation = Conversation.load(file)
        conversation.close_calls("Not done: the session was stopped before this call.")
        _, name = asyncio.run(self.compact(node, conversation, f"{CONVERSATIONS}/{file.name}", Workbench(node),
                                           Report(node)))
        return node.path / name


TRIMMED = 1500  # characters of a long text in the conversation sent to be summarized
RETRIES = 1000  # a tool call the model gets wrong (no such tool, arguments that are not JSON) is said so, and the
# session goes on: its turns, not Pydantic AI's retries, bound it


def _cut(text: str) -> str:
    return text if len(text) <= TRIMMED else text[:TRIMMED // 2] + "\n... (cut) ...\n" + text[-TRIMMED // 2:]


def transcript(messages: list) -> str:
    """The conversation as text to be summarized: no reasoning, long texts cut in the middle, so that a full
    conversation still fits."""
    lines = []
    for message in messages:
        for part in message.parts:
            if isinstance(part, UserPromptPart):
                lines.append(f"[user]\n{_cut(str(part.content))}")
            elif isinstance(part, ToolReturnPart):
                lines.append(f"[result of {part.tool_name}]\n{_cut(str(part.content))}")
            elif isinstance(part, RetryPromptPart):
                lines.append(f"[tool error]\n{_cut(part.model_response())}")
            elif isinstance(part, TextPart) and part.content.strip():
                lines.append(f"[you]\n{_cut(part.content)}")
            elif isinstance(part, ToolCallPart):
                arguments = {k: _cut(v) if isinstance(v, str) else v for k, v in part.args_as_dict().items()}
                lines.append(f"[you call {part.tool_name}]\n{json.dumps(arguments, ensure_ascii=False)}")
    return "\n\n".join(lines)


def _listening(listen: Callable[[], str | None]) -> str | None:
    """The user's next message, read with Ctrl-C as Python has it (asyncio's handler only cancels the task)."""
    if threading.current_thread() is not threading.main_thread():
        return listen()
    before = signal.getsignal(signal.SIGINT)
    signal.signal(signal.SIGINT, signal.default_int_handler)
    try:
        return listen()
    finally:
        signal.signal(signal.SIGINT, before)
