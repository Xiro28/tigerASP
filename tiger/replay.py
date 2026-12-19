"""Replay: the tool calls of a saved conversation made again, by the code as it is now, and what each answers then
compared with what it answered in the session. A rule of tiger changed (a refusal, a check, a limit) is tried on
real sessions before a benchmark: the calls whose answer changed are the ones the change touches.

The model is not asked: its calls are made as it made them, in order, on a copy of the tree (in a temporary folder;
the tree is not touched). After the first call whose answer changed, the session would have gone another way: the
calls after it are made anyway, and say what the old calls meet now. A subproblem's session is not run: a tool that
starts one (decompose, subproblem) is told it was not.

By default the replayed node starts fresh, as the session found it, as far as its folder tells: what the session
wrote is taken out of the copy (the solution, the attempts, the state, the conversations; the specification,
subproblems, examples and report when the session wrote them). With as_is, the copy is the tree as it is now.
"""

import asyncio
import json
import re
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path

from tiger import state
from tiger.llm import load_conversation
from tiger.node import ATTEMPT_FOLDER, ATTEMPTS, CONVERSATIONS, EXAMPLES, QUESTION, REPORT, SOLUTION, SPEC, SUB, Node, node_of_conversation

WRITTEN = (ATTEMPT_FOLDER, ATTEMPTS, state.FILE, CONVERSATIONS, QUESTION)  # always the session's


@dataclass
class Step:
    """One call of the session: what it answered then (before) and now (after)."""
    number: int
    tool: str
    arguments: dict
    before: str
    after: str

    @property
    def changed(self) -> bool:
        return verdict(self.before) != verdict(self.after)


ITEM_HEAD = 80  # the characters of a listed problem that tell it from another


def verdict(text: str) -> str:
    """What an answer decides: its first line, and the head of each problem it lists ("- ..."), as refusals that
    say several problems at once share their first line (the rest may hold details that change from run to run)."""
    lines = [line.strip() for line in str(text or "").splitlines() if line.strip()]
    if not lines:
        return ""
    return "\n".join([lines[0], *(line[:ITEM_HEAD] for line in lines[1:] if line.startswith("- "))])


def calls(conversation: Path) -> list[tuple[str, dict, str]]:
    """The tool calls of a saved conversation, in order: (tool, arguments, the answer it had); a call with no answer
    (the session stopped) has ''. Only conversations of Pydantic AI's messages (format 2) are read."""
    saved = load_conversation(Path(conversation))
    if saved.get("format") != 2:
        raise ValueError(f"{conversation}: not a conversation of messages (format 2): it cannot be replayed")
    made: list[list] = []  # [tool, arguments, id, answer or None]
    for message in saved.get("messages") or []:
        for part in message.get("parts") or []:
            if part.get("part_kind") == "tool-call":
                args = part.get("args")
                args = json.loads(args) if isinstance(args, str) and args.strip() else (args or {})
                made.append([str(part.get("tool_name")), args, str(part.get("tool_call_id")), None])
            elif part.get("part_kind") == "tool-return":  # the earliest call with its id not answered yet: an id
                # may come again in a later answer of the model
                ident = str(part.get("tool_call_id"))
                call = next((c for c in made if c[2] == ident and c[3] is None), None)
                if call is not None:
                    call[3] = str(part.get("content") or "")
    return [(tool, args, answer or "") for tool, args, _, answer in made]


def node_of(conversation: Path) -> Node:
    """The node a conversation is of."""
    return node_of_conversation(conversation)


def found_attempt(conversation: Path) -> int | None:
    """The attempt that was the node's solution when the session began, as its first prompt says it ("the solution
    (attempt 6) passes ..."); None for a node with none."""
    for message in load_conversation(Path(conversation)).get("messages") or []:
        for part in message.get("parts") or []:
            if part.get("part_kind") == "user-prompt":
                found = re.search(r"Status now: the solution \(attempt (\d+)\)", str(part.get("content")))
                return int(found.group(1)) if found else None
    return None


def _fresh(node: Node, made: list[tuple[str, dict, str]], attempt: int | None = None) -> None:
    """node's folder (in the copy) as the session found it, as far as the calls tell what it wrote: its attempts up
    to attempt (the solution then), none when it had none."""
    tools = {tool for tool, _, _ in made}
    kept = node.path / ATTEMPT_FOLDER / f"{attempt:03d}" if attempt else None
    solution = (kept / SOLUTION).read_text() if kept and (kept / SOLUTION).is_file() else None
    for name in WRITTEN + ((SOLUTION,) if (node.path / ATTEMPT_FOLDER).exists() else ()):
        target = node.path / name
        if name == ATTEMPT_FOLDER and solution is not None:
            for later in (d for d in target.iterdir() if d.is_dir() and d.name.isdigit() and int(d.name) > attempt):
                shutil.rmtree(later)
        elif target.is_dir():
            shutil.rmtree(target)
        elif target.exists():
            target.unlink()
    if solution is not None:
        (node.path / SOLUTION).write_text(solution)
    if "specify" in tools:
        (node.path / SPEC).unlink(missing_ok=True)
    if tools & {"plan", "decompose"} and (node.path / SUB).is_dir():
        shutil.rmtree(node.path / SUB)
    if "done" in tools and node.parent is not None:
        (node.path / REPORT).unlink(missing_ok=True)
    added = {str(e.get("name")) for tool, args, _ in made if tool == "add_examples"
             for e in args.get("examples") or [] if isinstance(e, dict)}
    for name in added:
        for suffix in (".in.lp", ".expect.yaml"):
            (node.path / EXAMPLES / f"{name}{suffix}").unlink(missing_ok=True)


def replay(conversation: Path, task: str = "solve", decompose: str = "", as_is: bool = False) -> list[Step]:
    """The calls of conversation made again on a copy of its tree, each with its answer then and now."""
    from tiger.session import Session
    made = calls(conversation)
    original = node_of(conversation)
    root = original.root
    with tempfile.TemporaryDirectory(prefix="tiger-replay-") as folder:
        copy = Path(folder) / root.path.name
        shutil.copytree(root.path, copy)
        node = Node(copy / original.path.relative_to(root.path))
        if not as_is:
            _fresh(node, made, found_attempt(conversation))
        level, up = 0, node
        while (up := up.parent) is not None:
            level += 1

        async def not_run(child: Node, note: str, alone: bool = True) -> str:
            return f"{child.template_name}: not solved (replay: the sessions of subproblems are not run)."

        session = Session(None, decompose=decompose)
        bench = session.workbench(node, level, task, f"{CONVERSATIONS}/replay.yaml", False, run_child=not_run)

        async def run() -> list[Step]:
            steps = []
            for number, (tool, arguments, before) in enumerate(made, 1):
                bench.ended = ""  # a call after done or ask (in the session: none) is made anyway
                steps.append(Step(number, tool, arguments, before, await bench.acall(tool, arguments)))
            return steps
        return asyncio.run(run())
