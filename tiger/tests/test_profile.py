"""The grounding profile: constraints by the predicate their body starts with, the rules behind each predicate with
their lines, and what grows in a grounding that does not end."""

from tiger import asp

HEAVY = """b(X) :- X = 1..40.
{ off(Y) } :- b(Y).
heavy(X) :- b(X), b(Y), b(Z), not off(Y), not off(Z).
:- off(X), off(Y), off(Z), X < Y, Y < Z.
"""
ENDLESS = "n(1..3).\nd(X,0) :- n(X).\nd(Y,D+1) :- d(X,D), n(Y).\n"


def test_the_heaviest_rules_and_constraints_are_named_with_their_lines():
    found = asp.profile(HEAVY, 20, HEAVY)
    assert found.ended
    keys = dict(found.by_head)
    assert keys["heavy/1"] == 40 ** 3 and keys[":- off/1"] == 40 * 39 * 38 // 6
    [text] = found.lines()
    assert "heavy/1 64k rules for 40 atoms (line 3: `heavy(X) :- b(X); b(Y); b(Z)" in text
    assert "constraints on off/1 9880 (line 4:" in text
    assert "heavy/1 64k rules for 40 atoms (line 3" in found.heavy(50, 10_000)


def test_a_grounding_that_does_not_end_still_says_what_grows():
    found = asp.profile(ENDLESS, 2, ENDLESS)
    assert not found.ended and found.by_head[0][0] == "d/2"
    [text] = found.lines()
    assert "and growing" in text and "the most: d/2" in text and "line 3: `d(Y,(D+1)) :- d(X,D); n(Y).`" in text


def test_the_first_atom_of_a_ground_rule():
    assert asp._first_atom("q(1,f(2,3)):-p(1).") == "q/2"
    assert asp._first_atom(":-2<#count{1:p(1);2:p(2)}.", 2) == "p/1"
    assert asp._first_atom(":-not r,p(1).", 2) == "r/0"


def test_a_template_s_own_predicate_names_the_application():
    from tiger.asp import _applied
    code = ('x(1).\n__apply_template__("@dumbo/reachable nodes", (start, x)).\n'
            '% __apply_template__("@dumbo/commented", (a, b)).\n'
            '__apply_template__("@dumbo/strongly connected components", (scc, s)).\n')
    assert _applied(code, "__same_scc_tiger_2/2") == "a template's own: @dumbo/strongly connected components, applied at line 4"
    assert _applied(code, ":- __reach_tiger_line_1/2") == "a template's own: @dumbo/reachable nodes, applied at line 2"
    assert _applied(code, "__dist_tiger_2_tiger_7/2").endswith("applied at line 4")  # nested: the outer one
    assert _applied(code, "__other_tiger_9/2") == "a template's own"
