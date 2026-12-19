"""tiger for Claude Code (tiger/claude_code.py): the plugin, and its hooks on Claude Code's events."""

import json

import pytest
import yaml

from tiger import claude_code
from tiger.node import Node, init


@pytest.fixture(autouse=True)
def private_state(tmp_path, monkeypatch):
    """What the hooks remember goes to a temporary folder of the test."""
    monkeypatch.setattr(claude_code.tempfile, "gettempdir", lambda: str(tmp_path / "state"))
    (tmp_path / "state").mkdir()


def problem(tmp_path, solution: str | None) -> Node:
    n = init(tmp_path / "n", "N", ["p/1"], ["a/1"])
    (n.path / "examples" / "e.in.lp").write_text("p(1). p(2).\n")
    (n.path / "examples" / "e.expect.yaml").write_text(yaml.safe_dump({"all": ["a(1). a(2)."]}))
    if solution is not None:
        n.write_solution(solution)
    return n


def edited(n: Node, session: str = "s") -> dict:
    event = {"session_id": session, "cwd": str(n.path), "tool_name": "Edit",
             "tool_input": {"file_path": str(n.path / "solution.lp")}}
    return json.loads(claude_code.hook("post-edit", json.dumps(event)) or "{}")


def stopping(n: Node, session: str = "s") -> dict:
    return json.loads(claude_code.hook("stop", json.dumps({"session_id": session, "cwd": str(n.path)})) or "{}")


def test_the_plugin_has_hooks_and_skills(tmp_path):
    folder = claude_code.write_plugin(tmp_path / "plugin")
    assert json.loads((folder / ".claude-plugin" / "plugin.json").read_text())["name"] == claude_code.PLUGIN
    hooks = json.loads((folder / "hooks" / "hooks.json").read_text())["hooks"]
    assert hooks["PostToolUse"][0]["hooks"][0]["command"] == "tiger hook post-edit"
    assert hooks["Stop"][0]["hooks"][0]["command"] == "tiger hook stop"
    skill = (folder / "skills" / "templates" / "SKILL.md").read_text()
    front = yaml.safe_load(skill.split("---")[1])
    assert front["name"] == "templates" and front["description"]
    assert "`tiger templates . NAME`" in skill and "draft: false" not in skill


def test_tool_names_become_commands():
    assert claude_code.as_commands("`run` it alone (`draft: false`) on a small input") == \
        "run it alone (`tiger run . FILE INPUT`) on a small input"
    assert claude_code.as_commands("`find_templates` finds the others") == \
        "`tiger templates . --search WORDS` finds the others"


def test_after_an_edit_the_results_come_back(tmp_path):
    n = problem(tmp_path, "a(X) :- p(X), X > 1.\n")
    said = edited(n)["hookSpecificOutput"]
    assert said["hookEventName"] == "PostToolUse"
    assert "0 of 1 examples pass" in said["additionalContext"]
    n.write_solution("a(X) :- p(X).\n")
    assert "all 1 examples pass" in edited(n)["hookSpecificOutput"]["additionalContext"]


def test_an_error_comes_back_with_its_line(tmp_path):
    n = problem(tmp_path, "a(X) :- q(Y).\n")
    assert "It does not run" in edited(n)["hookSpecificOutput"]["additionalContext"]


def test_other_files_are_not_checked(tmp_path):
    n = problem(tmp_path, "a(X) :- p(X).\n")
    event = {"session_id": "s", "cwd": str(n.path), "tool_input": {"file_path": str(n.path / "scratch" / "t.lp")}}
    assert claude_code.hook("post-edit", json.dumps(event)) == ""


def test_stop_is_refused_while_an_example_fails(tmp_path):
    n = problem(tmp_path, None)
    assert stopping(n)["decision"] == "block"  # nothing written yet
    n.write_solution("a(1).\n")
    refused = stopping(n)
    assert refused["decision"] == "block" and "1 of 1 examples fail" in refused["reason"]
    n.write_solution("a(X) :- p(X).\n")
    assert stopping(n) == {}


def test_stop_is_refused_a_few_times_at_most(tmp_path):
    n = problem(tmp_path, "a(1).\n")
    for _ in range(claude_code.STOPS):
        assert stopping(n, "t")["decision"] == "block"
    assert stopping(n, "t") == {}
    assert stopping(n, "other")["decision"] == "block"  # another session counts its own


def test_stop_outside_a_problem_folder_is_free(tmp_path):
    assert json.loads(claude_code.hook("stop", json.dumps({"cwd": str(tmp_path)})) or "{}") == {}
