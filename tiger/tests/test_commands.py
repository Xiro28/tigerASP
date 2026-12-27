"""Commands for the tools that make sense by hand: examples, template, templates --search, skills, draft, blame
--write."""

import shutil

from tiger import cli
from tiger.node import Node
from tiger.session import Session
from tiger.tests.test_cli import DEMO, run
from tiger.tests.test_session import GOOD, LOOSE, Tools
from tiger.tools import EXAMPLE_TOOLS, DRAFT, Workbench

PAIR = {"name": "pair", "input": "node(1..2). edge(1,2). edge(2,1).", "expect": {"all": ["cycle(1,2). cycle(2,1)."]}}
LOOP = {"name": "self_loop", "input": "node(1). edge(1,1).", "expect": {"all": ["cycle(1,1)."]}}


def guess(tmp_path, solution=True) -> Node:
    ignore = ["attempts*", "conversations"] + ([] if solution else ["solution.lp"])
    shutil.copytree(DEMO / "sub" / "guess", tmp_path / "guess", ignore=shutil.ignore_patterns(*ignore))
    return Node(tmp_path / "guess")


def test_an_examples_session_writes_examples_and_nothing_else(tmp_path):
    node = guess(tmp_path)
    llm = Tools([("todo", {"items": [{"text": "a 2-cycle", "status": "in_progress"}]}),
                 ("add_examples", {"examples": [PAIR, {"name": "Bad name"}], "reason": "two nodes"})],
                [("done", {"reason": "every requirement has one"})])
    report = Session(llm, turns=5).examples(node, hint="small graphs", count=2)
    assert report.ended == "done" and report.examples == ["pair"]
    assert llm.offered[0] == list(EXAMPLE_TOOLS)  # no write, submit, decompose
    first = llm.questions[0]
    assert first.startswith("Write examples for this node with `add_examples`, and nothing else") and "Write at most 2 new examples." in first
    assert "Hint from the user: small graphs" in first and "# Node guess (the root of the tree)" in first
    assert (node.path / "examples" / "pair.in.lp").exists() and "pair" in {e.name for e in node.examples}


def test_the_examples_command(tmp_path, monkeypatch):
    node = guess(tmp_path)
    llm = Tools([("add_examples", {"examples": [PAIR, LOOP], "reason": "r"})], [("done", {"reason": "ok"})])
    monkeypatch.setattr(cli, "session_for", lambda model, status, turns=None, resume=None, decompose="", auto=False: Session(llm, turns=5))
    out = run("examples", node.path)
    assert "written: pair, self_loop" in out and "pair" in out and "self_loop" in out  # then the check table
    llm.turns = [[("done", {"reason": "nothing to add"})]]
    assert "no example written" in run("examples", node.path)


def test_template_skills_and_search_commands(tmp_path):
    node = guess(tmp_path)
    assert "@dumbo/reachable nodes" in run("templates", node.path, "@dumbo/reachable nodes")
    assert "__apply_template__" in run("templates", node.path, "@dumbo/reachable nodes")
    out = run("skills")
    assert "grounding (pushed: timeout)" in out and "planning:" in out
    assert run("skills", "planning").startswith("# Planning")
    found = run("templates", node.path, "--search", "nodes reached from a start")
    assert found.startswith("The best matches, first:") and "@dumbo/reachable nodes" in found and "debug" not in found


def test_the_draft_command(tmp_path):
    node = guess(tmp_path, solution=False)
    assert "no draft" in run("draft", node.path)
    Workbench(node).write(GOOD)  # recorded by tiger: the draft is the solution
    assert "no draft" in run("draft", node.path)
    Workbench(node).write(LOOSE)  # worse: kept as the draft only
    out = run("draft", node.path)
    assert LOOSE.strip() in out and "1 of 2 examples pass" in out and node.solution == GOOD
    out = run("draft", node.path, "--submit")
    assert "Recorded as attempt 2: 1 of 2 examples pass. The solution stays attempt 1" in out
    assert "<system-reminder>" not in out and node.solution == GOOD and (node.path / DRAFT).exists()


def test_blame_write(tmp_path):
    from tiger.tests.test_blame import SHORT_SIGHTED
    shutil.copytree(DEMO, tmp_path / "h")
    root = tmp_path / "h"
    assert "no counterexample to write" in run("blame", root, "--write")
    (root / "sub" / "connected" / "solution.lp").write_text(SHORT_SIGHTED)
    assert "`tiger blame --write` writes it" in run("blame", root)
    assert "from_parent_square" in run("blame", root, "--write")
    assert (root / "sub" / "connected" / "examples" / "from_parent_square.in.lp").exists()


def test_ping_says_whether_the_model_thinks():
    from tiger.cli import think_text
    assert think_text(None, ["completion", "tools", "thinking"]).startswith("on, the model's default")
    assert think_text(None, ["completion"]) == "off, the model cannot think"
    assert think_text(None, []) == "the server's default"
    assert think_text(False, ["thinking"]) == "off" and think_text("low", []) == "low"
