"""The rules in words (core/cnl.py), and the clingo manual that says them in the same way."""

import pytest

from core.cnl import in_words
from core.llm import PROMPTS

MANUAL = (PROMPTS / "clingo.md").read_text(encoding="utf-8")
EXAMPLES = [(a.strip(), b.strip()) for a, b in zip(MANUAL.splitlines(), MANUAL.splitlines()[1:]) if b.startswith(" " * 8)]


def said(rule: str) -> str:
    return in_words(rule).splitlines()[1].strip()


@pytest.mark.parametrize("rule, words", EXAMPLES)
def test_the_manual_says_a_rule_as_the_translator_does(rule, words):
    assert said(rule) == words


def test_the_manual_has_every_form():
    assert len(EXAMPLES) == 21


@pytest.mark.parametrize("rule, words", [
    ("{ a(X) : b(X) } = 2.", "Choose exactly 2 of the atoms a(X) where X is any value such that b(X) is true."),
    ("1 { a(X) : b(X) } 3.", "Choose at least 1 and at most 3 of the atoms a(X) where X is any value such that b(X) is true."),
    ("{ a(X) : b(X) } 0..1.", "Choose at most 0..1 (every value of 0..1 is a bound, all at once) of the atoms a(X) where X is any value such that b(X) is true."),
    ("x :- 2 { b(Y) : c(Y) }.", "x is true when at least 2 are true of the atoms b(Y) where Y is any value such that c(Y) is true."),
    ("x :- { b(Y) : c(Y) } 0..1.", "x is true when at most 0..1 are true of the atoms b(Y) where Y is any value such that c(Y) is true."),
    ("x :- 2 < #count{ Y : c(Y) }.", "x is true when the number of distinct Y such that c(Y) is true is more than 2."),
    ("#maximize{ W@2,I : p(I,W) }.", "The best answer has the largest sum of W over the distinct (W,I) such that p(I,W) is true, at level 2."),
    ("p(T+1) :- p(T), step(T).", "For every T: p(T+1) is true when p(T) is true and step(T) is true."),
    ("x(Z) :- Z = (3+1)/2.", "For every Z: x(Z) is true when Z = (3+1)/2."),
    ("a;b.", "at least one is true of: a; b."),
    ('__apply_template__("@lib/r", (link, edge)).', 'The template "@lib/r" is applied, where its link is your edge.'),
])
def test_a_rule_in_words(rule, words):
    assert said(rule) == words


def test_a_template_applied_comes_with_its_description():
    words = in_words('__apply_template__("@lib/R", (link, edge), (reach, far)).', {"@lib/r": "Finds the nodes (`reach/1`)."})
    assert words.splitlines()[1].strip() == ('The template "@lib/R" is applied, where its link is your edge, its reach is your far. '
                                             "What it does: Finds the nodes (`reach/1`).")


def test_an_encoding_in_words_has_its_rules_as_written_without_comments():
    assert in_words("% the start\nreach(X) :-  start(X). % from it\n\n:- reach(X),\n   bad(X).") == (
        "reach(X) :- start(X).\n    For every X: reach(X) is true when start(X) is true.\n"
        ":- reach(X), bad(X).\n    It is wrong when there is X such that reach(X) is true and bad(X) is true.")


def test_a_code_that_does_not_parse_has_no_words():
    assert in_words("reach(X) :- start(X)") == ""
