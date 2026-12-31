"""What runs but seldom says what was meant (core/doubtful.py), and the choices that leave no answer set."""

import pytest

from core.asp import run
from core.doubtful import doubtful
from support.runner import unsat_causes, unsat_text


def test_bounds_no_choice_can_have_are_said():
    said, = doubtful("p(1..3).\n1 { q(X) : p(X) } 0.", "UNSAT", [])
    assert said.startswith("a choice of at least 1 and at most 0 atoms cannot be made")


def test_a_choice_of_no_atom_is_said():
    assert "never makes one true" in doubtful("0 { q(X) : p(X) } 0.", "SAT", [["a"]])[0]
    assert doubtful("0 { q(X) : p(X) }.", "SAT", [["a"]]) == []


def test_one_choice_for_all_the_cases_is_said_only_when_unsat():
    code = "{ q(X,Y) : p(X), p(Y) } 1."
    assert "at most 1 atom in all, over every value of X, Y" in doubtful(code, "UNSAT", [])[0]
    assert doubtful(code, "SAT", [["q(1,2)"]]) == [] and doubtful("{ q(X,Y) : p(Y) } 1 :- p(X).", "UNSAT", []) == []


def test_a_choice_that_took_nothing_is_said_only_when_an_answer_set_is_empty():
    code = "{ n(N) : num(N) } 1."
    assert "this choice may take nothing" in doubtful(code, "SAT", [[]])[0]
    assert doubtful(code, "SAT", [["n(1)"]]) == [] and doubtful("1 { n(N) : num(N) } 1.", "SAT", [[]]) == []


FACTS = "score(1,5). score(2,5). score(3,4). late(1..3). weight(J,W) :- score(J,W). move(1,2). move(2,3). n(3). in(1..3). item(1..3)."


def lost(rule: str) -> list[str]:
    return [c for c in run(rule + "\n" + FACTS, own=(rule, FACTS))["causes"] if "equal tuples once" in c]


@pytest.mark.parametrize("rule, cases", [
    ("total(V) :- V = #sum{ S : score(I,S), in(I) }.", "with S=5: I=1 and I=2"),
    ("#minimize{ 1 : move(_,_) }.", "_=1, _=2 and _=2, _=3"),
    (":~ late(J), weight(J,W). [W]", "with W=5: J=1 and J=2"),
])
def test_cases_that_count_once_are_said_with_an_example(rule, cases):
    said, = lost(rule)
    assert cases in said and rule.replace(" ", "").rstrip(".") in said.replace(" ", "")


@pytest.mark.parametrize("rule", [
    "total(V) :- V = #sum{ S,I : score(I,S) }.",
    "total(I,V) :- V = #sum{ S : score(I,S) }, item(I).",
    "total(V) :- V = #sum{ I : score(I,S) }.",  # S is not in the tuple, but each I has one
    "#minimize{ W,J : late(J), weight(J,W) }.",
    "#minimize{ N : n(N) }.",
    "many(N) :- N = #count{ S : score(I,S) }.",  # how many S, whatever I is
])
def test_tuples_that_lose_nothing_are_not_said(rule):
    assert lost(rule) == []


def test_it_is_in_the_causes_of_a_run():
    code = "1 { q(X) : p(X) } 0."
    assert run(code + "\np(1..3).", own=(code, "p(1..3)."))["causes"][-1].startswith("a choice of at least 1")


def test_a_choice_whose_numbers_make_it_unsat_is_found():
    program = "{ q(X) : p(X) } 1.\nused(X) :- q(X).\n:- p(X), not used(X), X < 3.\n:- p(X), not q(X), X > 1."
    unsat = unsat_causes(program, "p(1..3).", {}, {})
    assert not unsat["found"] and [c["rule"] for c in unsat["choices"]] == ["1 >= { q(X): p(X) }."] and unsat["pairs"] == []
    assert "It has an answer set when one of these choices may take any number of atoms" in unsat_text(unsat | {"instance": "a"})


def test_a_choice_is_shown_as_it_is_written():
    assert ":\n    1 { q(X) : p(X) } 0 :- r.\n" in doubtful("1 { q(X) : p(X) } 0 :- r.", "SAT", [["a"]])[0]
    assert ":\n    { q(X,Y) : p(X), p(Y) } 1.\n" in doubtful("{ q(X,Y) : p(X), p(Y) } 1.", "UNSAT", [])[0]


@pytest.mark.parametrize("rule, first, value", [
    ("cum(P,T,S) :- pos(P), team(T), S = #sum{ I,V : at(I,Q), Q <= P, score(I,T,V) }.", "I", "V"),
    ("#minimize{ J,W : late(J), weight(J,W) }.", "J", "W"),
    (":~ late(J), weight(J,W). [J,W]", "J", "W"),
])
def test_a_total_of_the_numbers_of_the_elements_is_said(rule, first, value):
    said, = doubtful(rule, "SAT", [["a"]])
    assert f"adds {first}, the first term of its tuple" in said and f"to add {value} write {value}, {first}." in said


@pytest.mark.parametrize("rule", [
    "cum(P,T,S) :- pos(P), team(T), S = #sum{ V,I : at(I,Q), Q <= P, score(I,T,V) }.",
    "tot(S) :- S = #sum{ V,I : score(I,V) }.",
    "tot(S) :- S = #sum{ I,V : score(I,V) }.",  # one atom: it does not tell which is the value
    "tot(S) :- S = #count{ I,V : at(I,Q), score(I,V) }.",  # nothing is added
    "tot(S) :- S = #sum{ 1,I : at(I,Q), score(I,V) }.",
    "tot(S) :- S = #sum{ N,I : at(I,N), at(N,I), V = N + I, score(I,V) }.",
])
def test_a_total_of_values_is_not_said(rule):
    assert not any("first term of its tuple" in text for text in doubtful(rule, "SAT", [["a"]]))


def test_a_tuple_that_counts_each_value_once_is_not_said():
    code = "1 { color(X,C) : col(C) } 1 :- node(X).\n#minimize{ 1,C : color(X,C) }."
    facts = "node(1..4). col(1..2)."
    assert not any("equal tuples once" in c for c in run(code + "\n" + facts, own=(code, facts))["causes"])
    code = "1 { color(X,C) : col(C) } 1 :- node(X).\n#minimize{ W,C : color(X,C), price(C,W) }."
    assert not any("equal tuples once" in c for c in run(code + "\n" + facts + " price(1..2,5).", own=(code, facts))["causes"])


def test_a_total_of_what_is_chosen_is_not_said_to_add_the_number_of_an_element():
    code = "1 { end(J,T) : time(T) } 1 :- job(J).\n#minimize{ T,J : end(J,T), time(T) }."
    assert not any("first term of its tuple" in text for text in doubtful(code, "SAT", [["a"]]))
    code = "{ in(I) } :- item(I,_).\n#maximize{ I,V : in(I), item(I,V) }."  # the number of what is chosen, in place of its value
    assert any("adds I, the first term of its tuple" in text for text in doubtful(code, "SAT", [["a"]]))


def test_runs_that_were_stopped_do_not_say_unsat(monkeypatch):
    from support import runner
    monkeypatch.setattr(runner, "run_limited", lambda *_, **__: {"status": "UNKNOWN", "answers": []})
    unsat = unsat_causes("{ q(X) : p(X) }.\n:- q(1).\n:- not q(1).", "p(1..3).", {}, {})
    said = unsat_text(unsat | {"instance": "a"})
    assert unsat["undecided"] == 3 and "still UNSAT" not in said and "no answer set was found (3 of these runs were stopped or not made" in said
    monkeypatch.undo()
    unsat = unsat_causes("{ q(X) : p(X) }.\n:- q(1).\n:- not q(1).", "p(1..3).", {}, {})
    assert unsat["undecided"] == 0 and len(unsat["found"]) == 2
