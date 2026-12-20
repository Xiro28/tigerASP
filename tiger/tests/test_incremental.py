"""Incremental programs (#program step(t) and check(t) parts), solved as clingo's incmode: the first horizon with an
answer set; tiger's checks of an example at that horizon."""

from tiger import asp, checks, lint
from tiger.node import Node

WALK = """pos(0,0).
#program step(t).
{ move(t,D) : dir(D) } = 1.
pos(t,P+D) :- pos(t-1,P), move(t,D).
#program check(t).
#external query(t).
:- query(t), not pos(t,3).
"""


def test_an_incremental_program_answers_at_its_first_horizon():
    result = asp.solve(asp.closed(WALK) + "dir(1;-1).\n", 0, 20)
    assert (result.status, result.horizon) == ("SAT", 3)
    assert [m.atoms for m in result.models] == [["dir(-1)", "dir(1)", "move(1,1)", "move(2,1)", "move(3,1)",
                                                 "pos(0,0)", "pos(1,1)", "pos(2,2)", "pos(3,3)"]]  # no query/1
    at = asp.solve(asp.closed(WALK) + "dir(1;-1).\n:- not move(2,1).\n", 0, 20, horizon=3)
    assert at.status == "SAT" and len(at.models) == 1  # a rule in base sees the steps, at a horizon given


def test_no_answer_set_up_to_the_largest_horizon_is_said(monkeypatch):
    monkeypatch.setenv(asp.MAX_STEPS_ENV, "4")
    result = asp.solve(asp.closed(WALK.replace("pos(t,3)", "pos(t,9)")) + "dir(1;-1).\n", 1, 20)
    assert result.status == "UNSAT" and "no answer set up to horizon 4" in result.error


def test_what_tiger_adds_after_an_incremental_program_is_in_its_base_part():
    assert asp.closed(WALK).endswith("#program base.\n") and asp.closed("a.\n") == "a.\n"


LAMPS = """__apply_template__("@dumbo/incremental inertia", (init, initially_on), (initiated, switched_on), (terminated, switched_off), (holds, on)).
#program step(t).
{ press(B,t) : button(B,_) } = 1.
switched_on(L,t) :- press(B,t), button(B,L), not on(L,t-1).
switched_off(L,t) :- press(B,t), button(B,L), on(L,t-1).
#program check(t).
#external query(t).
:- query(t), lamp(L), not on(L,t).
"""


def test_a_node_with_an_incremental_program_is_checked_at_its_horizon(tmp_path):
    (tmp_path / "examples").mkdir()
    (tmp_path / "problem.md").write_text("---\ninput: [lamp/1, initially_on/1, button/2]\noutput: [press/2]\n---\n"
                                         "Press one button per step, as few steps as possible: every lamp on.\n")
    (tmp_path / "examples" / "two.in.lp").write_text("lamp(a;b). button(x,a). button(y,b). button(z,a). "
                                                     "button(z,b).\n")
    (tmp_path / "examples" / "two.expect.yaml").write_text("contains: press(z,1).\n")  # the shortest plan
    (tmp_path / "examples" / "one.in.lp").write_text("lamp(a;b). initially_on(a). button(x,a). button(y,b).\n")
    (tmp_path / "examples" / "one.expect.yaml").write_text("contains: press(y,1).\nrejects: press(x,1).\n")
    (tmp_path / "solution.lp").write_text(LAMPS)
    node = Node(tmp_path)
    assert [o.status for o in checks.check_all(node)] == ["pass", "pass"]
    assert not [i for i in lint.lint(node) if "query/1" in i.message]  # #external declares it
