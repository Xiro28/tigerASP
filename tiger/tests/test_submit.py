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
    monkeypatch.setenv(submit.Submit.ENV, submit.serve(root, log))
    assert submit.send(" ").startswith("Nothing to submit")
    assert submit.send("a(X) :- p(X).").startswith("Submission 1: right on all 2 hidden instances.")
    said = submit.send("a(1) :- p(_).")
    assert "right on 1 of 2" in said and "instance 2: fail" in said and "7331" not in said and "h2" not in said
    assert "error" in submit.send("a(X :- p(X).")
    kept = [json.loads(line) for line in log.read_text().splitlines()]
    assert [sum(v["ok"] for v in k["verdicts"]) for k in kept] == [2, 1, 0] and kept[1]["program"] == "a(1) :- p(_)."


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
