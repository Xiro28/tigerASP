"""tiger chat: one conversation with the user, as in Claude Code. The model's turn ends with text and no tool, done
or ask; the user's next message goes into the same conversation."""

import shutil

import yaml

from tiger import cli, tree
from tiger.node import Node
from tiger.session import Session
from tiger.tests.test_cli import DEMO, run
from tiger.tests.test_session import GOOD, LOOSE, Tools


def guess(tmp_path) -> Node:
    shutil.copytree(DEMO / "sub" / "guess", tmp_path / "guess",
                    ignore=shutil.ignore_patterns("attempts*", "conversations", "solution.lp"))
    return Node(tmp_path / "guess")


def user(*messages):
    """The user: these messages, then they leave."""
    said = list(messages)
    return lambda: said.pop(0) if said else None


def conversation(node: Node) -> list[dict]:
    files = sorted((node.path / "_tiger/.trace/conversations").glob("0*.yaml"))
    assert len(files) == 1  # one conversation, the whole chat
    return yaml.safe_load(files[0].read_text())["messages"]


def test_text_ends_the_turn_and_the_next_message_goes_on(tmp_path):
    node = guess(tmp_path)
    model = Tools("I would guess one successor per node. Shall I write it?",
                  [("write", {"program": LOOSE})],
                  "It accepts too much: the second example fails.",
                  [("edit", {"old_text": LOOSE.strip(), "new_text": GOOD.strip()}),
                   ("done", {"reason": "both pass"})],
                  "The second rule keeps one edge into each node.")
    report = Session(model, turns=5).chat(node, user("what is your plan?", "yes", "fix it", "why the second rule?"))
    assert report.turns == 5 and report.ended == "stopped"  # the user left after the last answer
    assert node.solution == GOOD
    first = model.questions[0]
    assert "You work with the user in a chat" in first and first.rstrip().endswith("what is your plan?")
    assert model.questions[1:] == ["yes", "fix it", "why the second rule?"]  # no reminder to call a tool
    said = [p["content"] for m in conversation(node) if m["kind"] == "response" for p in m["parts"]
            if p["part_kind"] == "text"]
    assert said[-1] == "The second rule keeps one edge into each node."


def test_done_gives_the_turn_back_and_the_chat_ends_done(tmp_path):
    node = guess(tmp_path)
    model = Tools([("write", {"program": GOOD}), ("done", {"reason": "both pass"})])
    report = Session(model, turns=5).chat(node, user(""))
    assert report.ended == "done" and report.reason == "both pass"
    assert model.questions[0].rstrip().endswith("</system-reminder>")  # an empty message: the opening alone


def test_ask_is_answered_in_the_chat(tmp_path):
    node = guess(tmp_path)
    model = Tools([("ask", {"blocker": "ambiguous", "question": "May a node have no successor?"})],
                  "Then every node has one.")
    report = Session(model, turns=5).chat(node, user("go", "no, every node has one"))
    assert report.ended == "stopped" and not tree.waiting(node)
    assert model.questions[-1] == "no, every node has one"


def test_turns_count_from_each_message(tmp_path):
    node = guess(tmp_path)
    model = Tools(*[[("read", {})]] * 3, "done reading", "stopped")
    report = Session(model, turns=2).chat(node, user("read it", "go on", "stop"))
    assert report.turns == 5 and model.questions[1:] == ["go on", "stop"]  # 2 turns, then it waits for the user


def test_the_chat_command(tmp_path, monkeypatch):
    node = guess(tmp_path)
    model = Tools("Hello: what should I do?", [("write", {"program": GOOD})], "Written; it passes.")
    monkeypatch.setattr(cli, "session_for", lambda model_, shown, turns=None, resume=None, decompose="", auto=False: Session(model, shown, 5))
    out = run("chat", node.path, input="/help\n/nothing\nhi\nwrite it\n/draft\n/exit\n")
    assert "/compact           summarize the conversation" in out and "unknown command /nothing" in out
    assert "Hello: what should I do?" in out and "● write" in out and "Written; it passes." in out
    assert "- two_loops: pass" in out  # /draft: the draft and its results
    assert model.questions[1] == "write it" and len(model.turns) == 0 and "╰ stopped after 3 turns" in out
    out = run("chat", node.path, "--resume", input="")
    assert "resuming _tiger/.trace/conversations/001-session.yaml" in out


def test_decompose_in_the_chat_asks_the_model_to_split(tmp_path, monkeypatch):
    node = guess(tmp_path)
    model = Tools("Splitting it.")
    monkeypatch.setattr(cli, "session_for", lambda model_, shown, turns=None, resume=None, decompose="", auto=False: Session(model, shown, 5))
    out = run("chat", node.path, input="/help\n/decompose by rows and columns\n/exit\n")
    assert "/decompose [TEXT]" in out
    assert model.questions[0].endswith(cli.CHAT_DECOMPOSE + " by rows and columns")


def test_split_in_the_chat_asks_the_model_to_split_the_program_as_it_is(tmp_path, monkeypatch):
    node = guess(tmp_path)
    model = Tools("Splitting the program.")
    monkeypatch.setattr(cli, "session_for", lambda model_, shown, turns=None, resume=None, decompose="", auto=False: Session(model, shown, 5))
    out = run("chat", node.path, input="/help\n/split the counts apart\n/exit\n")
    assert "/split [TEXT]" in out
    assert model.questions[0].endswith(cli.CHAT_SPLIT + " the counts apart") and "split_program true" in cli.CHAT_SPLIT
    assert cli.chat_command(node.path, "/split")[0] == "send" and cli.chat_sends("/splitting") is None
