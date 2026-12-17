"""A session stopped: the draft is kept, and --resume goes on with the conversation."""

import shutil

import pytest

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

    def turn(self, conversation, text, tools, progress=None, system=None):
        if self.turns and self.turns[0] is None:
            self.turns.pop(0)
            raise KeyboardInterrupt
        return super().turn(conversation, text, tools, progress, system)


def test_a_new_session_starts_from_the_draft_left_and_says_so(guess):
    with pytest.raises(KeyboardInterrupt):
        Session(Stop([("write", {"program": "p(X)."})], None), turns=5).run(guess)  # it does not run: kept, not recorded
    assert (guess.path / DRAFT).read_text().strip() == "p(X)." and guess.solution is None
    saved = load_conversation(guess.path / "conversations" / "001-session.yaml")
    assert saved["ended"] == "stopped" and saved["messages"][-1]["role"] == "tool"
    llm = Tools([("edit", {"old_text": "p(X).", "new_text": GOOD.strip()})], [("done", {"reason": "ok"})])
    report = Session(llm, turns=5).run(guess)  # not resumed: a new conversation, from the draft
    assert report.ended == "done" and report.conversation == "conversations/002-session.yaml"
    assert "The draft is not the solution: an earlier session left it" in llm.questions[0]
    assert not (guess.path / DRAFT).exists()  # done: no draft to go on with


def test_resume_goes_on_with_the_conversation(guess):
    with pytest.raises(KeyboardInterrupt):
        Session(Stop([("write", {"program": LOOSE}), ("read", {})], None), turns=5).run(guess)
    found = last_conversation(guess)
    assert found is not None and found.name == "001-session.yaml"
    llm = Tools([("edit", {"old_text": LOOSE.strip(), "new_text": GOOD.strip()})],
                [("submit", {"reason": "r"})], [("done", {"reason": "ok"})])
    report = Session(llm, turns=5, resume=found).run(guess)
    assert report.ended == "done" and report.conversation == "conversations/001-session.yaml"
    assert "This session was stopped, and goes on now" in llm.questions[0] and "1 of 2 examples pass" in llm.questions[0]
    saved = load_conversation(found)
    roles = [m["role"] for m in saved["messages"]]
    assert roles[:3] == ["system", "user", "assistant"] and roles.count("system") == 1 and saved["ended"] == "done"
    assert last_conversation(guess) is None  # it ended with done: nothing to resume


def test_resume_answers_the_calls_left_without_a_result(guess):
    with pytest.raises(KeyboardInterrupt):
        Session(Stop([("write", {"program": LOOSE})], None), turns=5).run(guess)
    file = guess.path / "conversations" / "001-session.yaml"
    from tiger.llm import Conversation
    conversation = Conversation.load(file)
    conversation.messages.append({"role": "assistant", "content": "",
                                  "tool_calls": [{"function": {"name": "read", "arguments": {}}}]})
    conversation.save(file)  # killed after the model's call, before its result: ended ""
    llm = Tools([("done", {"reason": "x"})], "stop", "stop", "stop", "stop")
    Session(llm, turns=2, resume=last_conversation(guess)).run(guess)
    messages = load_conversation(file)["messages"]
    called = next(i for i, m in enumerate(messages) if m.get("tool_calls") and m["tool_calls"][0]["function"]["name"] == "read")
    assert messages[called + 1] == {"role": "tool", "content": "Not done: the session was stopped before this call.",
                                    "tool_name": "read"}
