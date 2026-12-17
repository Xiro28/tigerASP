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
