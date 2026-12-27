"""The to-do list, the memory of a tree, and compaction: as Claude Code's TodoWrite, CLAUDE.md and /compact."""

import shutil

import pytest
from typer.testing import CliRunner

from tiger import cli, memory
from tiger.llm import Cut, Settings, load_conversation
from tiger.node import Node
from tiger.session import Session, last_conversation
from tiger.tests.test_session import DEMO, GOOD, LOOSE, Tools
from tiger.tools import TODO, Workbench, todo_items

runner = CliRunner()


@pytest.fixture
def guess(tmp_path) -> Node:
    shutil.copytree(DEMO / "sub" / "guess", tmp_path / "guess", ignore=shutil.ignore_patterns("attempts*", "solution.lp"))
    return Node(tmp_path / "guess")


class Counted(Tools):
    """Tools whose every call uses `used` tokens of a context window of `window`; a turn planned as Cut is cut by
    the window."""

    def __init__(self, *turns, used=10, window=1000):
        super().__init__(*turns)
        self.used = used
        self.settings = Settings(model="scripted", url="", num_ctx=window)

    async def turn(self, agent, conversation, text, deps, progress=None, answered=None):
        if self.turns and self.turns[0] is Cut:
            self.turns.pop(0)
            raise Cut("cut by the window", window=True)
        turn = await super().turn(agent, conversation, text, deps, progress, answered)
        conversation.calls[-1].update(prompt_tokens=self.used, tokens=5)
        return turn


def test_the_todo_list_is_kept_with_the_node(guess):
    bench = Workbench(guess)
    said = bench.todo([{"text": "one edge out", "status": "done"}, {"text": "one edge in", "status": "in_progress"},
                       {"text": "connected", "status": "pending"}])
    assert said == "The to-do list:\n[x] one edge out\n[>] one edge in\n[ ] connected"
    assert [i["text"] for i in todo_items(guess)] == ["one edge out", "one edge in", "connected"]
    assert "Not saved" in bench.todo([{"text": "x", "status": "maybe"}])
    assert "More than one item is in progress" in bench.todo([{"text": "a", "status": "in_progress"},
                                                              {"text": "b", "status": "in_progress"}])
    llm = Tools([("done", {"reason": "x"})], "stop", "stop")
    Session(llm, turns=2).run(guess)
    assert "Your to-do list, as it was left:\n[>] a\n[>] b" in llm.questions[0]
    out = runner.invoke(cli.app, ["show", str(guess.path)]).output
    assert "[>] a" in out and "to-do" in out


def test_done_removes_the_todo_list(guess):
    Workbench(guess).todo([{"text": "all", "status": "pending"}])
    llm = Tools([("write", {"program": GOOD})], [("done", {"reason": "ok"})])
    assert Session(llm, turns=3).run(guess).ended == "done" and not (guess.path / TODO).exists()


def test_the_memory_of_the_tree_is_in_every_session(tmp_path):
    shutil.copytree(DEMO, tmp_path / "h", ignore=shutil.ignore_patterns("attempts*", "conversations"))
    root = Node(tmp_path / "h")
    guess = Node(root.path / "sub" / "guess")
    said = Workbench(guess).remember("Edges are directed: edge(1,2) does not allow 2 to 1.")
    assert said.startswith("Written to memory.md: - Edges are directed") and "(session on @tiger/guess, " in said
    assert 'No note given' in Workbench(guess).remember("  ")
    out = runner.invoke(cli.app, ["memory", str(root.path), "--add", "Count per node."]).output
    assert "by the user" in out and (root.path / "_tiger/memory.md").read_text().startswith("# Memory")
    llm = Tools([("done", {"reason": "x"})], "stop", "stop")
    Session(llm, turns=2).run(Node(root.path / "sub" / "connected"), hint="again")  # another node of the tree
    # a sibling, isolated: the user's notes, not those of the other parts of the tree
    assert "## Memory of this tree" in llm.questions[0] and "Count per node." in llm.questions[0]
    assert "Edges are directed" not in llm.questions[0]
    assert "Edges are directed" in memory.section(root) and "Edges are directed" in memory.section(guess)
    assert "Count per node. (by the user" in runner.invoke(cli.app, ["memory", str(guess.path)]).output
    root.place("_tiger/memory.md").write_text("# Memory\n" + "".join(f"- note {i}\n" for i in range(800)))
    assert memory.section(root).count("- note") < 800 and "- note 799" in memory.section(root)


def test_a_conversation_near_the_window_is_compacted(guess):
    llm = Counted([("write", {"program": LOOSE})], "Tried a free choice: too loose.",
                  [("edit", {"old_text": LOOSE.strip(), "new_text": GOOD.strip()})],
                  "Fixed with the counts.", [("done", {"reason": "ok"})], used=800, window=1000)
    report = Session(llm, turns=6).run(guess)  # each call uses 80% of the window: compacted after each turn
    assert report.ended == "done" and report.compactions == 2 and report.turns == 3
    assert report.conversation == "_tiger/.trace/conversations/003-session.yaml"
    first = load_conversation(guess.path / "_tiger/.trace/conversations" / "001-session.yaml")
    assert first["ended"] == "compacted" and first["stopped"][-1]["summary"] == "Tried a free choice: too loose."
    second = load_conversation(guess.path / "_tiger/.trace/conversations" / "002-session.yaml")
    opening = second["messages"][0]["parts"][0]["content"]
    assert second["system"] and "# Node guess (the root of the tree)" in opening
    assert "was compacted: the earlier one is _tiger/.trace/conversations/001-session.yaml" in opening
    assert "Your summary of it:\n\nTried a free choice: too loose." in opening and "1 of 2 examples pass" in opening
    assert "The conversation is close to the end of the context window" in llm.questions[1]


def test_an_answer_cut_by_the_window_compacts_and_goes_on(guess):
    llm = Counted([("write", {"program": LOOSE})], Cut, "Wrote a loose choice.",
                  [("edit", {"old_text": LOOSE.strip(), "new_text": GOOD.strip()})],
                  [("done", {"reason": "ok"})])
    report = Session(llm, turns=5).run(guess)
    assert report.ended == "done" and report.compactions == 1
    assert report.conversation == "_tiger/.trace/conversations/002-session.yaml"


def test_compact_a_stopped_conversation_then_resume(guess, monkeypatch):
    llm = Counted([("write", {"program": LOOSE})])
    Session(llm, turns=1).run(guess)  # ends with its turns
    llm.turns = ["Wrote a loose choice; next: the counts."]
    monkeypatch.setattr(cli, "session_for", lambda model, status, turns=None, resume=None, decompose="", auto=False: Session(llm, resume=resume))
    resumed = []
    monkeypatch.setattr(cli, "agent", lambda path, hint, model, turns, resume, *rest, **named: resumed.append(resume))
    assert runner.invoke(cli.app, ["solve", str(guess.path), "--compact"]).exit_code == 2  # only with --resume
    out = runner.invoke(cli.app, ["solve", str(guess.path), "--resume", "--compact"]).output
    assert resumed == [True]
    assert "compacted _tiger/.trace/conversations/001-session.yaml into" in out and "conversations/002-session.yaml" in out
    found = last_conversation(guess)
    assert found.name == "002-session.yaml"
    llm.turns = [[("edit", {"old_text": LOOSE.strip(), "new_text": GOOD.strip()})],
                 [("done", {"reason": "ok"})]]
    assert Session(llm, turns=3, resume=found).run(guess).ended == "done"
    assert "Your summary of it:\n\nWrote a loose choice" in load_conversation(found)["messages"][0]["parts"][0]["content"]
