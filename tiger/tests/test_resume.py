"""A session stopped: the draft is kept, and --resume goes on with the conversation."""

import shutil

import pytest
from pydantic_ai.messages import ModelResponse, ToolCallPart

from tiger.display import Display
from tiger.llm import load_conversation
from tiger.node import Node
from tiger.session import Session, last_conversation
from tiger.tests.test_session import DEMO, GOOD, LOOSE, Tools
from tiger.tools import DRAFT


@pytest.fixture
def guess(tmp_path) -> Node:
    shutil.copytree(DEMO / "sub" / "guess", tmp_path / "guess", ignore=shutil.ignore_patterns("attempts*", "solution.lp"))
    return Node(tmp_path / "guess")


class Stop(Tools):
    """Stops (as Ctrl-C does) at the turn whose plan is None."""

    def next_turn(self, messages, info):
        if self.turns and self.turns[0] is None:
            self.turns.pop(0)
            raise KeyboardInterrupt
        return super().next_turn(messages, info)


def test_a_new_session_starts_from_the_draft_left_and_says_so(guess):
    with pytest.raises(KeyboardInterrupt):
        Session(Stop([("write", {"program": "p(X)."})], None), turns=5).run(guess)  # it does not run: kept, not recorded
    assert (guess.path / DRAFT).read_text().strip() == "p(X)." and guess.solution is None
    saved = load_conversation(guess.path / "_tiger/.trace/conversations" / "001-session.yaml")
    assert saved["ended"] == "stopped" and [p["part_kind"] for p in saved["messages"][-1]["parts"]] == ["tool-return"]
    llm = Tools([("edit", {"old_text": "p(X).", "new_text": GOOD.strip()})], [("done", {"reason": "ok"})])
    report = Session(llm, turns=5).run(guess)  # not resumed: a new conversation, from the draft
    assert report.ended == "done" and report.conversation == "_tiger/.trace/conversations/002-session.yaml"
    assert "The draft is not the solution: an earlier session left it" in llm.questions[0]
    assert not (guess.path / DRAFT).exists()  # done: no draft to go on with


def test_resume_goes_on_with_the_conversation(guess):
    with pytest.raises(KeyboardInterrupt):
        Session(Stop([("write", {"program": LOOSE}), ("read", {})], None), turns=5).run(guess)
    found = last_conversation(guess)
    assert found is not None and found.name == "001-session.yaml"
    llm = Tools([("edit", {"old_text": LOOSE.strip(), "new_text": GOOD.strip()})],
                [("read", {})], [("done", {"reason": "ok"})])
    report = Session(llm, turns=5, resume=found).run(guess)
    assert report.ended == "done" and report.conversation == "_tiger/.trace/conversations/001-session.yaml"
    assert "This session was stopped, and goes on now" in llm.questions[0] and "1 of 2 examples pass" in llm.questions[0]
    saved = load_conversation(found)
    kinds = [m["kind"] for m in saved["messages"]]
    assert kinds[:3] == ["request", "response", "request"] and saved["system"] and saved["ended"] == "done"
    assert last_conversation(guess) == found  # it ended with done: --resume still goes on with it


class Shown(Display):
    """Keeps what a session shows of a conversation gone on with."""

    def __init__(self):
        self.went_on, self.past = [], []

    def session(self, node, level, conversation, went_on=""):
        self.went_on.append(went_on)

    def history(self, messages):
        self.past.append(list(messages))


def test_resume_goes_on_with_a_conversation_that_ended_with_done(guess):
    llm = Tools([("write", {"program": GOOD})], [("done", {"reason": "ok"})])
    assert Session(llm, turns=5).run(guess).ended == "done"
    found = last_conversation(guess)
    assert found is not None and load_conversation(found)["ended"] == "done"
    before = len(load_conversation(found)["messages"])
    shown = Shown()
    llm = Tools([("done", {"reason": "still ok"})])
    report = Session(llm, display=shown, turns=3, resume=found).run(guess, "also say why")
    assert report.ended == "done" and report.conversation == "_tiger/.trace/conversations/001-session.yaml"
    assert shown.went_on == ["done"] and len(shown.past) == 1 and len(shown.past[0]) == before  # shown first
    assert "This session ended with done, and goes on now" in llm.questions[0] and "also say why" in llm.questions[0]
    assert len(load_conversation(found)["messages"]) > before  # the same file, longer


def test_resume_answers_the_calls_left_without_a_result(guess):
    with pytest.raises(KeyboardInterrupt):
        Session(Stop([("write", {"program": LOOSE})], None), turns=5).run(guess)
    file = guess.path / "_tiger/.trace/conversations" / "001-session.yaml"
    from tiger.llm import Conversation
    conversation = Conversation.load(file)
    conversation.messages.append(ModelResponse(parts=[ToolCallPart("read", {}, tool_call_id="c9")]))
    conversation.save(file)  # killed after the model's call, before its result: ended ""
    llm = Tools([("done", {"reason": "x"})], "stop", "stop", "stop", "stop")
    Session(llm, turns=2, resume=last_conversation(guess)).run(guess)
    messages = load_conversation(file)["messages"]
    called = next(i for i, m in enumerate(messages) if m["parts"][0].get("tool_call_id") == "c9")
    answer = messages[called + 1]["parts"][0]
    assert answer["part_kind"] == "tool-return" and answer["tool_call_id"] == "c9"
    assert answer["content"] == "Not done: the session was stopped before this call." and answer["tool_name"] == "read"


class Writes(Display):
    """The user's messages on tiger solve's screen: given at the turns named (the first is 1)."""

    def __init__(self, at: dict[int, str]):
        self.at, self.asked = at, 0

    def heard(self):
        self.asked += 1
        return [self.at[self.asked]] if self.asked in self.at else []


def test_a_message_written_while_the_model_works_reaches_it_at_its_next_turn(guess):
    llm = Tools([("write", {"program": LOOSE})], [("edit", {"old_text": LOOSE.strip(), "new_text": GOOD.strip()})],
                [("done", {"reason": "ok"})])
    report = Session(llm, display=Writes({2: "use a count per node"}), turns=5).run(guess)
    assert report.ended == "done"
    assert "The user wrote, while you worked:\n> use a count per node" in llm.questions[1]
    assert not any("use a count" in q for i, q in enumerate(llm.questions) if i != 1)


def test_a_message_written_as_the_model_calls_done_keeps_the_session_going(guess):
    llm = Tools([("write", {"program": GOOD})], [("done", {"reason": "ok"})], [("done", {"reason": "still ok"})])
    report = Session(llm, display=Writes({3: "say why it is right"}), turns=5).run(guess)
    assert report.ended == "done" and report.reason == "still ok"
    assert "say why it is right" in llm.questions[-1] and "You had called done" in llm.questions[-1]


def _conversation(node: Node, name: str, at: float):
    """A stopped conversation of node, written at the time at."""
    import os
    file = node.path / "_tiger/.trace/conversations" / name
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text("format: 2\nended: stopped\nmessages: []\n")
    os.utime(file, (at, at))
    return file


def test_resume_takes_the_session_that_delegated_the_ones_stopped_with_it(tmp_path):
    shutil.copytree(DEMO, tmp_path / "demo")
    root = Node(tmp_path / "demo")
    child = root.children[0]
    outer = _conversation(root, "002-session.yaml", 1000.0)
    _conversation(child, "001-session.yaml", 1000.3)  # delegated, stopped with it a moment later
    assert last_conversation(root) == outer
    later = _conversation(child, "002-session.yaml", 1100.0)  # a session of its own, later
    assert last_conversation(root) == later


def test_a_resumed_session_goes_on_first_and_a_subproblem_beside_others_keeps_its_own(tmp_path, monkeypatch):
    shutil.copytree(DEMO, tmp_path / "demo")
    root = Node(tmp_path / "demo")
    ran = []

    async def session(self, node, *args, **kwargs):
        ran.append((node.path.name, self.resume is not None and self.resume.parent.parent.parent.parent == node.path))
    monkeypatch.setattr(Session, "session", session)
    monkeypatch.setattr("tiger.tree.settled", lambda node: False)  # every subproblem open
    resumed = Session(Tools(), turns=1, resume=_conversation(root, "001-session.yaml", 1000.0))
    resumed.run(root)
    assert ran == [(root.path.name, True)]  # not its subproblems first: the session they were delegated by goes on
    child = root.children[0]
    on = Session(Tools(), turns=1, resume=_conversation(child, "001-session.yaml", 2000.0))
    assert on.beside_on(root.children[1]).resume is None and on.resume is not None
    beside = on.beside_on(child)
    assert beside.resume is not None and on.resume is None
