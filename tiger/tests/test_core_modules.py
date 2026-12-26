"""The core modules that tiger's agent and the MCP server share (HANDOFF-refactoring.md, phase 2): no agent code in
them, and their functions on small generic programs, called directly."""

import subprocess
import sys

import yaml

from tiger import mistakes, running, steps, workspace
from tiger.node import init

CORE = ("asp", "checks", "lint", "blame", "templates", "library", "problem_lp", "template_use", "running", "mistakes",
        "steps", "workspace", "attempts", "examples")
AGENT = ("tiger.tools", "tiger.session", "tiger.llm", "tiger.tui", "pydantic_ai")


def imported_by(module: str) -> set[str]:
    code = f"import sys, tiger.{module}; print(' '.join(sorted(sys.modules)))"
    return set(subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout.split())


def test_the_core_imports_no_agent():
    for module in CORE:
        assert not imported_by(module) & set(AGENT), module


def test_the_mcp_server_and_the_hook_do_not_import_the_agents_tools():
    for module in ("mcp_server", "claude_code"):
        found = imported_by(module)
        assert "tiger.tools" not in found and "tiger.session" not in found, module


def colouring(tmp_path):
    n = init(tmp_path / "c", "C", ["node/1", "edge/2"], ["color/2"])
    (n.path / "examples" / "pair.in.lp").write_text("node(1..2). edge(1,2).\n")
    (n.path / "examples" / "pair.expect.yaml").write_text(yaml.safe_dump({"models": 6}))
    return n


GOOD = "col(1..3).\n{ color(X,C) : col(C) } = 1 :- node(X).\n:- edge(X,Y), color(X,C), color(Y,C).\n"


def test_running(tmp_path):
    n = colouring(tmp_path)
    assert running.predicates("a, b/2 c") == ["a", "b/2", "c"] and running.predicates("") is None
    assert running.run(n, GOOD, "pair", "col").startswith("4+ answer sets")
    assert running.run(n, GOOD + ":- color(1,1).\n:- color(1,2).\n:- color(1,3).\n", "pair").startswith(
        "No answer set (on example pair).")
    assert running.rejecting(n, GOOD + ":- node(1).\n", "pair") == ["`#false :- node(1).`"]
    n.write_solution(GOOD + ":- edge(1,2).\n")
    assert running.told_apart(n, ["#false :- edge(1,2)."], ["node(1..2). edge(1,2)."]) == [
        ("#false :- edge(1,2).", "node(1..2). edge(1,2).")]


def test_mistakes(tmp_path):
    n = colouring(tmp_path)
    wrong = GOOD + '__apply_template__("@dumbo/reachable nodes", (reach, seen), (link, edge), (start, nowhere)).\n'
    assert mistakes.notes(n, GOOD) == []
    [said] = mistakes.notes(n, wrong)
    assert "reads its start from nowhere, which nothing defines" in said
    assert mistakes.template_roles(n, "@dumbo/reachable nodes")["start"] == ("input", 1)


def test_steps(tmp_path):
    n = colouring(tmp_path)
    st = steps.step_of({"name": "Colours", "does": "the colours", "defines": "col/1", "template": "none"})
    assert st == {"name": "Colours", "does": "the colours", "defines": ["col/1"], "template": ""}
    assert steps.template_name(st) == "colours" and '__output__(col, 1, "what it holds").' in steps.skeleton(st)
    assert steps.view(n, "col(1..3).\n", [st], 0).endswith("- col/1: col(1). col(2). col(3).")
    assert [k for k, _ in steps.doubts(n, "col(1..3).\n", st, set())] == ["local template"]
    block = '__template__("colours").\n__output__(col, 1, "c").\ncol(1..3).\n__end__.\n__apply_template__("colours").\n'
    assert steps.doubts(n, block, st, set()) == []


def test_workspace(tmp_path):
    n = colouring(tmp_path)
    assert workspace.saved_draft(n) == "" and workspace.todo_items(n) == []
    workspace.save_draft(n, "a.\n")
    workspace.save_todo(n, [{"text": "write it", "status": "in_progress"}])
    assert workspace.saved_draft(n) == "a.\n" and workspace.todo_text(workspace.todo_items(n)) == "[>] write it"
    assert (workspace.scratch(n) / ".gitignore").read_text() == "*\n"
