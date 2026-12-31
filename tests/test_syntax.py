"""The causes of a syntax error (core/syntax.py), on the messages clingo gives."""

import re

import pytest
from clingo import ast

from core.asp import run
from core.syntax import refused


def causes(code: str) -> list[str]:
    """What is said of some code, as run() says it."""
    return run(code, own=(code, ""))["causes"]


@pytest.mark.parametrize("code, said", [
    ("a(1). b(1). #show a/1, b/1.", "write #show a/1. #show b/1."),
    ("p(X) :- a(X), b(Y), (X < Y ; X = 3).", 'a body has no "or"'),
    ("p(X) :- a(X), b(Y), (X < Y or X = 3).", 'a body has no "or"'),
    (":- a(X), not (b(X), c(X)).", "not is for one atom"),
    ("p(E) :- a(X), E = 2 * (1 - (X = 1)).", "a comparison is a condition, not a number"),
    ("p(N) :- N = 1 + #count{ X : a(X) }.", "never part of an operation"),
    (":- S = #sum{ X : a(X) } + #sum{ X : b(X) }, S > 3.", "never part of an operation"),
    (":- #count{ X : a(X) } > #count{ X : b(X) }.", "two aggregates are not compared directly"),
    ("p(M) :- M = #max{ C,X : a(X), C = #count{ Y : b(X,Y) } }.", "cannot be inside the braces of another"),
    ("p(M) :- M = #sum{ W : X, a(X,W) }.", "goes before the colon, #sum{ W,X : ... }"),
    ("Big(X) :- a(X).", "write big(...)"),
    ("MAX(X) :- a(X).", "write max(...)"),
    ("p(X) :- a(X), X mod 2 = 0.", "clingo has no mod: the modulo is \\, here X \\ 2"),
    ("p(Y) :- a(X), Y = (X + 1) % 4.\nq(X) :- a(X).", "% starts a comment"),
    ("p(M) :- a(N), M = 1 << N.", "X << N is X * 2**N"),
    ("p(X) :- X in 1..3.", "a range is X = 1..N"),
    ("#const MAXN = 3.", "write maxn, here"),
    ("a(1). :~ a(X). [1@2,X].", "none after it"),
    ("a(1). #minimize{ X : a(X) } @ 1.", "inside the braces"),
    (":- not { X : a(X) }.", "write #count in front"),
    (":- a(X), Y, b(X,Y).", "Y stands alone in the body"),
    ("p(X) :- a(X)\nq(1).", "no period ends the rule before it, so clingo reads the two as one: every rule ends with a period. The line without it: p(X) :- a(X)"),
    ("p(X) :- a(X)\n    b(X).", "there is no comma, if the rule goes on"),
    ("a(1).\np(X) :- a(X)", "the code ends inside a rule"),
    ("placeholder", 'the code is only "placeholder"')])
def test_a_syntax_error_has_its_cause(code, said):
    found = causes(code)
    assert found and said in found[0]
    assert not any(re.search(r"\bline \d", c) for c in found)  # the model does not see the numbers


def test_code_that_runs_and_unsafe_variables_are_as_before():
    assert causes("a(1..3). p(N) :- N = #count{ X : a(X) }.") == []
    assert "no condition of the body has it" in causes("p(X) :- q.  q.")[0]


def test_the_rules_the_causes_propose_are_right():
    ast.parse_string("""either(X,Y) :- dom(X), dom(Y), X < Y. both(X) :- a(X), b(X). size(G,N) :- group(G), N = #count{ X : in(X,G) }.
        :- #sum{ W,I : a(I,W) ; W,I,b : b(I,W) } > 3. :~ late(J). [1@2,J] #minimize{ W@2,J : late(J,W) }. p(Y) :- a(X), Y = X * 2**X, X \\ 2 = 0.
        :- #count{ X : num(X) } = 0. { pick(X) : num(X) }.""", lambda s: None)
    program = "a((1,2),(1,3)). a((1,9),(2,0)). a((2,0),(1,9)). less(X,Y) :- a(X,Y), X < Y. #show less/2."
    assert sorted(run(program)["answers"][0]) == ["less((1,2),(1,3))", "less((1,9),(2,0))"]


def test_an_error_of_a_template_is_not_put_on_the_own_rules():
    assert refused("a :- (b(1) ; c(1)).", 5, ["<block>:2:3-4: error: syntax error, unexpected ;"]) == []
    assert refused("a :- (b(1) ; c(1)).", 5, ["<block>:5:12-13: error: syntax error, unexpected ;"])


def test_a_pool_among_the_arguments_is_no_or():
    assert not any("or" in c.split() for c in causes("p((f(1);g(2))) :- a(X), X mod 2 = 0."))


def test_each_cause_is_said_once():
    code = "\n".join(f"p{i}(X) :- a(X), X mod 2 = {i}." for i in range(5))
    assert len(causes(code)) == 1


def test_a_predicate_with_the_name_of_an_operator_is_not_an_operator():
    from core.asp import run
    for code in ("ok(X) :- item(X), not in(X), X mod 2 = 0.", "1 { in(X) : item(X) } 2 :- item(Y), Y mod 2 = 0."):
        said = run(code + "\nitem(1..3).", own=(code, "item(1..3)."))["causes"]
        assert len(said) == 1 and said[0].startswith("clingo has no mod")
    code = "ok(X) :- item(X), X in (1..3)."
    assert run(code + "\nitem(1..3).", own=(code, "item(1..3)."))["causes"][0].startswith("clingo has no in")
