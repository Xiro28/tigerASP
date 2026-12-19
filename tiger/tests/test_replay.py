"""tiger replay: the calls of a saved session made again by tiger as it is now, on a copy of the tree."""

import pytest
from typer.testing import CliRunner

from tiger import cli, replay
from tiger.session import Session
from tiger.tests.test_session import GOOD, LOOSE, Tools, guess  # noqa: F401 (fixture)
from tiger.tools import Workbench


def session(node):
    llm = Tools([("write", {"program": LOOSE})],
                [("edit", {"old_text": "{ cycle(X,Y) : edge(X,Y) }.", "new_text": GOOD.strip()})],
                [("done", {"reason": "it passes"})])
    Session(llm, turns=10).run(node)
    return node.path / "_tiger/.trace/conversations" / "001-session.yaml"


def test_a_session_replayed_by_the_same_tiger_answers_the_same_on_the_node_as_it_found_it(guess):
    saved = session(guess)
    before = (guess.path / "_tiger/.trace/attempts.md").read_text()
    steps = replay.replay(saved)
    assert [s.tool for s in steps] == ["write", "edit", "done"] and not any(s.changed for s in steps)
    assert steps[0].after.startswith("The draft has 1 lines. 1 of 2 examples pass. Recorded as attempt 1")  # fresh
    assert (guess.path / "_tiger/.trace/attempts.md").read_text() == before  # the tree is not touched
    assert replay.replay(saved, as_is=True)[0].after.startswith("The draft has 1 lines. 1 of 2 examples pass.")


def test_a_changed_rule_shows_in_the_calls_it_touches(guess, monkeypatch):
    saved = session(guess)
    monkeypatch.setattr(Workbench, "done", lambda self, reason="", report="": "Not done: a new rule.")
    steps = replay.replay(saved)
    assert [s.number for s in steps if s.changed] == [3] and steps[2].after == "Not done: a new rule."
    result = CliRunner().invoke(cli.app, ["replay", str(saved)])
    assert result.exit_code == 1 and "1 of 3 answers changed; the first at call 3 (done)" in result.output
    assert "now:  Not done: a new rule." in result.output


def test_a_verdict_is_the_first_line_and_the_problems_listed():
    said = "Not planned: fix all of these.\n- rows has more than 3 steps, so it is a subproblem\ndetails\n- in no part: R2"
    assert replay.verdict(said) == ("Not planned: fix all of these.\n- rows has more than 3 steps, so it is a "
                                    "subproblem\n- in no part: R2")
    assert replay.verdict(said) != replay.verdict(said.replace("R2", "R3"))
    assert replay.verdict("Done.\n(12 seconds)") == replay.verdict("Done.\n(15 seconds)")


def test_an_older_conversation_is_not_replayed(tmp_path):
    old = tmp_path / "n" / "_tiger/.trace/conversations" / "001-session.yaml"
    old.parent.mkdir(parents=True)
    old.write_text("messages: []\n")
    with pytest.raises(ValueError, match="cannot be replayed"):
        replay.calls(old)
