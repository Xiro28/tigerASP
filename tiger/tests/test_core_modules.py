"""tiger/running.py and tiger/mistakes.py on small generic programs, called directly."""

import yaml

from tiger import mistakes, running
from tiger.node import init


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


