"""Where a grounding that was stopped comes from (core/explosion.py)."""

import time

from core.explosion import counted, explosion, explosion_line, explosion_text, head_atoms

FACTS = "size(60)."
PATHS = """cell(X,Y) :- size(S), X = 1..S, Y = 1..S.
link((A,B),(C,D)) :- cell(A,B), cell(C,D), A = C.
1 { next(X,Y) : link(X,Y) } 1 :- cell(A,B), X = (A,B).
far(X,Z,N+1) :- far(X,Y,N), next(Y,Z), N < 3600.
far(X,Y,1) :- next(X,Y)."""


def test_the_chain_goes_back_to_the_first_predicate_that_is_large():
    chain = explosion(PATHS, FACTS, 4)
    assert [s["what"] for s in chain] == ["far", "next", "link", "cell"]
    assert chain[-1]["atoms"] == 3600 and chain[1]["atoms"] > 100_000  # the atoms of a choice with bounds are counted too
    assert chain[-1]["joins"] == [("size/1", 1)]
    line = explosion_line(chain)
    assert line.startswith("far (") and line.endswith("cell (3,600 ground rules)") and "\n" not in line
    assert "It joins cell/2 (3,600 atoms) with cell/2 (3,600 atoms)" in explosion_text(chain)


def test_the_first_large_predicate_of_the_instance_ends_the_line():
    chain = explosion("pair(X,Y) :- n(X), n(Y).", "n(1..2000).", 3)
    assert [s["what"] for s in chain] == ["pair"] and explosion_line(chain).endswith("<- n/1 (2,000 atoms)")


def test_nothing_is_said_when_the_counts_say_nothing():
    assert explosion("a(X) :- n(X).", "n(1..10).", 3) == []
    held = "ok :- #count{ A,B,C,D : n(A), n(B), n(C), n(D), A+B+C+D = 0 } > 0."  # clingo stays inside one rule
    start = time.time()
    assert explosion(held, "n(1..400).", 2) == [] and time.time() - start < 8


def test_constraints_are_counted_by_what_they_read():
    chain = explosion("{ on(X,Y) : n(X), n(Y) }. :- on(X,Y), on(Y,Z), X != Z.", "n(1..200).", 3)
    assert chain[0]["what"] == ":-on" and chain[1]["what"] == "on"
    assert explosion_text(chain).startswith("1. the constraints on on, ")


def test_the_heads_clingo_writes():
    assert head_atoms("{a(1);b(2)}") == ["a(1)", "b(2)"] and head_atoms("a(1);d(1)") == ["a(1)", "d(1)"]
    assert head_atoms("#delayed(3)") == [] and head_atoms("") == [] and head_atoms("{a(1") == ["a(1"]
    rules, atoms = counted("{ p(X) : n(X) }. n(1..3). :- p(1), p(2).", 5)
    assert rules == {"p": 3, "n": 3, ":-p": 1} and atoms == {"p": 3, "n": 3}
