"""Why a grounding never ends (core/endless.py), from the rules alone."""

import pytest

from core.asp import run_limited
from core.endless import endless

HEAD = "step(1..9).\n1 { move(T,X) : item(X) } 1 :- step(T).\nitem(1..3).\n"


def test_an_inertia_without_its_steps_is_said_with_the_domain_used_elsewhere():
    said, = endless(HEAD + "on(X,0) :- item(X).\non(X,T) :- on(X,T-1), not move(T,X).\nseen(T) :- on(X,T).")
    assert said.startswith("nothing limits T, so the grounding never ends:\n    on(X,T) :- on(X,T-1), not move(T,X).\n") and said.endswith("add to the body step(T), that your other rules use")


@pytest.mark.parametrize("rules, name", [
    ("d(1,0).\nd(X,D+1) :- d(Y,D), edge(Y,X).", "D"),
    ("p(1).\np(Y) :- p(X), Y = X + 1.", "Y"),
    ("p(5).\np(X-1) :- p(X), X < 9.", "X"),
    ("a(0).\nb(X+1) :- a(X).\na(X) :- b(X).", "X"),
    ("{ gone(3) }.\nat((1,1),0).\nat((R,C),T+1) :- at((R,C),T), not gone(T).", "T"),
])
def test_a_number_that_only_grows_is_said(rules, name):
    said, = endless(rules)
    assert f"nothing limits {name}," in said


@pytest.mark.parametrize("rules", [
    "on(X,0) :- item(X).\non(X,T) :- on(X,T-1), step(T), not move(T,X).",
    "on(X,0) :- item(X).\non(X,T+1) :- on(X,T), T < 9.",
    "on(X,0) :- item(X).\non(X,T+1) :- on(X,T), last(N), T+1 <= N.",
    "p(1).\np(Y) :- p(X), Y = X + 1, Y = 1..9.",
    "h(3,0).\nh(N+1,T) :- h(N,T-1), move(T,X).\nh(N-1,T) :- h(N,T-1), move(T,X).",  # N moves with T, that has a limit
    "reach(1).\nreach(Y) :- reach(X), edge(X,Y).",
    "p(0).\np((X+1)\\7) :- p(X).",
    "next(X,X+1) :- item(X).",
    "p(X-1) :- item(X), p(X), X > 0.",
])
def test_a_number_with_a_limit_is_not_said(rules):
    assert endless(HEAD + rules) == []


def test_it_is_in_the_causes_of_a_grounding_that_is_stopped():
    code = "p(1).\np(X+1) :- p(X)."
    result = run_limited(code, ground_limit=2, own=(code, ""))
    assert result["status"] == "UNKNOWN" and result["causes"][0].startswith("nothing limits X")


def test_a_not_on_what_no_choice_decides_is_said_to_stop_it_where_it_is_true():
    said, = endless("at(0,0).\nat(X,N+1) :- at(X,N), not stop(N).")
    assert said.startswith("nothing limits N but not stop/1, so the grounding goes on until it is true:") and "does not help" not in said
    result = run_limited("at(0,0).\nat(X,N+1) :- at(X,N), not stop(N).\nstop(N) :- last(N). last(10).", ground_limit=20)
    assert result["status"] == "SAT"  # it does end
    said, = endless("{ stop(5) }.\nat(0,0).\nat(X,N+1) :- at(X,N), not stop(N).")
    assert said.startswith("nothing limits N, so the grounding never ends")
