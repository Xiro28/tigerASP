"""The form of the output: what a problem asks for, read from its text, against what an encoding shows."""

from pathlib import Path

import pytest
import yaml

from core.validate import output_asked, output_errors, shown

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
