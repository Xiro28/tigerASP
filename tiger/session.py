"""The agent: a session per node, as Claude Code works. One conversation with the model, which calls tools (tiger/
tools.py) until it calls done or ask, or its turns run out. A subproblem is solved in a session of its own (as Claude
Code's Agent tool runs a subagent), and its outcome comes back as the tool's result.

The node's folder stays the source of truth: a session starts from what the folder says (context.describe), so a
new session goes on where an earlier one stopped, and a human may change the folder in between.
"""

import os
from collections.abc import Callable
import time
from dataclasses import dataclass, field
from pathlib import Path

from tiger import attempts, checks, context, memory, skills, tree
from tiger.display import Display
from tiger.llm import (CONVERSATION_SUFFIXES, Conversation, Cut, LLMError, Ollama, TimeUp, load_conversation,
                       tool_calls_of)
from tiger.node import Node
from tiger.tools import DRAFT, EXAMPLE_TOOLS, TODO, Workbench, reminder, saved_draft, scratch, todo_items, todo_text

TURNS = 40  # answers of the model in one session, at most
DEPTH = 4  # sessions inside sessions (subproblems of subproblems), at most
TURNS_ENV = "TIGER_TURNS"
DECOMPOSE_ENV = "TIGER_DECOMPOSE"
DECOMPOSE = ("auto", "always", "never")  # a fresh node is planned first, and the model decides whether to split it;
# the root is split; nothing is split (no plan, no decompose)


def turns_from_env() -> int:
    value = os.environ.get(TURNS_ENV, "").strip()
    return int(value) if value.isdigit() and int(value) > 0 else TURNS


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
        return text


COMPACT_AT = 0.75  # of the context window (TIGER_NUM_CTX) used by the last call: the conversation is compacted
RESUMABLE = ("", "stopped", "turns", "minutes", "error")  # how a session ended that --resume continues ('': killed)
CHAT = ("You work with the user in a chat: they read what you write and answer. Answer with text and no tool call "
        "when you want them to read or to decide something: your turn ends, and they answer; done and ask also give "
        "them the turn. When their message is a question, or asks you to wait, answer it with text alone: they "
        "decide what comes next. When it asks for work, work with the tools as in any session.")
DECOMPOSING = ("This session decomposes the node: split it into subproblems with decompose (split_program true: "
               "the current program, split as it is, to find the part that is wrong), then write its program applying "
               "them, until it passes its examples; then done.")
DECOMPOSITION = """- A node with no program is planned first (`plan`): name its parts, and decide whether to split it into
  subproblems. Split when two or more parts can each be stated and tested alone (a structure computed from the
  input, a guess, a check, an objective), when the same logic applies twice (rows and columns), or when a general
  problem sits inside the node (reachability, a Latin square, a path): each subproblem is solved and tested alone, in
  a session of its own, and becomes a template that this tree and others apply again; the node's program then
  applies them and connects them. One block of rules for several such parts is harder to debug and cannot be
  reused. Write one program when it is short and says one thing.
- When drafts keep failing and you cannot see where, `decompose` the program as it is (split_program): the part
  that fails its own examples is the wrong one.
"""  # in the system prompt, when the node may be split ($decomposition)
STOPPED = ("This session was stopped, and goes on now where it was (the turns start again). The draft is as it "
           "was; its results now:")


def last_conversation(root: Node) -> Path | None:
    """The conversation of the tree written last, when its session may go on (it did not end with done or ask)."""
    found = [f for f in root.path.rglob(f"conversations/*{CONVERSATION_SUFFIXES[0]}") if f.name[:3].isdigit()]
    last = max(found, key=lambda f: f.stat().st_mtime, default=None)
    return last if last is not None and (load_conversation(last).get("ended") or "") in RESUMABLE else None


class Session:
    def __init__(self, llm: Ollama | None, display: Display | None = None, turns: int = 0, depth: int = DEPTH,
                 deadline: float | None = None, resume: Path | None = None, decompose: str = ""):
        self.llm = llm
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
        """conversations/NNN-session.yaml: the next number of the node's conversations."""
        folder = node.path / "conversations"
        numbers = [int(p.name[:3]) for p in folder.glob("*") if p.suffix in CONVERSATION_SUFFIXES
                   and p.name[:3].isdigit()] if folder.exists() else []
        return f"conversations/{max(numbers, default=0) + 1:03d}-session.yaml"

    def _close_calls(self, conversation: Conversation) -> None:
        """A conversation stopped between a model's tool calls and their results: each call left gets a result."""
        last = max((i for i, m in enumerate(conversation.messages) if m.get("role") == "assistant"), default=None)
        if last is None:
            return
        answered = sum(1 for m in conversation.messages[last + 1:] if m.get("role") == "tool")
        for call in tool_calls_of(conversation.messages[last])[answered:]:
            self.llm.tool_result(conversation, call, "Not done: the session was stopped before this call.")

    def run(self, node: Node, hint: str = "", level: int = 0, by: str = "the user", task: str = "solve") -> Report:
        """A session on node: its subproblems that are not settled first (each in a session of its own), then the
        node itself, unless it is solved already (and no hint or task asks for more) or waits for a human. task:
        solve, or decompose (tiger decompose: the session splits the node, solved or not)."""
        start = time.monotonic()
        report = Report(node)
        if waiting := tree.waiting_in(node):
            report.ended = "waiting"
            report.reason = f"{waiting.template_name} waits for a human ({waiting.path / tree.QUESTION})"
            return report
        if level < self.depth and not self.late():
            for child in [c for c in node.children if not tree.settled(c)]:
                done = self.run(child, level=level + 1)
                report.children.append(done)
                if done.ended in ("ask", "waiting", "error", "minutes"):
                    report.ended, report.reason = "waiting", done.outcome()
                    return report
        report.lines += tree.reconsider(node)
        if tree.settled(node) and not hint and task == "solve":
            report.ended, report.reason = "done", "already solved"
        else:
            self.session(node, hint, report, level, by, task=task)
        report.lines += tree.share(node)
        report.seconds = time.monotonic() - start
        return report

    def examples(self, node: Node, hint: str = "", count: int = 0) -> Report:
        """A session that writes examples for node from its text (tiger examples): no program, no subproblems."""
        start = time.monotonic()
        report = Report(node)
        self.session(node, hint, report, 0, "the user", task="examples", count=count)
        report.seconds = time.monotonic() - start
        return report

    def chat(self, node: Node, listen: Callable[[], str | None]) -> Report:
        """tiger chat: a session on node with the user, as Claude Code's. listen gives the user's next message (None:
        they leave; "/compact": compact the conversation). The model's turn ends when it answers with text and no
        tool, or calls done or ask; the turns count from each message of the user."""
        start = time.monotonic()
        report = Report(node)
        self.session(node, "", report, 0, "the user", listen=listen)
        report.seconds = time.monotonic() - start
        return report

    def session(self, node: Node, hint: str, report: Report, level: int, by: str, task: str = "solve",
                count: int = 0, listen: Callable[[], str | None] | None = None) -> None:
        folder = scratch(node)
        resumed = self.resume is not None and self.resume.parent == folder
        if resumed:
            name, conversation, self.resume = f"conversations/{self.resume.name}", Conversation.load(self.resume), None
            self._close_calls(conversation)
        else:
            name, conversation = self.conversation_file(node), Conversation()
        report.conversation = name
        self.display.session(node, level, name, ("chat " if listen else "") + ("stopped" if resumed else ""))

        def child_session(child: Node, note: str) -> str:
            if level + 1 > self.depth:
                return f"{child.template_name}: not solved (too deep: a human may run tiger solve on it)."
            done = self.run(child, note, level + 1, by=f"the session on the parent, {node.template_name}")
            report.children.append(done)
            return done.outcome()

        bench = Workbench(node, model=self.llm.settings.model if self.llm else "", conversation=name,
                          run_child=child_session, task=task)
        bench.can_split = ((self.decompose != "never" or task == "decompose") and level < self.depth
                           and task != "examples")  # a session asked to decompose splits whatever the mode
        bench.must_split = bench.can_split and (task == "decompose" or (self.decompose == "always" and level == 0))
        fresh = node.solution is None and not node.children and not saved_draft(node).strip()
        bench.plan_first = bench.can_split and fresh and task != "examples" and not resumed
        system = context.prompt("system", turns=str(self.turns),
                                decomposition=DECOMPOSITION if bench.can_split else "")
        only = EXAMPLE_TOOLS if task == "examples" else None
        if task == "examples" and not resumed:
            text = context.prompt("examples", context=context.describe(node), skills=skills.listing(),
                                  memory=memory.section(node), hint=context.hint_text(hint, by),
                                  count=f"Write at most {count} new examples." if count else "")
        else:
            text = self.opening(node, bench, hint, by, STOPPED if resumed else "")
        tools = bench.offered(only)
        if listen is not None:
            text = text + "\n" + reminder(CHAT)
        over = listen is not None  # chat: the turn is the user's (first: their message joins the opening)
        used = 0  # turns since the last message of the user (all the session's, without a chat)
        try:
            while True:
                if over:  # chat: the model waits for the user
                    over = False
                    conversation.save(node.path / name)
                    said = listen()
                    while said is not None and said.strip() == "/compact":
                        conversation, name = self.compact(node, conversation, name, bench, report)
                        said = listen()
                    if said is None:  # the user leaves
                        report.ended = report.ended or "stopped"
                        break
                    if report.ended == "ask" and (node.path / tree.QUESTION).exists():
                        tree.answered(node, f"in the chat: {said.strip()}")
                    text = "\n\n".join(x for x in (text, said.strip()) if x) or "Go on."
                    used = 0
                if self.late():
                    report.ended = "minutes"
                    break
                if used >= self.turns:
                    if listen is None:
                        report.ended = "turns"
                        break
                    self.note(f"{self.turns} turns since your message: the model waits for you")
                    over = True
                    continue
                used += 1
                report.turns += 1
                report.ended = ""
                last = conversation.calls[-1] if conversation.calls else {}
                self.display.turn(used, self.turns, (last.get("prompt_tokens") or 0) + (last.get("tokens") or 0))
                try:
                    try:
                        message = self.llm.turn(conversation, text, tools, self.display.stream, system=system)
                    except Cut as e:
                        if not e.window:
                            raise
                        conversation, name = self.compact(node, conversation, name, bench, report)
                        message = self.llm.turn(conversation, None, tools, self.display.stream)
                    self.display.answer(message)
                    text = None
                    calls = tool_calls_of(message)
                    if not calls:  # an answer with no tool call: the model is finished, lost its way, or talks
                        if listen is not None:  # to the user, who answers (as in Claude Code)
                            over = True
                            continue
                        self.note("no tool called: the model is reminded to go on with the tools")
                        text = reminder("No tool was called. Go on with the tools: change the draft until it "
                                        "passes every example, then call done; ask when only a human can decide.")
                        continue
                    ending = None
                    for call in calls:
                        self.display.call(call.name, call.arguments)
                        result = bench.call(call.name, call.arguments)
                        self.display.result(call.name, result)
                        self.llm.tool_result(conversation, call, result)
                        if bench.ended:  # done or ask: the calls after it are not made
                            ending = call
                            break
                except KeyboardInterrupt:
                    if listen is None:
                        raise
                    self._close_calls(conversation)  # the calls not made get a result: the conversation goes on
                    text = None
                    self.note("interrupted: say what to do")
                    over = True
                    continue
                now = bench.offered(only)  # a decomposition adds the subproblem tool; a plan made removes plan
                if [t["function"]["name"] for t in now] != [t["function"]["name"] for t in tools]:
                    tools = now
                if bench.ended:
                    report.ended = bench.ended
                    report.reason = str(ending.arguments.get("reason") or ending.arguments.get("question", ""))
                    if listen is None:
                        break
                    bench.ended = ""  # in a chat, done and ask give the turn to the user
                    over = True
                    continue
                if used == self.turns - 1 and listen is None:
                    text = reminder("One turn left: call done if the solution passes every example; else the "
                                    "draft is kept for the next session.")
                conversation.save(node.path / name)  # at each turn: a session killed can go on (--resume)
                if self.full(conversation):  # before the window is reached, as Claude Code compacts
                    if text is not None:  # the reminder goes into the new conversation instead
                        conversation.messages.append({"role": "user", "content": text})
                        text = None
                    conversation, name = self.compact(node, conversation, name, bench, report)
        except TimeUp:
            report.ended = "minutes"
        except LLMError as e:
            report.ended, report.reason = "error", str(e)
        except KeyboardInterrupt:
            report.ended = "stopped"
            raise
        finally:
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

    def opening(self, node: Node, bench: Workbench, hint: str = "", by: str = "the user", went_on: str = "") -> str:
        """The first message of a session: the node, its templates, skills and memory, then what tiger finds now,
        the draft left and the to-do list. went_on: the session goes on from a conversation (stopped: only the
        reminder; compacted: the summary comes with the node)."""
        notes = bench.notes()
        if bench.unsubmitted and not went_on:
            notes.insert(0, "The draft is not the solution: an earlier session left it, and it did no better. Its "
                         "results:\n" + bench.results() + "\nRead it, and go on from it; or start "
                         "again with write.")
        if went_on:
            notes.insert(0, went_on + "\n" + bench.results())
        if (items := todo_items(node)) and any(i.get("status") != "done" for i in items):
            notes.append("Your to-do list, as it was left:\n" + todo_text(items))
        if bench.task == "decompose":
            notes.insert(0, DECOMPOSING)
        elif bench.plan_first and not bench.planned:
            notes.insert(0, "This node has no program yet: plan it first (plan): name its parts, and decide whether "
                            "to split it into subproblems or to write one program."
                            + (" This run decomposes the problem: split it." if bench.must_split else ""))
        if went_on == STOPPED:
            return reminder("\n\n".join(notes) + (context.hint_text(hint, by) if hint else ""))
        notes = skills.pushed(skills.symptoms(node), bench.skills_given) + notes
        text = context.prompt("session", context=context.describe(node), templates=context.catalogue(node),
                              skills=skills.listing(), memory=memory.section(node), hint=context.hint_text(hint, by))
        return text + ("\n" + reminder("\n\n".join(notes)) if notes else "")

    def full(self, conversation: Conversation) -> bool:
        """The last call used most of the context window: time to compact."""
        settings = getattr(self.llm, "settings", None)
        last = conversation.calls[-1] if conversation.calls else {}
        used = (last.get("prompt_tokens") or 0) + (last.get("tokens") or 0)
        return bool(settings and settings.num_ctx) and used >= COMPACT_AT * settings.num_ctx

    def compact(self, node: Node, conversation: Conversation, name: str, bench: Workbench,
                report: Report) -> tuple[Conversation, str]:
        """The conversation summarized by the model, as Claude Code compacts: the old one is saved as it was (ended
        "compacted"), and the session goes on in a new conversation (the next file) that starts with the node as it
        is now and the summary. The draft and the to-do list are kept as they are."""
        self.note("compacting the conversation: the model summarizes it")
        for m in conversation.messages:
            if m.get("role") == "assistant" and not m.get("content") and not m.get("tool_calls"):
                m.setdefault("stopped", "empty")  # a cut answer: not sent to the summary
        brief = Conversation(messages=[_trimmed(m) for m in conversation.messages if "stopped" not in m])
        answer = self.llm.turn(brief, context.prompt("compact"), [], self.display.stream)
        summary = (answer.get("content") or "").strip() or (answer.get("thinking") or "").strip()[-3000:]
        conversation.calls += brief.calls
        conversation.messages.append({"role": "user", "content": "(compacted)", "stopped": "compacted",
                                      "summary": summary})
        conversation.save(node.path / name, "compacted")
        report.compactions += 1
        went_on = (f"The conversation went on too long for the context window, and was compacted: the earlier one "
                   f"is {name}. Your summary of it:\n\n{summary}\n\nThe draft is as it was; its results now:")
        fresh = Conversation(messages=[conversation.messages[0],
                                       {"role": "user", "content": self.opening(node, bench, went_on=went_on)}])
        name = self.conversation_file(node)
        bench.conversation = name
        fresh.save(node.path / name)
        return fresh, name

    def compact_file(self, file: Path) -> Path:
        """`tiger compact`: the conversation in file compacted, so that --resume goes on from its summary."""
        node = Node(file.parent.parent)
        report = Report(node)
        conversation = Conversation.load(file)
        self._close_calls(conversation)
        _, name = self.compact(node, conversation, f"conversations/{file.name}", Workbench(node), report)
        return node.path / name


TRIMMED = 1500  # characters of a long text in the conversation sent to be summarized


def _cut(text: str) -> str:
    return text if len(text) <= TRIMMED else text[:TRIMMED // 2] + "\n... (cut) ...\n" + text[-TRIMMED // 2:]


def _trimmed(message: dict) -> dict:
    """A message as sent to be summarized: long texts cut in the middle, so that a full conversation still fits."""
    found = {k: v for k, v in message.items() if k != "thinking"}
    if isinstance(found.get("content"), str) and message.get("role") != "system":
        found["content"] = _cut(found["content"])
    if found.get("tool_calls"):
        found["tool_calls"] = [{**c, "function": {**c.get("function", {}), "arguments": {
            k: _cut(v) if isinstance(v, str) else v for k, v in (c.get("function", {}).get("arguments") or {}).items()}
            if isinstance(c.get("function", {}).get("arguments"), dict) else c.get("function", {}).get("arguments")}}
            for c in found["tool_calls"]]
    return found
