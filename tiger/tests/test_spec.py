"""The specification: quotes checked against the text, the vocabulary against the interface, requirements listed in
a subproblem's text, and the rules tagged with them."""

from tiger import spec
from tiger.tests.test_decompose import GUESS_SPEC
from tiger.tests.test_session import guess  # noqa: F401 (fixture)
from tiger.tools import Workbench


def test_quotes_must_be_in_the_text(guess):
    assert spec.quoted(guess, "Every node has EXACTLY one chosen edge, leaving it")  # case, punctuation aside
    assert spec.quoted(guess, "choose edges ... need not form a single cycle")
    assert not spec.quoted(guess, "every node has two chosen edges")


def test_a_specification_is_written_only_when_right(guess):
    bench = Workbench(guess)
    said = bench.specify(GUESS_SPEC["vocabulary"][:2] + [{"predicate": "cycle/2", "role": "helper", "meaning": "m"}],
                         [{"text": "t", "quote": "not in the text at all"}])
    assert said.startswith("Not written") and "cycle/2 is an output of this node" in said
    assert "R1: the quote is not in the text" in said and not spec.exists(guess)
    said = bench.specify(**GUESS_SPEC, readings=["edges may repeat? no: a relation"])
    assert said.startswith("Written to spec.md") and spec.requirements(guess) == {
        "R1": "Every node has one chosen edge out.", "R2": "Every node has one chosen edge in."}
    assert "> every node has exactly one chosen edge leaving it" in spec.text(guess)
    assert "Readings chosen" in spec.text(guess)


def test_requirements_are_said_by_tagged_rules_or_by_subproblems(guess):
    Workbench(guess).specify(**GUESS_SPEC)
    assert spec.untagged(guess, "a :- b.") == ["R1", "R2"]
    assert spec.untagged(guess, "% R1 and R2: the counts\na :- b.") == []
    assert spec.tagged("p. % R3, see R10\n") == {"R3", "R10"}
    assert spec.section(guess, ["R2", "R9"]).endswith("R2. Every node has one chosen edge in.")


def test_a_tag_counts_only_on_a_rule_or_right_above_one():
    nono = ("% R1: the grid\nrow(R) :- height(H), R = 1..H.\n\n"
            "% R2: Verify row runs match row_clue\n% The subproblem already ensures it\n\n"
            "% R3: Same as above\n% covered by the subproblem\n")
    assert spec.tagged(nono) == {"R1"}
    assert spec.tagged("% R4: no filled cell\n% in a row with no clue\n:- r(R), f(R).\n") == {"R4"}
    assert spec.tagged("% R5: at the end, with no rule") == set()


def test_a_subproblem_that_is_not_applied_says_no_requirement(guess):
    from tiger.node import init
    Workbench(guess).specify(**GUESS_SPEC)
    unused = init(guess.path / "sub" / "unused", "Unused", ["edge/2"], [])
    unused.write_solution("% R1, R2: everything\n:- edge(X,X).\n")
    assert spec.untagged(guess, "a :- b.") == ["R1", "R2"]
    assert spec.untagged(guess, '__apply_template__("@tiger/unused", (edge, edge)).\n') == []


def test_a_quote_not_in_the_text_gets_the_closest_words_of_the_text(tmp_path):
    # in nono, the model quoted "every row and column reads as its clue" 10 times
    from tiger.node import init
    from tiger import spec
    node = init(tmp_path / "p", "p", ["h/1"], ["f/2"], "Fill some cells so that every row and\nevery column reads as "
                                                       "its clue: the runs match.")
    _, problems = spec.write(node, [{"predicate": "h/1", "role": "input", "meaning": "m"},
                                    {"predicate": "f/2", "role": "output", "meaning": "m"}],
                             [{"text": "rows and columns match their clues",
                               "quote": "Fill some cells ... so that every row and column reads as its clue"}])
    assert problems == ["R1: the quote is not in the text, word for word: 'Fill some cells ... so that every row and "
                        "column reads as its clue'; the closest words of the text: 'so that every row and every "
                        "column reads as its clue' (copy them)"]
