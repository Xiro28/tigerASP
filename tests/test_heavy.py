"""Why a grounding that would end is too long (core/heavy.py), from the rules alone."""

import pytest

from core.heavy import heavy

PICK = "{ in(A,B) : link(A,B,_) }.\n"


@pytest.mark.parametrize("rule, starts", [
    ("cost(W) :- W = #sum{ L,A,B : in(A,B), link(A,B,L) }.", "W is a total of in/2, which a choice decides"),
    ("at(Y,P+1) :- in(X,Y), at(X,P), P < 90.", "P counts along in/2, which a choice decides"),
    (":- W = #sum{ L,A,B : in(A,B), link(A,B,L) }, room(M), W + 1 > M.", "W is a total of in/2, which a choice decides, given to a variable of a constraint"),
    ("joined(X,Y) :- joined(X,Z), in(Z,Y).", "joined/2 follows in/2, which a choice decides, from every X"),
])
def test_what_makes_too_many_atoms_is_said(rule, starts):
    said, = heavy(PICK + rule, PICK + rule)
    assert said.startswith(starts) and f":\n    {rule}\n" in said


@pytest.mark.parametrize("rule", [
    ":- room(M), #sum{ L,A,B : in(A,B), link(A,B,L) } > M - 1.",  # the total is in no atom and in no variable
    ":- W = #sum{ L,A,B : link(A,B,L) }, room(M), W > M.",  # one total, the facts give it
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


def test_the_total_of_a_constraint_is_said_after_what_makes_atoms():
    kept, given = "cost(W) :- W = #sum{ L,A,B : in(A,B), link(A,B,L) }.", ":- W = #sum{ L,A,B : in(A,B), link(A,B,L) }, W > 9."
    said = heavy(PICK + given + "\n" + kept, PICK + given + kept)
    assert "kept in cost/1" in said[0] and "a variable of a constraint" in said[1] and "in place of W = #sum{ ... }, W + D > M write #sum{ ... } > M - D" in said[1]


def test_the_total_compared_itself_grounds_less_and_says_the_same():
    import clingo
    facts = "{ in(1..11) }. value(X,2**X) :- in(X). weight(X,2**X) :- X = 1..11. room(1000). "

    def rules(constraint):
        control, models = clingo.Control(["0", "--warn=none"]), set()
        control.add("base", [], facts + constraint + " #show in/1.")
        control.ground([("base", [])])
        control.solve(on_model=lambda m: models.add(str(sorted(m.symbols(shown=True)))))
        return control.statistics["problem"]["lp"]["rules"], models
    given, itself = rules(":- W = #sum{ V,X : in(X), weight(X,V) }, room(M), W + 1 > M."), rules(":- room(M), #sum{ V,X : in(X), weight(X,V) } > M - 1.")
    assert given[1] == itself[1] and given[0] > 10 * itself[0]
