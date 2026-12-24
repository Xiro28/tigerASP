"""How to write again the rules that ground too much (core/shrink.py)."""

import itertools

import clingo

from core.asp import statements
from core.causes import T
from core.shrink import heavy_keys, shrunk, split

MOVES = """step(1..3). bin(1..3). { move(S,A,B) : bin(A), bin(B), A != B } = 1 :- step(S).
size(0,B,1) :- bin(B). in(0,B,1,B) :- bin(B).
size(S,A,N-1) :- move(S,A,B), size(S-1,A,N), N > 0.
size(S,B,N+1) :- move(S,A,B), size(S-1,B,N).
size(S,C,N) :- move(S,A,B), size(S-1,C,N), C != A, C != B.
in(S,B,N+1,X) :- move(S,A,B), size(S-1,B,N), size(S-1,A,M), in(S-1,A,M,X).
in(S,A,P,X) :- move(S,A,B), size(S-1,A,N), in(S-1,A,P,X), P < N.
in(S,B,P,X) :- move(S,A,B), in(S-1,B,P,X).
in(S,C,P,X) :- move(S,A,B), in(S-1,C,P,X), C != A, C != B.
:- move(S,A,B), size(S-1,A,0).
:- move(S,A,B), size(S-1,A,M), in(S-1,A,M,X), size(S-1,B,N), N > 0, in(S-1,B,N,Y), X > Y."""


def names():
    return (f"part{n}" for n in itertools.count(1))


def one(rule: str) -> list[str]:
    return split(next(s for s in statements(rule)[0] if s.ast_type == T.Rule), names())


def answers(code: str) -> set:
    control, found = clingo.Control(["0", "--warn=none"]), set()
    control.add("base", [], code + "\n#show move/3. #show in/4.")
    control.ground([("base", [])])
    control.solve(on_model=lambda m: found.add(frozenset(map(str, m.symbols(shown=True)))))
    return found


def test_a_split_encoding_has_the_same_answer_sets():
    free, code = names(), []
    rules = [s for s in statements(MOVES)[0] if s.ast_type == T.Rule]
    parts = [split(s, free) for s in rules]
    assert sum(map(bool, parts)) >= 5
    for rule, instead in zip(rules, parts):
        code += instead or [str(rule)]
    assert answers("\n".join(code)) == answers(MOVES) and len(answers(MOVES)) > 1


def test_a_variable_goes_with_the_literals_that_read_it():
    assert one(":- on(X,Y), at(Y,Z), far(X,Z,V), big(V).") == ["part1(X,Z) :- far(X,Z,V); big(V).", ":- on(X,Y); at(Y,Z); part1(X,Z)."]
    assert one("a(X,Y) :- b(X,Y), on(X,Z).") == ["a(X,Y) :- b(X,Y); on(X,_)."]
    assert one("a(X,Y) :- b(X), c(Y).") == []  # the head has them all
    assert one("a(X) :- b(X), #count{ Y : c(X,Y,Z) } > 1, d(Z).") == []  # an aggregate reads it: it stays
    assert one("a(X,S) :- b(X,Y), S = Y + T, d(T).") == []  # S = Y + T needs both: neither can go alone


def test_a_conditional_literal_stays_whole():
    rules = one(":- on(X,Y), at(Y,Z), far(Z,X) : big(X).")
    assert statements("\n".join(rules))[1] == ""


def test_only_what_is_heavy_is_split():
    assert shrunk(MOVES, MOVES, ["size"]) and "in(S,B,N+1,X)" not in shrunk(MOVES, MOVES, ["size"])[-1]
    text = shrunk(MOVES, MOVES, [":-move"])
    assert len(text) == 1 and text[0].count("in place of") == 1
    held = "pair(X,Y) :- n(X), n(Y). far(X) :- pair(X,Y), pair(Y,Z), pair(Z,W), n(W)."
    assert "in place of  far(X)" in shrunk(held, held, ["pair"])[0]  # clingo is held inside far, that no count names


def test_a_total_of_its_own_totals_is_added_one_part_at_a_time():
    code = "size(X,S+1) :- node(X), S = #sum{ T,C : child(X,C), size(C,T) }."
    said = shrunk(code, code, [])
    assert len(said) == 1 and said[0].startswith("size/2 is a total of other size/2") and "upto(X,D,S+V)" in said[0]
    assert shrunk("size(X,S) :- node(X), S = #sum{ T,C : child(X,C), own(C,T) }.", "", []) == []


def test_a_start_carried_through_a_recursion_with_no_choice():
    code = "under(X,Y) :- child(X,Y). under(X,Z) :- under(X,Y), child(Y,Z)."
    assert shrunk(code, code, ["under"])[0].startswith("under/2 carries X through the whole recursion")
    assert shrunk(code, code + " { child(X,Y) : e(X,Y) }.", ["under"]) == []  # core/heavy.py says it


def test_a_number_counted_by_a_template_along_chosen_links():
    template = "__pos(Y,P+1) :- __pos(X,P), next(X,Y), P < 9. __pos(1,1)."
    own = "{ next(X,Y) : e(X,Y) }."
    said = shrunk(own, own + template, ["__pos", "next"])
    assert len(said) == 1 and "in a template" in said[0] and "take the call away" in said[0]


def test_a_choice_among_too_many_values():
    code = "1 { at(K,X) : place(X) } 1 :- step(K)."
    assert "for each K times each X" in shrunk(code, code, ["at"])[0]
    assert shrunk(code, code, ["other", "at"]) == []  # it is not what grounds most


def test_the_heavy_keys_come_from_the_heaviest_instance_and_the_chain():
    small = {"heaviest": [{"key": "a", "ground": 90_000}]}
    large = {"heaviest": [{"key": "b", "ground": 900_000}, {"key": "c", "ground": 60_000}, {"key": ":-b", "ground": 200_000}]}
    assert heavy_keys({"i": small, "j": large}, []) == ["b", ":-b"]
    assert heavy_keys({}, [{"what": "d", "rules": 70_000}, {"what": "e", "rules": 10}]) == ["d"]
