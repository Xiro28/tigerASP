"""The comparison of a node's program with an independent encoding, on inputs a generator makes (tiger/compare.py),
and how done asks for it."""

from tiger import compare
from tiger.tests.test_session import GOOD, LOOSE
from tiger.tests.test_workbench import guess
from tiger.tools import Workbench

GRAPHS = "{ node(1..3) }.\n{ edge(X,Y) : node(X), node(Y), X != Y }.\n"


def test_the_generator_gives_the_smallest_inputs_first(tmp_path):
    node = guess(tmp_path)
    inputs, problems = compare.generate(node, GRAPHS)
    assert not problems and [] in inputs[:compare.SMALLEST]
    assert len(set(map(tuple, inputs))) == len(inputs) <= compare.INSTANCES
    assert all(a.startswith(("node(", "edge(")) for facts in inputs for a in facts)


def test_a_program_that_accepts_too_much_differs_from_the_encoding(tmp_path):
    node = guess(tmp_path)
    found = compare.compare(node, LOOSE, GOOD, GRAPHS)
    assert found.inputs and found.differences and not found.problems
    first = found.differences[0]
    assert "the program:" in first.text() and "the encoding:" in first.text()
    assert compare.compare(node, GOOD, GOOD, GRAPHS).agree


def test_what_keeps_a_comparison_from_being_made_is_said(tmp_path):
    node = guess(tmp_path)
    assert "does not run" in compare.compare(node, GOOD, GOOD, "{ node(1..3) ").text()
    assert "no answer set" in compare.compare(node, GOOD, GOOD, "a. :- a.").text()
    assert "no atom of the input predicates" in compare.compare(node, GOOD, GOOD, "{ a }.").text()


def test_the_tool_keeps_the_encoding_and_the_generator(tmp_path):
    node = guess(tmp_path)
    bench = Workbench(node)
    bench.write(LOOSE)
    assert "give the encoding and the generator" in bench.compare()
    said = bench.compare(encoding=GOOD, generator=GRAPHS)
    assert "they differ on" in said and "add the input as an example" in said
    assert compare.saved(node) == (GOOD, GRAPHS)
    bench.write(GOOD)
    assert "agree on all of them" in bench.compare()  # both kept


def test_done_asks_once_for_a_comparison_and_refuses_a_solution_the_encoding_disagrees_with(tmp_path, monkeypatch):
    monkeypatch.setenv("TIGER_COMPARE", "1")
    node = guess(tmp_path)
    bench = Workbench(node)
    bench.write(GOOD)
    assert node.solution is not None
    assert bench.done("solved").startswith("Not done: compare the solution with an independent encoding first")
    assert bench.done("solved") == "Done."  # asked once

    node = guess(tmp_path / "again")
    compare.save(node, LOOSE, GRAPHS)  # an encoding that accepts too much: the solution is right
    bench = Workbench(node)
    bench.write(GOOD)
    said = bench.done("solved")
    assert said.startswith("Not done: the solution and the encoding kept (oracle/) differ.")
    assert bench.done("the encoding is wrong: it chooses no cycle") == "Done."  # once for that pair


def test_few_generated_inputs_are_said_to_be_little_evidence():
    # in latin_diagonal, a generator `size(4).` made one input, and done took the agreement as a check
    from tiger.compare import Comparison
    assert "little evidence" in Comparison(inputs=1).text()
    assert "little evidence" not in Comparison(inputs=30).text()
