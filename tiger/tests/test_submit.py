"""Submissions (tiger/submit.py): the hidden instances judged for an agent that never sees them."""
import asyncio
import json

import pytest

from tiger import mcp_server, submit
from tiger.node import init


@pytest.fixture
def root(tmp_path):
    n = init(tmp_path / "judged", "N", ["p/1"], ["a/1"])
    (n.path / "holdout").mkdir()
    for name, facts, answer in (("h1", "p(1).", "a(1)."), ("h2", "p(7331).", "a(7331).")):
        (n.path / "holdout" / f"{name}.in.lp").write_text(facts)
        (n.path / "holdout" / f"{name}.expect.yaml").write_text(f"all: ['{answer}']\n")
    return n


def test_a_submission_gets_verdicts_and_never_an_instance(root, tmp_path, monkeypatch):
    log = tmp_path / "log.jsonl"
    monkeypatch.setenv(submit.Submit.ENV, submit.Service(root, log).address)
    assert submit.send(" ").startswith("Nothing to submit")
    assert submit.send("a(X) :- p(X).").startswith("Submission 1: right on all 2 hidden instances.")
    said = submit.send("a(1) :- p(_).")
    assert "right on 1 of 2" in said and "instance 2: fail" in said and "7331" not in said and "h2" not in said
    assert "error" in submit.send("a(X :- p(X).")
    kept = [json.loads(line) for line in log.read_text().splitlines()]
    assert [sum(v["ok"] for v in k["verdicts"]) for k in kept] == [2, 1, 0] and kept[1]["program"] == "a(1) :- p(_)."


SLOW = """a(X) :- p(X), X < 10.
{ in(X,H) : h(H) } = 1 :- x(X), p(Y), Y > 10.
:- in(X,H), in(Y,H), X < Y.
a(X) :- p(X), X > 10, in(1,H).
x(1..13). h(1..12).
"""  # right at once on h1, a pigeonhole on h2: clingo does not end


def test_the_answer_does_not_wait_for_every_verdict(root, tmp_path, monkeypatch):
    import subprocess
    import time
    monkeypatch.setattr(submit.Submit, "WAIT", 6)
    log = tmp_path / "log.jsonl"
    service = submit.Service(root, log)
    monkeypatch.setenv(submit.Submit.ENV, service.address)
    began = time.monotonic()
    said = submit.send(SLOW)
    assert time.monotonic() - began < 12
    assert said.startswith("Submission 1: right on 1 of 2 hidden instances so far, 1 still being judged.")
    assert "instance 1: pass" in said and "instance 2: no verdict yet" in said
    first = service.current
    assert submit.send(SLOW).startswith("Submission 1:") and service.current is first  # the same: not judged again
    assert submit.send("a(X) :- p(X).").startswith("Submission 2: right on all 2")  # another one replaces it ...
    group = subprocess.run(["pgrep", "-g", str(first.process.pid)], capture_output=True, text=True).stdout
    assert first.done.is_set() and not group.strip()  # ... and its clingo has ended
    kept = [json.loads(line) for line in log.read_text().splitlines()]
    assert [(k["submission"], len(k["verdicts"]), k.get("replaced", False)) for k in kept] == [(1, 1, True), (2, 2, False)]


def test_the_end_of_a_run_ends_the_judging(root, tmp_path, monkeypatch):
    monkeypatch.setattr(submit.Submit, "WAIT", 3)
    service = submit.Service(root, tmp_path / "log.jsonl")
    monkeypatch.setenv(submit.Submit.ENV, service.address)
    submit.send(SLOW)
    service.stop()
    service.stop()
    assert service.current.done.is_set() and len((tmp_path / "log.jsonl").read_text().splitlines()) == 1


def test_what_each_arm_reads_about_submit(tmp_path, monkeypatch):
    """The same, but for how the late verdicts come: tiger adds them to its next answers, a command cannot."""
    n = init(tmp_path / "n", "N", ["p/1"], ["a/1"])
    monkeypatch.setenv(submit.Submit.ENV, "http://127.0.0.1:9/")
    tool = next(t for t in asyncio.run(mcp_server.server(n.path).list_tools()) if t.name == "submit")
    for text, late in ((tool.description, "Go on working: the others are added to the answers of your next calls."),
                       (submit.Submit.NOTE, "Go on working, and call it again without changing solution.lp to get the others.")):
        assert (f"It answers within 10 seconds, with the verdicts known by then. {late} A changed program replaces the one being "
                "judged. Submit as soon as every example passes, before you work "
                "on speed, and again after a change that matters.") in " ".join(text.split())


def test_the_tool_is_there_only_with_an_address(tmp_path, monkeypatch):
    n = init(tmp_path / "n", "N", ["p/1"], ["a/1"])

    def names():
        return {t.name for t in asyncio.run(mcp_server.server(n.path).list_tools())}
    monkeypatch.delenv(submit.Submit.ENV, raising=False)
    before = names()
    monkeypatch.setenv(submit.Submit.ENV, "http://127.0.0.1:9/")
    assert names() - before == {"submit"}
    assert "got no answer" in submit.send("a.")


def test_a_right_answer_of_an_unfinished_search_does_not_count(root, monkeypatch):
    """The best answer found when the time ended: right (the judge has the best one), but not proven."""
    from tiger import bench, checks

    def check(node, example, **options):
        return checks.Outcome(example.name, checks.PASS, seconds=180.2, proven=example.name != "h2")
    monkeypatch.setattr(checks, "check", check)
    said = submit.text(1, submit.verdicts(root, "a(X) :- p(X)."))
    assert "right on 1 of 2 hidden instances" in said and "instance 2: not finished in" in said
    assert "right, but the search did not finish in 180 seconds, so it does not count" in said
    monkeypatch.setattr(checks, "check_all", lambda node, **options: [check(node, e) for e in node.holdout])
    run = bench.Run(problem="n", run=1, folder="")
    bench.measure(run, root)
    assert (run.holdout_passed, run.holdout_finished, run.unfinished) == (2, 1, ["h2"])


def test_check_judges_the_examples_for_an_agent_without_tiger(root, tmp_path, monkeypatch):
    import os
    import subprocess
    (root.path / "examples").mkdir(exist_ok=True)
    for name, facts, spec in (("e1", "p(3).", "all: ['a(3).']\n"), ("e2", "p(4).", "judge: judge.py e2\n")):
        (root.path / "examples" / f"{name}.in.lp").write_text(facts)
        (root.path / "examples" / f"{name}.expect.yaml").write_text(spec)
    (root.path / "judge.py").write_text("import sys\nif 'a(4)' not in sys.stdin.read():\n    print('a(4) is missing')\n    sys.exit(1)\n")
    log = tmp_path / "log.jsonl"
    service = submit.Service(root, log)
    env = dict(os.environ) | {submit.Submit.ENV: service.address}
    submit.command(tmp_path / "bin", env)
    work = tmp_path / "work"
    work.mkdir()

    def run(command, program, *names):
        (work / "solution.lp").write_text(program)
        return subprocess.run([command, *names], cwd=work, env=env, capture_output=True, text=True, timeout=60).stdout
    said = run("check", "a(X) :- p(X).")
    assert said.startswith("right on all 2 examples.\n- e1: pass in ") and "- e2: pass in " in said
    said = run("check", "a(3) :- p(_).")
    assert said.startswith("right on 1 of 2 examples.") and "- e2: fail in " in said and "a(4) is missing" in said
    assert run("check", "a(3) :- p(_).", "e1").startswith("right on 1 example.\n- e1: pass in ")
    said = run("check", "a(3) :- p(_).", "examples/e2.in.lp")
    assert said.startswith("right on 0 of 1 example.\n- e2: fail in ") and "e1" not in said
    assert run("check", "a(3) :- p(_).", "e 9").strip() == "No example e 9. The examples: e1, e2."
    assert not log.exists()  # not a submission
    assert run("submit", "a(X) :- p(X).").startswith("Submission 1: right on all 2 hidden instances.")
    service.stop()


def test_the_prompt_of_the_arm_without_tiger(monkeypatch):
    from tiger import bench
    monkeypatch.delenv(submit.Submit.ON, raising=False)
    assert submit.Check.BY_HAND in " ".join(bench.bare_prompt().split()) and "check" not in bench.bare_shell()
    monkeypatch.setenv(submit.Submit.ON, "1")
    assert submit.Check.NOTE in bench.bare_prompt() and submit.Check.BY_HAND not in bench.bare_prompt()
    assert {"submit", "check"} <= set(bench.bare_shell())
