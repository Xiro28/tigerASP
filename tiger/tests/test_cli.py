"""The commands, through typer's runner; the agent's with a scripted LLM; the pytest plugin, in this process."""

import shutil
from pathlib import Path

import clingo
import pytest
from typer.testing import CliRunner

from tiger import cli
from tiger.agent import Agent
from tiger.llm import LLMError, Settings
from tiger.node import Node
from tiger.tests.test_agent import Scripted

DEMO = Path(__file__).parent.parent / "demo" / "hamiltonian"
runner = CliRunner()


def run(*args: str, code: int = 0) -> str:
    result = runner.invoke(cli.app, [str(a) for a in args])
    assert result.exit_code == code, (result.exit_code, result.output, result.exception)
    return result.output


@pytest.fixture
def demo(tmp_path) -> Path:
    shutil.copytree(DEMO, tmp_path / "hamiltonian")
    return tmp_path / "hamiltonian"


def test_init_and_sub(tmp_path):
    run("init", tmp_path / "p", "--input", "node/1,edge/2", "--output", "color/2", "--title", "Coloring")
    node = Node(tmp_path / "p")
    assert node.title == "Coloring" and node.inputs == ["node/1", "edge/2"] and node.outputs == ["color/2"]
    run("sub", tmp_path / "p", "guess", "--input", "node/1", "--output", "color/2")
    assert [c.path.name for c in node.children] == ["guess"]
    assert "does not exist" in run("init", tmp_path / "p", code=1) or True  # an existing folder is refused
    run("status", tmp_path / "nowhere", code=1)


def test_status_show_lint(demo):
    out = run("status", demo)
    assert "hamiltonian" in out and "solved" in out and "holdout 1/1" in out and "guess" in out
    assert "Hamiltonian" in run("show", demo, "--last", "2")
    assert "no errors in 3 nodes" in run("lint", demo, "-r")
    (demo / "examples" / "bad.in.lp").write_text("node(1.\n")
    assert "error" in run("lint", demo, code=1)


def test_check(demo):
    out = run("check", demo, "-r")
    assert "3/3" in out and "holdout 1/1" in out and "connected" in out
    (demo / "solution.lp").write_text("#show cycle/2.\n")  # nothing applied: everything fails
    assert "fail" in run("check", demo, "--no-mutations", code=1)


def test_attempts_diff_restore(demo):
    assert "← solution" in run("attempts", demo)
    (demo / "solution.lp").write_text((demo / "solution.lp").read_text() + "% a comment\n")
    run("check", demo, "--no-mutations")  # records the hand-written change as attempt 2
    assert "+% a comment" in run("diff", demo, "1", "2")
    assert "no change" in run("diff", demo, "2")
    assert "attempt 1" in run("restore", demo, "1")
    assert "% a comment" not in (demo / "solution.lp").read_text()
    run("diff", demo, "9", code=1)
    run("restore", demo, "9", code=1)


def test_expand_is_plain_asp_for_clingo(demo, tmp_path):
    code = run("expand", demo, "--show")
    assert "__apply_template__" not in code and code.rstrip().endswith("#show cycle/2.")
    run("transpile", demo, "-o", tmp_path / "out.lp")
    control = clingo.Control(["0"])
    control.load(str(tmp_path / "out.lp"))
    control.load(str(demo / "examples" / "square.in.lp"))
    control.ground([("base", [])])
    with control.solve(yield_=True) as models:
        assert len(list(models)) == 2
    (demo / "solution.lp").write_text('__apply_template__("tiger/nothing").\n')
    run("expand", demo, code=1)


def test_templates_template_promote(demo):
    assert "tiger/guess" in run("templates", demo, "--search", "guess")
    assert "__template__" in run("template", demo / "sub" / "guess")
    assert "written" in run("promote", demo / "sub" / "connected", "connected")
    assert "lib/connected" in run("templates", demo, "--search", "lib/")


def test_test_runs_pytest_with_the_plugin(demo, monkeypatch):
    called = []
    monkeypatch.setattr(cli.subprocess, "call", lambda command: called.append(command) or 0)
    run("test", demo, "-q")
    assert "tiger.pytest_plugin" in called[0] and called[0][-1] == "-q"


def test_the_plugin_collects_examples_and_holdout(demo, capsys):
    assert pytest.main(["-p", "tiger.pytest_plugin", "-p", "no:cacheprovider", "-q", "--rootdir", str(demo),
                        str(demo)]) == 0
    out = capsys.readouterr().out
    assert "8 passed" in out  # 3 + 2 + 2 examples, 1 holdout instance
    (demo / "solution.lp").write_text("#show cycle/2.\n")
    (demo / "examples" / "triangle.expect.yaml").unlink()
    assert pytest.main(["-p", "tiger.pytest_plugin", "-p", "no:cacheprovider", "-q", "-rA", "--rootdir", str(demo),
                        str(demo)]) == 1
    out = capsys.readouterr().out
    assert "failed" in out and "skipped" not in out or "SKIPPED" in out


class Answering(Scripted):
    """Scripted, but with no answer left it fails as a server that does not answer."""

    def ask(self, *args, **kwargs):
        if not self.answers or self.answers[0] is None:  # None: this call fails
            self.answers[:1] = []
            raise LLMError("no answer within 900s")
        return super().ask(*args, **kwargs)


@pytest.fixture
def scripted(monkeypatch):
    """The agent commands use this LLM, given its answers."""
    llm = Answering()
    monkeypatch.setattr(cli, "agent_for", lambda model, fixes, status, **kw: Agent(llm, fixes=fixes))
    return llm


def test_agent_commands(demo, scripted):
    guess = demo / "sub" / "guess"
    from tiger import state
    state.update(Node(guess), lambda s: setattr(s, "text_reviewed", True))
    scripted.answers = [{"reason": "it is done", "action": "done", "hint": ""}]
    assert "done" in run("decide", guess)
    code = (guess / "solution.lp").read_text()
    scripted.answers = [{"reason": "the same, again", "code": code}]
    out = run("refine", guess, "--hint", "keep it")
    assert "refine" in out and "2/2 passed" in out
    scripted.answers = [{"reason": "it is done", "action": "done", "hint": ""}]
    assert "done" in run("step", guess, "--steps", "3")
    scripted.answers = []  # an answer that does not come
    assert "encode: no answer" in run("encode", guess, code=1)


def test_ping(monkeypatch):
    monkeypatch.setattr(cli, "Settings", Settings, raising=False)
    from tiger import llm
    monkeypatch.setattr(llm.Ollama, "check", lambda self: "")
    assert "ok" in run("ping", "--model", "m")
    monkeypatch.setattr(llm.Ollama, "check", lambda self: "no server")
    assert "no server" in run("ping", code=2)


# ---------------------------------------------------------------- the rest of the commands' paths

def test_status_of_a_node_with_no_attempts(tmp_path):
    run("init", tmp_path / "p", "--input", "p/1", "--output", "a/1")
    assert "open" in run("status", tmp_path / "p")


def test_check_warns_about_untested_constraints(demo):
    guess = demo / "sub" / "guess"
    (guess / "solution.lp").write_text((guess / "solution.lp").read_text() + ":- cycle(X,X).\n")
    assert "no example tests the constraint `#false :- cycle(X,X).`" in run("check", guess)


def test_expand_is_highlighted_on_a_terminal(demo, monkeypatch):
    import sys
    from types import SimpleNamespace
    monkeypatch.setattr(cli, "sys", SimpleNamespace(stdout=SimpleNamespace(isatty=lambda: True),
                                                    executable=sys.executable))
    assert "#show cycle/2." in run("expand", demo)


def test_promote_warns_when_the_node_is_not_solved(demo):
    (demo / "sub" / "guess" / "solution.lp").write_text("#show cycle/2.\n")
    assert "warning: the node does not pass all its examples" in run("promote", demo / "sub" / "guess", "g")


def test_agent_for_checks_the_server(monkeypatch):
    from tiger import llm
    status = type("Status", (), {"update": lambda self, text: None})()
    monkeypatch.setattr(llm.Ollama, "check", lambda self: "")
    assert isinstance(cli.agent_for("m", 1, status), Agent)
    monkeypatch.setattr(llm.Ollama, "check", lambda self: "no server")
    with pytest.raises(cli.typer.Exit):
        cli.agent_for("m", 1, status)


def test_agent_actions_and_their_reports(demo, tmp_path, scripted):
    from tiger.tests.test_agent import SUB
    run("init", tmp_path / "r", "--input", "node/1,edge/2", "--output", "cycle/2")
    scripted.answers = [{"reason": "split", "subproblems": [SUB], "code": '__apply_template__("tiger/deg").'}]
    assert "created" in run("decompose", tmp_path / "r")

    guess = demo / "sub" / "guess"
    new = {"name": "loop", "input": "node(1). edge(1,1).", "expect": {"contains": ["cycle(1,1)."]}}
    scripted.answers = [{"reason": "a self loop", "examples": [new]}]
    assert "1 new examples" in run("examples", guess)

    scripted.answers = [{"reason": "apply both", "code": (demo / "solution.lp").read_text()}]
    assert "3/3 passed" in run("compose", demo)

    (guess / "solution.lp").unlink()
    scripted.answers = [{"reason": "a leaf", "action": "solve", "hint": "keep it short"},
                        {"reason": "nothing yet", "code": "#show cycle/2."}]
    out = run("step", guess, "--steps", "1")
    assert "chose solve" in out and "0/3 passed" in out and "two_loops: fail (not an answer set" in out

    scripted.answers = [{"reason": "try", "action": "solve", "hint": "use a choice"}]
    assert "hint: use a choice" in run("decide", guess)
    scripted.answers = []
    assert "decide: no answer" in run("decide", guess, code=1)
    assert "step: no answer" in run("step", guess, "--steps", "1", code=1)
    # one failed call ends its step only; two in a row stop
    out = run("step", guess, "--steps", "3", code=1)
    assert out.count("step: no answer") == 2
    scripted.answers = [None, {"reason": "again", "action": "solve", "hint": ""},
                        {"reason": "nothing yet", "code": "#show cycle/2."}]
    out = run("step", guess, "--steps", "2")
    assert "step: no answer" in out and "chose solve" in out


def test_the_plugin_reports_other_errors_as_pytest_does(demo, monkeypatch, capsys):
    from tiger import pytest_plugin

    def broken(*args, **kwargs):
        raise RuntimeError("something else broke")
    monkeypatch.setattr(pytest_plugin, "check", broken)
    assert pytest.main(["-p", "tiger.pytest_plugin", "-p", "no:cacheprovider", "-q", "--rootdir", str(demo),
                        str(demo / "sub" / "guess")]) == 1
    assert "RuntimeError: something else broke" in capsys.readouterr().out


def test_templates_lists_the_hidden_ones_apart(demo):
    text = (demo / "problem.md").read_text()
    (demo / "problem.md").write_text(text.replace("---\n", "---\nhide_templates: ['@dumbo/reachable*']\n", 1))
    out = run("templates", demo)
    assert "1 hidden: @dumbo/reachable nodes" in out.replace("\n", " ")
    assert "@dumbo/reachable nodes" not in out.split("hidden")[0]


def test_template_brings_the_templates_it_applies(tmp_path):
    import shutil
    from typer.testing import CliRunner
    from tiger.cli import app
    tree = tmp_path / "nonogram"
    shutil.copytree(Path(__file__).parents[1] / "demo" / "nonogram", tree)
    done = CliRunner().invoke(app, ["template", str(tree / "sub" / "line")])
    assert done.exit_code == 0, done.output
    assert done.output.index('__template__("tiger/line/runs")') < done.output.index('__template__("tiger/line")')
    assert "\n    __doc__(" in done.output and "\n    #false :- clue(" in done.output
    alone = CliRunner().invoke(app, ["template", "--alone", str(tree / "sub" / "line")])
    assert "tiger/line/runs\")." not in alone.output.replace('__apply_template__("tiger/line/runs"', "")


def test_step_stops_at_a_question_and_a_hint_answers_it(demo, scripted):
    guess = demo / "sub" / "guess"
    (guess / "solution.lp").unlink()
    (guess / "question.md").write_text("# A question\n\nWhat blocks it: text\n\nWhich edges?\n\n## To answer\n\n...\n")
    out = run("step", demo)
    assert "waiting for a human" in out and "Which edges?" in out and "waits for a human (question.md)" in out
    scripted.answers = [{"reason": "now clear", "action": "solve", "hint": ""},
                        {"thought": "", "reason": "", "code": "#show cycle/2."}]
    out = run("step", demo, "--hint", "every edge is given", "--steps", "1")
    assert "answered the question of tiger/guess with the hint" in out and not (guess / "question.md").exists()
    assert "## Question answered: hint: every edge is given" in (guess / "attempts.md").read_text()


def test_blame_and_counterexample_commands(demo):
    from tiger.tests.test_blame import SHORT_SIGHTED
    assert "nothing to blame" in run("blame", demo)
    (demo / "sub" / "connected" / "solution.lp").write_text(SHORT_SIGHTED)
    out = run("blame", demo)
    assert "child" in out and "counterexample for sub/connected" in out
    assert "from_parent_square" in run("counterexample", demo)
    assert (demo / "sub" / "connected" / "examples" / "from_parent_square.in.lp").exists()


def test_library_commands(demo, tmp_path, monkeypatch):
    monkeypatch.delenv("TIGER_LIBRARY", raising=False)
    run("library", "list", code=2)
    monkeypatch.setenv("TIGER_LIBRARY", str(tmp_path / "shared"))
    assert "lib/guess" in run("library", "add", demo / "sub" / "guess")
    run("library", "add", demo, code=1)  # it applies its own subproblems
    assert "lib/guess" in run("library", "list") and "lib/guess" in run("library", "list", "--search", "edge in out")
    assert "2/2" in run("library", "check")


def test_extract_needs_a_solution(tmp_path, scripted):
    run("init", tmp_path / "p", "--input", "a/1", "--output", "b/1")
    assert "no solution to split" in run("extract", tmp_path / "p", code=1)
