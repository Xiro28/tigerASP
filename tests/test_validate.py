"""The form of the output: what a problem asks for, read from its text, against what an encoding shows."""

from pathlib import Path

import pytest
import yaml

from core.validate import gives_output, output_asked, output_errors, shown

ASKED = {"assign/3": "assign(R,C,V)"}
PROBLEMS = sorted((Path(__file__).resolve().parents[1] / "benchmarks").glob("*/*/problem.md"))


@pytest.mark.parametrize("path", PROBLEMS, ids=lambda p: p.parent.name)
def test_the_form_is_read_from_the_text_of_every_problem(path):
    assert set(output_asked(path.read_text())) == set(yaml.safe_load((path.parent / "meta.yaml").read_text())["output"])


def test_a_text_without_a_form_asks_for_nothing():
    assert output_asked("Compute reach(X) from edge(X,Y).\nOutput: reach/1.") == {} and output_errors("a.", {}) == []


@pytest.mark.parametrize("code", ["assign(1,1,2).", "assign(1,1,2).\n#show assign/3.", "a((1,1),2).\n#show assign(R,C,V) : a((R,C),V).",
                                  "assign(1,1,2). total(3).\n#show assign/3. #show total/1."])
def test_an_output_in_the_form_asked_has_no_error(code):
    assert output_errors(code, ASKED) == []


def test_the_pair_of_a_template_in_the_output_is_said():
    error, = output_errors("assign((1,1),2).\n#show assign/2.", ASKED)
    assert "asks for assign(R,C,V), that is assign/3" in error and "shows assign/2" in error and "#show assign(R,C,V) : ..." in error


def test_an_output_not_shown_is_said():
    assert "does not show it" in output_errors("assign(1,1,2). b.\n#show b/0.", ASKED)[0] and shown("a. b(1). #show.") == set()


@pytest.mark.parametrize("code, expected", [
    ("assign(1,1,2). ok(X) :- assign(X,_,_).", None),
    ("ok. :- not assign(1,1,2). :- not assign(1,2,1).", None),
    ("ok. :- not assign(1,1,2).", "assign(1, 1, 2)")])
def test_a_program_given_its_output_is_a_test(code, expected):
    assert gives_output(code, ASKED, expected)


@pytest.mark.parametrize("code", [
    "1 { assign(R,C,V) : value(V) } 1 :- cell(R,C). cell(1,1). value(1..2).",  # chosen, facts of other predicates
    "assign(R,C,V) :- clue(R,C,V).", "{ assign(1,1,2) }.",
    "ok. :- not assign(1,1,2).",  # one constraint: it may break a symmetry
    ":- not assign(1,1,V), value(V). :- not ok(1). :- not ok(2). :- assign(1,1,2). :- assign(1,1,3)."])
def test_a_program_that_finds_its_output_is_not(code):
    assert not gives_output(code, ASKED, "assign(1,1,2) assign(1,2,1)")
