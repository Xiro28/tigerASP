"""The command line (cli.py, tiger) and the hidden templates: the commands that look and check, the options the
console gives the commands it starts, a template the agent neither sees nor applies."""

import pytest
from rich.console import Console
from typer.testing import CliRunner

import agent as loop
import bench
import chat
import cli
from agent import Agent
from core.folder import Folder
from core.library import HIDE_FILE, hidden_error, hidden_patterns, is_hidden
from core.llm import LLM
from run import Options
from support import runner

PROBLEM = "Given edge(X,Y) and start(S), compute reach(X): the nodes reached from S following the edges.\nOutput: reach/1."
RIGHT = "reach(X) :- start(X).\nreach(Y) :- reach(X), edge(X,Y)."
TEMPLATED = '__apply_template__("@lib/reachability", (link, edge), (start, start), (reach, reach)).'


@pytest.fixture(autouse=True)
def wide(monkeypatch):
    """rich writes to a wide terminal: no line of a table is wrapped."""
    monkeypatch.setattr(cli, "console", Console(width=250))


@pytest.fixture
def folder(tmp_path):
    (tmp_path / "problem.md").write_text(PROBLEM)
    (tmp_path / "instances").mkdir()
    (tmp_path / "instances" / "i1.lp").write_text("start(a). edge(a,b). edge(b,c). edge(d,a).")
    (tmp_path / "instances" / "i1.expected").write_text("reach(a) reach(b) reach(c)")
    return Folder(tmp_path)


def test_every_command_is_in_the_help():
    found = CliRunner().invoke(cli.app, ["--help"], terminal_width=200).output
    for name in ("solve", "code", "run", "bench", "chat", "debugger", "ping", "templates", "template",
                 "expand", "status", "show"):
        assert f" {name} " in found


def test_status_show_and_expand_on_a_folder(folder):
    k = folder.add_encoding(TEMPLATED, {"step": "code", "phase": "direct", "state": "WRITE", "strategy": "reach by the template"})
    runner.run_encoding(folder, k)
    folder.keep(k)
    invoke = CliRunner().invoke
    found = invoke(cli.app, ["status", str(folder.path)], terminal_width=200)
    assert found.exit_code == 0 and "correct" in found.output and "1/1" in found.output and "@lib/reachability" in found.output
    found = invoke(cli.app, ["show", str(folder.path)], terminal_width=200)
    assert found.exit_code == 0 and "compute reach(X)" in found.output and "Outcome: correct" in found.output
    found = invoke(cli.app, ["expand", str(folder.path)])
    assert found.exit_code == 0 and "__apply_template__" not in found.output and "reach(" in found.output
    assert invoke(cli.app, ["expand", str(folder.path), "-k", "7"]).exit_code == 1  # no encoding 7
    assert invoke(cli.app, ["status", str(folder.path / "instances")]).exit_code == 1  # no problem.md


def test_template_shows_one_and_templates_leaves_the_hidden_ones_out(monkeypatch):
    invoke = CliRunner().invoke
    found = invoke(cli.app, ["template", "@lib/reachability"], terminal_width=200)
    assert found.exit_code == 0 and "reach(Y) :- reach(X); link(X,Y)." in found.output
    assert invoke(cli.app, ["template", "@lib/nothing"]).exit_code == 1
    monkeypatch.setenv("HIDE_TEMPLATES", "@dumbo/*Latin*")
    found = invoke(cli.app, ["templates"], terminal_width=300).output
    assert "@lib/reachability" in found and "hidden: @dumbo/Latin Square" in found
    assert "@dumbo/Latin Square " not in found.split("shown;")[0]


def test_a_hidden_template_is_neither_searched_nor_applied(folder, monkeypatch):
    monkeypatch.delenv("HIDE_TEMPLATES", raising=False)
    assert hidden_patterns(folder.path) == [] and hidden_error(TEMPLATED, []) == ""  # none by default
    (folder.path / HIDE_FILE).write_text("# what the agent must write itself\n@lib/reach*\n")
    monkeypatch.setenv("HIDE_TEMPLATES", "@dumbo/Latin Square")
    patterns = hidden_patterns(folder.path)
    assert patterns == ["@dumbo/Latin Square", "@lib/reach*"] and is_hidden("@lib/reachability", patterns)
    agent = Agent(folder, LLM())
    assert {t.call for t in agent.library}.isdisjoint({"@lib/reachability", "@dumbo/Latin Square"})
    assert "@lib/every node reached" in {t.call for t in agent.library}
    assert "is hidden in this problem" in agent.clingo_run(TEMPLATED, "i1")
    k = folder.add_encoding(TEMPLATED, {"step": "code", "phase": "direct"})
    result = runner.run_encoding(folder, k)
    assert result["status"] == "error" and "@lib/reachability" in result["error"]
    assert not folder.visible(folder.path / HIDE_FILE)  # the agent does not see the file


def test_the_bench_writes_the_hidden_templates_of_a_problem(tmp_path):
    problem = bench.load_problems()["sudoku"] | {"hide_templates": ["@dumbo/Sudoku"]}
    found = bench.prepare_folder(problem, tmp_path / "run")
    assert hidden_patterns(found.path) == ["@dumbo/Sudoku"]
    assert not (bench.prepare_folder(bench.load_problems()["hashi"], tmp_path / "plain").path / HIDE_FILE).exists()
    assert "@dumbo/Sudoku" in bench.load_problems()["sudoku"]["hide_templates"]  # the library solves the whole problem


def test_the_console_starts_the_commands_through_the_command_line():
    assert Options(model="m", no_stream=True).flags() == ["--model=m", "--no-stream"]
    assert chat.is_bench(b"/venv/bin/python\0/x/cli.py\0bench\0-p\0hashi\0")
    assert chat.is_bench(b"/venv/bin/tiger\0bench\0") and chat.is_bench(b"python\0bench.py\0-p\0x\0")
    assert not chat.is_bench(b"/venv/bin/python\0/x/cli.py\0solve\0/r/bench/x\0")


def test_no_template_is_hidden_without_settings(folder, monkeypatch):
    monkeypatch.delenv("HIDE_TEMPLATES", raising=False)
    assert len(Agent(folder, LLM()).library) == len(loop.load_libraries(loop.LIBRARY, loop.SUPPLEMENTARY))
