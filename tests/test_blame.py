"""How a constraint comes to be violated (core/blame.py)."""

from core.asp import run
from core.blame import COUNTED, LINES, Blame
from support.runner import constraints_of, statements_of


def blame(program: str, facts: str = "", values: dict | None = None, forced=None) -> list[str]:
    """The lines on the only constraint of a program, in its first answer set without it."""
    statements, (i,) = constraints_of(program)
    kept = [s for j, s in enumerate(statements) if j != i]
    atoms = run("\n".join(map(str, kept)) + "\n" + facts)["answers"][0]
    return Blame(kept + statements_of(facts), atoms, forced).lines(statements[i], values or {})


def test_the_chain_goes_back_to_the_choice_and_leaves_the_instance_out():
    said = blame("1 { put(X,C) : col(C) } 1 :- item(X). same(X,Y) :- put(X,C), put(Y,C), next(X,Y). :- same(X,Y).",
                 "item(1..2). col(r). next(1,2).", {"X": "1", "Y": "2"})
    assert said[0] == "same(1,2): by same(X,Y) :- put(X,C); put(Y,C); next(X,Y), from put(1,r), put(2,r)"
    assert said[1].startswith("put(1,r), put(2,r): chosen by") and len(said) == 2


def test_an_atom_that_is_not_true_says_the_one_condition_it_lacks():
    said = blame("{ on(X) : p(X) } 0. ok(X) :- p(X), on(X). :- p(X), not ok(X).", "p(1).", {"X": "1"})
    assert said[0] == "ok(1) is not true: ok(X) :- p(X); on(X) lacks only on(1)"


def test_an_aggregate_shows_what_it_counts_cut():
    said = blame("9 { on(X) : p(X) } 9. :- N = #count{ X : on(X) }, N > 3.", "p(1..9).", {"N": "9"})
    assert said[0].startswith("9 = #count { X: on(X) }: it counts (1) for on(1)") and said[0].endswith(f"and {9 - COUNTED} more")


def test_a_recursive_rule_is_said_once_with_how_many_times():
    said = blame("1 { at(1,P) : place(P) } 1. at(T+1,P) :- at(T,P), T < 40. :- at(40,P).", "place(a).", {"P": "a"}, {"at(1,a)"})
    assert "39 times in a row, from at(1,a)" in said[0]
    assert "chosen by" in said[1] and "the same in every answer set" in said[1] and len(said) == 2


def test_it_stays_short_and_a_cycle_ends():
    many = "".join(f"q{n}(X) :- q{n + 1}(X). " for n in range(30))
    said = blame(f"{{ q30(X) }} :- p(X). :- not q30(1), p(1). {many}".replace(":- not q30(1), p(1).", "") + "ok :- q0(1). :- not q30(2), ok.", "p(1).")
    assert len(said) <= LINES + 2
    assert len(blame("1 { e(a,b) } 1. r(X,Y) :- e(X,Y). r(Y,X) :- r(X,Y). :- r(X,Y), X < Y.", "", {"X": "a", "Y": "b"})) <= LINES + 1


def test_a_constraint_on_the_instance_alone_has_nothing_to_explain():
    assert blame("{ on(X) : p(X) }. big(X) :- p(X), X > 1. :- big(X).", "p(1..2).", {"X": "2"}) == []
