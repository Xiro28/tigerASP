"""Why a grounding that would end is too long (core/heavy.py), from the rules alone."""

import pytest

from core.heavy import heavy

PICK = "{ in(A,B) : link(A,B,_) }.\n"


@pytest.mark.parametrize("rule, starts", [
    ("cost(W) :- W = #sum{ L,A,B : in(A,B), link(A,B,L) }.", "W is a total of in/2, which a choice decides"),
    ("at(Y,P+1) :- in(X,Y), at(X,P), P < 90.", "P counts along in/2, which a choice decides"),
    ("joined(X,Y) :- joined(X,Z), in(Z,Y).", "joined/2 follows in/2, which a choice decides, from every X"),
])
def test_what_makes_too_many_atoms_is_said(rule, starts):
    said, = heavy(PICK + rule, PICK + rule)
    assert said.startswith(starts) and f":\n    {rule}\n" in said


@pytest.mark.parametrize("rule", [
    ":- W = #sum{ L,A,B : in(A,B), link(A,B,L) }, W > 9.",  # the total is in no atom
    "cost(W) :- W = #sum{ L,A,B : link(A,B,L) }.",  # one total, the facts give it
    "reached(Y) :- reached(X), in(X,Y).",
    "far(Y,D+1) :- link(X,Y,_), far(X,D), D < 9.",  # the facts give the links
    "has(B,N-1,T) :- take(T,B), has(B,N,T-1), T < 9.\n1 { take(T,B) : link(B,_,_) } 1 :- step(T).",
    "on(X,T+1) :- on(X,T), do(X,T), T < 9.\n{ do(X,T) : link(X,T,_) }.",  # steps of time: the choice is made at T
])
def test_the_other_rules_are_not_said(rule):
    assert heavy(PICK + rule, PICK + rule) == []


def test_a_choice_made_by_a_template_is_seen():
    rule = "cost(W) :- W = #sum{ L,A,B : in(A,B), link(A,B,L) }."
    assert heavy(rule, rule) == [] and len(heavy(rule, PICK + rule)) == 1
