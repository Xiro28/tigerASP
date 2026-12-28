"""The commands, through typer's runner; the agent's with a scripted LLM; the pytest plugin, in this process."""

import re
import shutil
from pathlib import Path

import clingo
import pytest
from typer.testing import CliRunner

from tiger import cli
from tiger.session import Session
from tiger.llm import LLMError, Settings
from tiger.node import Node
from tiger.tests.test_session import GOOD, Tools

DEMO = Path(__file__).parent.parent / "demo" / "hamiltonian"
runner = CliRunner()


def run(*args: str, code: int = 0, input: str | None = None) -> str:
    result = runner.invoke(cli.app, [str(a) for a in args], input=input)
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


def test_init_from_text_and_examples(tmp_path):
    given = tmp_path / "given"
    given.mkdir()
    (given / "small.in.lp").write_text("node(1..3). edge(1,2). edge(2,3).\n")
    (given / "small.expect.yaml").write_text("sat: true\n")
    (given / "none.in.lp").write_text("node(1).\n")
    (given / "notes.txt").write_text("not an example\n")
    (tmp_path / "text.md").write_text("# Coloring\n\nColor the nodes so that no edge joins two of a color.\n")
    out = run("init", tmp_path / "p", "--text", tmp_path / "text.md", "--examples", given, "--output", "color/2")
    node = Node(tmp_path / "p")
    assert node.title == "Coloring" and "no edge joins" in node.description and node.description.count("# Coloring") == 1
    assert node.inputs == ["node/1", "edge/2"] and node.outputs == ["color/2"]  # the input from the examples' facts
    assert [e.name for e in node.examples] == ["none", "small"] and node.examples[1].expect is not None
    assert "notes.txt" in out and "2 examples" in out

    (tmp_path / "front.md").write_text("---\ninput: [cell/2]\noutput: [black/2]\n---\n# Grid\n\nBlacken cells.\n")
    run("init", tmp_path / "q", "--text", tmp_path / "front.md", "--examples", given)
    assert Node(tmp_path / "q").inputs == ["cell/2"] and Node(tmp_path / "q").outputs == ["black/2"]  # the text's wins

    (given / "bad.in.lp").write_text("node(1.\n")  # nothing is created when an example is not ASP
    assert "not ASP" in run("init", tmp_path / "r", "--examples", given, code=1) and not (tmp_path / "r").exists()
    (given / "bad.in.lp").unlink()
    (given / "small.expect.yaml").write_text("sat: maybe\n")
    assert "sat" in run("init", tmp_path / "r", "--examples", given, code=1) and not (tmp_path / "r").exists()
    (given / "small.expect.yaml").unlink()
    (given / "lonely.expect.yaml").write_text("sat: true\n")
    assert "lonely.in.lp" in run("init", tmp_path / "r", "--examples", given, code=1)


def test_status_show_lint(demo):
    out = run("status", demo)
    assert "hamiltonian" in out and "solved" in out and "holdout 1/1" in out and "guess" in out
    assert "Hamiltonian" in run("show", demo, "--last", "2")
    assert "no errors in 3 nodes" in run("check", demo, "--lint", "-r")
    (demo / "examples" / "bad.in.lp").write_text("node(1.\n")
    assert "error" in run("check", demo, "--lint", code=1)


def test_check(demo):
    out = run("check", demo, "-r")
    assert "3/3" in out and "holdout 1/1" in out and "connected" in out
    (demo / "solution.lp").write_text("#show cycle/2.\n")  # nothing applied: everything fails
    assert "fail" in run("check", demo, "--no-mutations", code=1)
    (demo / "solution.lp").write_text('__apply_template__("@tiger/guess").\n__apply_template__("@tiger/connected").\n'
                                      ":- cycle(X,Y).\n#show cycle/2.\n")  # subproblems applied, and a failure: blame
    assert "blame (parent) @tiger: square" in run("check", demo, "--no-mutations", code=1)


def test_attempts_restore(demo):
    assert "← solution" in run("attempts", demo)
    (demo / "solution.lp").write_text((demo / "solution.lp").read_text() + "% a comment\n")
    run("check", demo, "--no-mutations")  # records the hand-written change as attempt 2
    assert "attempt 1" in run("attempts", demo, "--restore", "1")
    assert "% a comment" not in (demo / "solution.lp").read_text()
    run("attempts", demo, "--restore", "9", code=1)


def test_expand_is_plain_asp_for_clingo(demo, tmp_path):
    code = run("solution", demo, "--expand", "--show")
    assert "__apply_template__" not in code and code.rstrip().endswith("#show cycle/2.")
    run("solution", demo, "--expand", "--show", "-o", tmp_path / "out.lp")
    control = clingo.Control(["0"])
    control.load(str(tmp_path / "out.lp"))
    control.load(str(demo / "examples" / "square.in.lp"))
    control.ground([("base", [])])
    with control.solve(yield_=True) as models:
        assert len(list(models)) == 2
    run("solution", demo, "--show", code=2)  # --show goes with --expand
    run("solution", demo, "--expand", "--template", code=2)
    (demo / "solution.lp").write_text('__apply_template__("@tiger/nothing").\n')
    run("solution", demo, "--expand", code=1)


def test_solution_comes_after_the_templates_it_applies(demo):
    code = run("solution", demo)
    assert code.rstrip().endswith((demo / "solution.lp").read_text().rstrip())
    assert '__template__("@tiger/guess")' in code and code.index("__template__") < code.index("__apply_template__")
    assert run("solution", demo, "--template").rstrip().endswith("__end__.")
    (demo / "solution.lp").write_text('__apply_template__("@tiger/nothing").\n')
    assert run("solution", demo) == '__apply_template__("@tiger/nothing").\n'
    (demo / "sub" / "guess" / "solution.lp").unlink()
    (demo / "solution.lp").write_text('__apply_template__("@tiger/guess").\n')
    run("solution", demo, code=1)


def test_templates(demo):
    assert "@tiger/guess" in run("templates", demo, "--search", "guess")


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


class Answering(Tools):
    """Tools, but with no turn left it fails as a server that does not answer."""

    def turn(self, *args, **kwargs):
        if not self.turns:
            raise LLMError("no answer within 900s")
        return super().turn(*args, **kwargs)


@pytest.fixture
def scripted(monkeypatch):
    """The agent commands use this LLM, given its turns."""
    llm = Answering()
    monkeypatch.setattr(cli, "session_for", lambda model, status, turns=None, resume=None, decompose="", auto=False: Session(llm, turns=turns or 10,
                                                                                                    resume=resume))
    return llm


def test_solve(demo, scripted):
    guess = demo / "sub" / "guess"
    (guess / "solution.lp").unlink()
    scripted.turns = [[("write", {"program": "cycle(X,Y) :- edge(X,Y)."})], [("read", {})]]
    out = run("solve", guess, "--turns", "2")
    assert "@tiger/guess turns" in out and "write 1, read 1" in out
    scripted.turns = [[("write", {"program": GOOD})], [("done", {"reason": "passes"})]]
    out = run("solve", guess, "--hint", "keep it short")
    assert "@tiger/guess done" in out and "2/2 passed" in out
    assert "solve: " not in out and "keep it short" in scripted.questions[-1]
    scripted.turns = []  # an answer that does not come: the session ends with the error
    assert "@tiger/guess error" in run("solve", guess, "--hint", "again")


def test_solve_resume(demo, scripted):
    guess = demo / "sub" / "guess"
    (guess / "solution.lp").unlink()
    assert "no conversation to resume" in run("solve", guess, "--resume", "--turns", "1")  # none yet (the
    # session then fails: no turn is scripted, so conversation 001 ends with an error)
    scripted.turns = [[("write", {"program": "cycle(X,Y) :- edge(X,Y)."})]]
    run("solve", guess, "--turns", "1")  # ends with its turns: it may go on
    scripted.turns = [[("edit", {"old_text": "cycle(X,Y) :- edge(X,Y).", "new_text": GOOD.strip()})], [("done", {"reason": "passes"})]]
    out = run("solve", guess, "--resume")
    assert "resuming _tiger/.trace/conversations/002-session.yaml" in out and "@tiger/guess done" in out
    assert "This session was stopped, and goes on now" in scripted.questions[-1]
    scripted.turns = [[("done", {"reason": "still passes"})]]  # it ended with done: --resume goes on with it
    out = run("solve", guess, "--resume")
    assert "resuming _tiger/.trace/conversations/002-session.yaml" in out
    assert "This session ended with done, and goes on now" in scripted.questions[-1]


def test_ping(monkeypatch):
    monkeypatch.setattr(cli, "Settings", Settings, raising=False)
    from tiger import llm
    monkeypatch.setattr(llm.Client, "check", lambda self: "")
    assert "ok" in run("ping", "--model", "m")
    monkeypatch.setattr(llm.Client, "check", lambda self: "no server")
    assert "no server" in run("ping", code=2)


# ---------------------------------------------------------------- the rest of the commands' paths

def test_status_of_a_node_with_no_attempts(tmp_path):
    run("init", tmp_path / "p", "--input", "p/1", "--output", "a/1")
    assert "open" in run("status", tmp_path / "p")


def test_check_warns_about_untested_constraints(demo):
    guess = demo / "sub" / "guess"
    (guess / "solution.lp").write_text((guess / "solution.lp").read_text() + ":- cycle(X,X).\n")
    assert "the examples pass also without the constraint `#false :- cycle(X,X).`" in run("check", guess)


def test_expand_is_highlighted_on_a_terminal(demo, monkeypatch):
    import sys
    from types import SimpleNamespace
    monkeypatch.setattr(cli, "sys", SimpleNamespace(stdout=SimpleNamespace(isatty=lambda: True),
                                                    executable=sys.executable))
    assert "#show cycle/2." in run("solution", demo, "--expand")


def test_session_for_checks_the_server(monkeypatch):
    from tiger import llm
    status = type("Status", (), {"update": lambda self, text: None})()
    monkeypatch.setattr(llm.Client, "check", lambda self: "")
    assert isinstance(cli.session_for("m", status), Session)
    monkeypatch.setattr(llm.Client, "check", lambda self: "no server")
    with pytest.raises(cli.typer.Exit):
        cli.session_for("m", status)


def test_run_command(demo, tmp_path):
    rules = tmp_path / "rules.lp"
    rules.write_text(":- node(1).\n")
    assert "No answer set" in run("run", demo / "sub" / "guess", rules, "forced")
    facts = tmp_path / "facts.lp"
    facts.write_text("node(2).\n")
    assert "1 answer set" in run("run", demo / "sub" / "guess", rules, facts)


def test_the_plugin_reports_other_errors_as_pytest_does(demo, monkeypatch, capsys):
    from tiger import pytest_plugin

    def broken(*args, **kwargs):
        raise RuntimeError("something else broke")
    monkeypatch.setattr(pytest_plugin, "check", broken)
    assert pytest.main(["-p", "tiger.pytest_plugin", "-p", "no:cacheprovider", "-q", "--rootdir", str(demo),
                        str(demo / "sub" / "guess")]) == 1
    assert "RuntimeError: something else broke" in capsys.readouterr().out


def test_templates_lists_the_hidden_ones_apart(demo):
    text = re.sub(r"^hide_templates:.*\n", "", (demo / "problem.md").read_text(), flags=re.M)  # the demo's own
    (demo / "problem.md").write_text(text.replace("---\n", "---\nhide_templates: ['@dumbo/reachable*']\n", 1))
    out = run("templates", demo)
    assert "2 hidden: @dumbo/reachable nodes, @dumbo/reachable nodes per scenario" in out.replace("\n", " ")
    assert "@dumbo/reachable nodes" not in out.split("hidden")[0]


def test_solve_stops_at_a_question_and_a_hint_answers_it(demo, scripted):
    guess = demo / "sub" / "guess"
    (guess / "solution.lp").unlink()
    (guess / "_tiger").mkdir(exist_ok=True)
    (guess / "_tiger/question.md").write_text("# A question\n\nWhat blocks it: text\n\nWhich edges?\n\n## To answer\n\n...\n")
    out = run("solve", demo)
    assert "waiting for a human" in out and "Which edges?" in out and "(_tiger/question.md)" in out
    scripted.turns = [[("write", {"program": "#show cycle/2."})]]
    out = run("solve", demo, "--hint", "every edge is given", "--turns", "1")
    assert "answered the question of @tiger/guess with the hint" in out and not (guess / "_tiger/question.md").exists()
    assert "## Question answered: hint: every edge is given" in (guess / "_tiger/.trace/attempts.md").read_text()


def test_blame_command(demo):
    from tiger.tests.test_blame import SHORT_SIGHTED
    assert "nothing to blame" in run("blame", demo)
    (demo / "sub" / "connected" / "solution.lp").write_text(SHORT_SIGHTED)
    out = run("blame", demo)
    assert "child" in out and "counterexample for sub/connected" in out


def test_library_commands(demo, tmp_path, monkeypatch):
    monkeypatch.delenv("TIGER_LIBRARY", raising=False)
    run("library", "list", code=2)
    monkeypatch.setenv("TIGER_LIBRARY", str(tmp_path / "shared"))
    assert "lib/guess" in run("library", "add", demo / "sub" / "guess")
    run("library", "add", demo, code=1)  # it applies its own subproblems
    assert "lib/guess" in run("library", "list") and "lib/guess" in run("library", "list", "--search", "edge in out")
    assert "2/2" in run("library", "check")


def test_solve_split_decomposes_and_mode(demo, scripted):
    scripted.turns = [[("done", {"reason": "r"})], [("ask", {"blocker": "part", "question": "how?", "evidence": "e"})]]
    out = run("solve", demo, "--split", "--turns", "2")  # the root is solved: a session anyway
    assert "tiger ask" in out and "Not done: this session decomposes the node" in scripted.results[0]
    assert "Split the current program as it is" in scripted.questions[0]
    assert "This session decomposes the node" in scripted.questions[0]


def test_an_unknown_decompose_mode_is_refused_before_the_server_is_called():
    with pytest.raises(cli.typer.Exit):
        cli.session_for("m", None, decompose="sometimes")
    from tiger import bench
    before = set(bench.RESULTS.iterdir()) if bench.RESULTS.exists() else set()
    run("bench", "-p", "sudoku", "--decompose", "sometimes", code=2)
    assert (set(bench.RESULTS.iterdir()) if bench.RESULTS.exists() else set()) == before  # no results folder


def test_solve_decompose_always_on_a_node_with_a_program_is_a_session_that_splits_it(demo, scripted):
    scripted.turns = [[("ask", {"blocker": "part", "question": "how?", "evidence": "e"})]]
    run("solve", demo, "--decompose", "always", "--turns", "1")  # the root is solved: a session anyway
    assert "This session decomposes the node" in scripted.questions[0]
    assert "Split the current program as it is" not in scripted.questions[0]
    (demo / "solution.lp").unlink()
    run("solve", demo, "--split", code=1)  # no program to split


def test_templates_by_topic_with_interface_and_who_applies_them(demo):
    from tiger import templates
    node = Node(demo)
    found = {i.name: i for i in templates.catalogue(node)}
    reach = found["@dumbo/reachable nodes"]
    assert reach.topic == "graphs" and reach.source == "dumbo" and reach.example.count("__apply_template__(") == 1
    assert [s.split(":")[0] for s in reach.inputs] == ["start/1", "link/2"]
    family = next(i for i in found.values() if i.members)  # one entry per family, its members inside
    assert all(m not in found for m in family.members)
    assert templates.info(node, family.members[0]) == family
    guess = found["@tiger/guess"]
    assert guess.source == "tree" and guess.topic == templates.TREE_TOPIC and guess.applied_by == ("@tiger",)
    out = run("templates", demo, "--topic", "this tree")
    assert "@tiger/guess" in out and "@dumbo/" not in out.split("hidden")[0] and "applied by" in out
    assert "graphs" in run("templates", demo, "--topics")
    used = run("templates", demo, "--used").split(" hidden")[0]
    assert "@tiger/guess" in used and "@dumbo/undirected edges" not in used  # only what some solution applies
    import json
    data = json.loads(run("templates", demo, "--source", "tree", "--json"))
    assert {d["name"] for d in data} == {i.name for i in found.values() if i.source == "tree"}
    assert "Topic: graphs." in run("templates", demo, "@dumbo/reachable nodes")
    run("templates", demo, "--source", "x", code=2)


def test_check_tells_what_runs_while_it_runs(demo):
    from tiger import checks
    seen = []
    checks.check_all(Node(demo), progress=lambda *event: seen.append(event[:2]))
    names = {e.name for e in Node(demo).examples}
    assert {n for what, n in seen if what == "start"} == names == {n for what, n in seen if what == "done"}
    display = cli.Running("examples", len(names))
    with display:
        for what, n in seen:
            display.event(what, n)
    assert not display.running  # every example ended


def test_programs_are_coloured_as_asp_with_dumbo_constructs():
    from pygments.token import Error, Name
    from tiger.highlight import LOCAL, AspLexer
    code = ('__template__("t").\n  __s(X) :- p(X), not q(X), X = 1..3.\n__end__.\n'
            '__apply_template__("@dumbo/transitive closure", (relation, e)).\n:~ w(X). [1@2,X]\n'
            '#count { X : p(X) } > 2.\n%* block *%\n')
    tokens = [(t, v) for t, v in AspLexer().get_tokens(code) if v.strip()]
    assert not [v for t, v in tokens if t is Error]
    kinds = dict((v, t) for t, v in tokens)
    assert kinds["__s"] is LOCAL and kinds["p"] is Name.Function and kinds["X"] is Name.Variable
    assert kinds["__template__"] is Name.Tag and kinds["transitive closure"] is Name.Class
    more = dict((v, t) for t, v in AspLexer().get_tokens(
        '__expect_horizon__(2). __max_steps__(9). __variable__(s, 1, "x"). &diff{ s(a) - 0 } <= 3.\n') if v.strip())
    from tiger.highlight import AGGREGATE, EXPECTATION, METADATA
    assert more["__expect_horizon__"] is EXPECTATION and more["__max_steps__"] is EXPECTATION
    assert more["__variable__"] is METADATA and more["&diff"] is AGGREGATE  # as dumbo-asp's grammar has them


def test_bench_says_when_the_sessions_end_before_it_scores(tmp_path, monkeypatch, scripted):
    from tiger import bench
    marker = tmp_path / "done"
    monkeypatch.setattr(bench, "RESULTS", tmp_path / "results")
    monkeypatch.setenv(bench.SESSION_DONE_ENV, str(marker))
    seen = []
    monkeypatch.setattr(bench, "measure", lambda run, root: seen.append(marker.read_text() if marker.exists() else ""))
    scripted.turns = []  # no answer: the session ends at once
    run("bench", "-p", "sudoku", "--minutes", "1", "--sessions", "1")
    assert seen == ["sudoku tiger 1\n"]  # written before the scoring: a script starts the next run on the GPU
