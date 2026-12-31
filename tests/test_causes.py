"""Why some code gives nothing or does not run (core/causes.py), from its rules and the atoms of its grounding."""

import pytest

from core.asp import run
from core.templater import expand, own_part


def causes(code: str, facts: str = "size(3).") -> list[str]:
    program, error, _ = expand(code)
    assert not error
    return run(program + "\n" + facts, own=(own_part(code), facts))["causes"]


def test_a_lowercase_name_written_for_a_variable_is_said():
    first, then = causes("pos(1..N) :- size(N).\n\nnext(i) :- pos(i), pos(I), I = i + 1.\ngoal(i) :- next(i).")
    assert first.startswith("i is a constant, not a variable") and "pos(i)" in first and "(i+1)" in first and "\n    next(i) :- pos(i), pos(I), I = i + 1.\n    goal(i) :- next(i)." in first
    assert "write I (I is already a variable of some of these rules" in first and then == "never true here, though they have rules: next/1, goal/1"


@pytest.mark.parametrize("code", [
    "#const n = 2.\np(X) :- size(X), X > n.",  # a constant with a value
    "state(1,a). q(X) :- state(X,a).",  # a value of the program itself
    "kind(b) :- size(3).\nq :- kind(b).",
    "p(X-1) :- size(X), not size(X+1).\n#show p/1.",
])
def test_right_code_has_no_causes(code):
    assert causes(code) == []


def test_a_value_an_instance_lacks_is_not_called_a_variable():
    assert causes("#show q/1.\nq(X) :- kind(X,gas).", "kind(1,air).")[0] == "kind(X,gas) matches no atom: the atoms of kind/2 are like kind(1,air):\n    q(X) :- kind(X,gas)."
    assert causes("q(X) :- kind(X,'air').", "kind(1,air).")[0].split("\n")[0].endswith("(names in quotes ' are not the names without them):")


def test_a_predicate_without_rules_or_facts_is_said_with_what_it_may_mean():
    assert "sizes/1 has no rule and no fact here, so it is never true; there is size/1:\n    p(X) :- sizes(X)." == causes("p(X) :- sizes(X).")[0]
    assert "; there is size/1: another number of arguments" in causes("p(X) :- size(X,Y).")[0]


def test_a_run_without_an_instance_says_the_facts_are_missing():
    said = causes("p(X) :- size(X).\nq(X) :- p(X).", facts="")
    assert len(said) == 1 and said[0].startswith("no facts of an instance were given: size/1 has no rule in this code")


def test_conditions_never_true_together_are_said():
    assert causes("p(X) :- size(X), X > 7.\nq :- p(X).") == [
        "never true here, though they have rules: p/1, q/0; each condition of these rules has atoms, but never all together:\n    p(X) :- size(X), X > 7."]


@pytest.mark.parametrize("rule, why", [
    ("p(X) :- size(N), 1 <= X, X < N.", "X: only in comparisons (1 <= X; X < N), which gives no value: put X = 1..N-1 in place of its two bounds"),
    ("p(X,Y) :- size(X), not size(Y).", "Y: only after not (not size(Y)), which gives no value: add a positive atom that has all the values it can take"),
    ("p(X,Y) :- size(X).", "Y: no condition of the body has it: add one that gives its values, a positive atom with it"),
])
def test_an_unsafe_variable_has_its_cause(rule, why):
    assert causes("% a comment\n" + rule) == [f"{why}:\n    {rule}"]


def test_the_range_proposed_for_two_bounds_is_right():
    assert run("p(X) :- size(N), X = 1..N-1.\nsize(3).\n#show p/1.")["answers"] == [["p(1)", "p(2)"]]


def test_the_rules_are_those_of_the_encoding_after_a_template():
    code = '__apply_template__("@lib/reachability", (start, first), (edge, link), (reach, seen)).\nfirst(1).\nlink(1,2).\np(X) :- size(N), X <= N.'
    from core.library import load_libraries  # noqa: F401 - the library is there
    program, error, _ = expand(code)
    if error:
        pytest.skip(error)
    assert causes(code)[0].startswith("X:") and causes(code)[0].endswith("\n    p(X) :- size(N), X <= N.")
    assert causes(code.replace("X <= N", "seen(i), X = N"))[0].startswith("i is a constant")


def test_a_case_this_instance_has_not_is_not_said():
    facts = "kind(a,1). kind(b,1)."
    cases = "cost(X,5) :- kind(X,1).\ncost(X,9) :- kind(X,2)."
    assert causes(cases, facts) == []
    assert any("kind(X,2) matches no atom" in c for c in causes("cost(X,9) :- kind(X,2).", facts))  # nothing else gives cost
    assert any("kind(X,2) matches no atom" in c for c in causes(cases + "\n:- kind(X,2).", facts))  # a constraint that never holds
    assert any("matches no atom" in c for c in causes("cost(X,5) :- kind(X,1).\ncost(X,9) :- kind((X,Y),2).", facts))  # another form, not another case


def test_a_name_where_the_atoms_have_names_is_a_value_the_instance_has_not():
    from core.asp import run
    code, facts = "blocked(X) :- cell(X), move(X,up).\nfree(X) :- cell(X), not blocked(X).", "cell(1..3). move(1,down)."
    assert not any("is a constant" in c for c in run(code + "\n" + facts, own=(code, facts))["causes"])
    code, facts = "r(X) :- q(X), edge(x,Y).", "q(1..3). edge(1,2)."
    said = run(code + "\n" + facts, own=(code, facts))["causes"][0]
    assert said.startswith("x is a constant, not a variable") and "take another name only when it is another value" in said


def test_a_predicate_of_the_input_that_an_instance_has_not_is_no_wrong_name(tmp_path):
    from core.asp import run
    from core.folder import Folder
    from support import runner
    code, facts = "size(3).\nfree(X) :- X = 1..3, not obstacle(X,_).\n:- free(X), obstcle(X,_).", "start(1,1)."
    wrong = run(code + "\n" + facts, own=(code, facts))["causes"]
    assert sum("has no rule and no fact here" in c for c in wrong) == 2
    said = run(code + "\n" + facts, own=(code, facts, ["obstacle/2", "start/2"]))["causes"]
    assert len(said) == 1 and said[0].startswith("obstcle/2 has no rule and no fact here")
    (tmp_path / "instances").mkdir()
    (tmp_path / "instances" / "c1.lp").write_text("start(1,1).")
    (tmp_path / "instances" / "c2.lp").write_text("start(1,1). obstacle(2,2).")
    assert runner.inputs(Folder(tmp_path)) == {"start/2", "obstacle/2"}
