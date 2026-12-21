"""A solution that passes, but slowly: a warning, and done refused once; a round stalled on timeouts starts over."""

from tiger import attempts, checks
from tiger.session import timeouts_only
from tiger.tests.test_delegate import UNDIRECTED, problem
from tiger.tools import Workbench

RIGHT = UNDIRECTED + "far(X) :- reach(X), not start(X).\n"
HEAVY = RIGHT + """b(X) :- start(_), X = 1..60.
{ off(Y) } :- b(Y).
:- off(Y).
heavy(X) :- b(X), b(Y), b(Z), not off(Y), not off(Z).
"""


def test_a_passing_example_whose_grounding_blows_up_is_a_warning(tmp_path, monkeypatch):
    node = problem(tmp_path)
    monkeypatch.setattr(checks, "SLOW_SHARE", 0.0)  # any passing example is slow enough to look at
    outcomes = checks.check_all(node, code=HEAVY)
    assert all(o.ok for o in outcomes)
    [warning] = [d for o in outcomes for d in o.details if d.startswith(checks.SLOW)]
    assert "blows up: heavy/1 216k rules for 60 atoms" in warning
    plain = [d for o in checks.check_all(node, code=RIGHT) for d in o.details if d.startswith(checks.SLOW)]
    assert plain and "is slow" in plain[0]  # nothing grows far above its atoms: the time alone


def test_a_fast_solution_has_no_warning(tmp_path):
    node = problem(tmp_path)
    assert not [d for o in checks.check_all(node, code=HEAVY) for d in o.details if d.startswith(checks.SLOW)]


def test_done_is_refused_once_for_a_slow_solution(tmp_path, monkeypatch):
    node = problem(tmp_path)
    monkeypatch.setattr(checks, "SLOW_SHARE", 0.0)
    bench = Workbench(node, task="solve")
    bench.compared = bench.review_done = True  # the other gates of done, out of the way
    monkeypatch.setattr(Workbench, "_not_compared", lambda self: "")
    monkeypatch.setattr(Workbench, "_reviewed", lambda self: "")
    bench.write(HEAVY)
    first = bench.done("passes")
    assert first.startswith("Not done: the solution is too slow") and "heavy/1" in first
    assert bench.done("passes").startswith("Done.")


def test_a_best_attempt_that_fails_only_by_timeouts_is_told(tmp_path):
    node = problem(tmp_path)
    assert timeouts_only(node) == []
    timeouts = [checks.Outcome(e.name, checks.TIMEOUT, "no answer within 20s") for e in node.examples[:1]]
    passing = [checks.Outcome(e.name, checks.PASS) for e in node.examples[1:]]
    attempts.record(node, RIGHT, "draft", timeouts + passing)
    assert [o.example for o in timeouts_only(node)] == [node.examples[0].name]
    other = problem(tmp_path / "other")
    wrong = [checks.Outcome(other.examples[1].name, checks.FAIL, "not an answer set")]
    attempts.record(other, RIGHT, "draft", timeouts + wrong + passing[1:])
    assert timeouts_only(other) == []  # a wrong answer too: not only too slow


def test_a_slow_grounding_with_no_blowup_says_so(tmp_path, monkeypatch):
    node = problem(tmp_path)
    monkeypatch.setattr(checks, "SLOW_SHARE", 0.0)
    monkeypatch.setattr(checks.asp, "profile", lambda program, seconds, code="", origins=None: checks.asp.Profile(
        True, 1e9, 10, 0, [("reach/1", 10)], [("reach/1", 10)], code=code))
    [warning] = [d for o in checks.check_all(node, code=RIGHT) for d in o.details if d.startswith(checks.SLOW)]
    assert "the grounding is slow; the most: reach/1 10 rules for 10 atoms (line" in warning


def test_a_plan_says_the_templates_that_may_do_its_parts(tmp_path, monkeypatch):
    from tiger import context, tools
    node = problem(tmp_path)
    found = {"reach": [("@dumbo/reachable nodes", "Compute the nodes reached from the node(s) in `start/1`.")],
             "far": [("@dumbo/reachable nodes", "same"), ("@dumbo/shortest distance", "Compute the length.")]}
    monkeypatch.setattr(context, "matching", lambda n, q, limit, similar=None: found[q.split(":")[0]])
    monkeypatch.setattr(tools, "plan_from_env", lambda: True)
    bench = Workbench(node, task="solve")
    bench.plan_first = True
    said = bench.plan([{"name": "reach", "does": "the nodes reached"}, {"name": "far", "does": "not the start"}])
    assert "- reach: @dumbo/reachable nodes (Compute the nodes reached" in said
    assert "- far: @dumbo/shortest distance" in said and said.count("@dumbo/reachable nodes") == 1
