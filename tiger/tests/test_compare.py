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




def test_a_generator_that_fixes_some_facts_is_told_which(tmp_path):
    node = guess(tmp_path)
    fixed = "node(1..3).\n{ edge(X,Y) : node(X), node(Y), X != Y }.\n"
    said = compare.compare(node, GOOD, GOOD, fixed).text()
    assert "agree on all of them" in said and "Every input had `node(1). node(2). node(3).`" in said
    assert "Every input had" not in compare.compare(node, GOOD, GOOD, GRAPHS).text()  # the empty input among them


SOME = GOOD + "other :- edge(1,2), edge(2,3), edge(3,1).\n:- other, cycle(1,3).\n"  # some of the right answers
TRIANGLES = "node(1..3).\nedge(1,2). edge(2,3). edge(3,1).\n{ edge(1,3); edge(3,2); edge(2,1) }.\n"


def test_where_any_answer_is_accepted_a_program_that_finds_some_of_them_agrees(tmp_path):
    """Examples that say what an answer must be, not which ones there are: a program that finds fewer answers (a
    fixed construction, against every one) agrees with the encoding, one with a wrong answer still differs."""
    node = guess(tmp_path)
    assert not compare.any_answer(node)  # its examples count the answers (models, cautious, never)
    assert compare.compare(node, SOME, GOOD, TRIANGLES).differences
    for e in node.examples:
        e.expect.write_text('contains:\n  - "cycle(1,2). cycle(2,1). cycle(3,4). cycle(4,3)."\n'
                            if e.name == "two_loops" else "sat: true\n")
    assert compare.any_answer(node)
    assert compare.compare(node, SOME, GOOD, TRIANGLES).agree
    wrong = compare.compare(node, LOOSE, GOOD, TRIANGLES)
    assert wrong.differences and "the encoding has none like" in wrong.differences[0].program


def test_an_example_the_program_was_made_to_fit_is_contested(tmp_path):
    """A wrong example and a program made to fit it agree: the independent encoding tells them apart, and the
    example may then be written again (it is no longer kept as one the solution passes)."""
    import shutil
    from tiger import examples, state
    from tiger.node import Node
    from tiger.tests.test_blame import DEMO
    shutil.copytree(DEMO, tmp_path / "h", ignore=shutil.ignore_patterns("attempts*", "conversations"))
    node = Node(tmp_path / "h" / "sub" / "guess")
    right = node.solution
    (node.path / "examples" / "pair.in.lp").write_text("node(1..2). edge(1,2). edge(2,1).\n")
    (node.path / "examples" / "pair.expect.yaml").write_text("sat: false\n")  # wrong: 1 -> 2 -> 1 is one
    fitted = right + ":- #count { X : node(X) } = 2.\n"
    node.write_solution(fitted)
    found = compare.compare(node, fitted, right, "node(1..3).\n{ edge(X,Y) : node(X), node(Y), X != Y }.\n")
    assert list(found.contested) == ["pair"] and not found.agree
    assert "The encoding fails examples you wrote that the program passes" in found.text()
    assert state.load(node).contested == ["pair"]
    fixed = {"name": "pair", "input": "node(1..2). edge(1,2). edge(2,1).",
             "expect": {"contains": ["cycle(1,2). cycle(2,1)."]}}
    assert examples.write(node, [fixed]) == 1 and state.load(node).contested == []
    assert compare.contested(node, right, right) == {}


def test_examples_of_a_subproblem_worked_out_by_hand_are_small():
    from tiger import examples
    many = " ".join(f"edge({i},{i + 1})." for i in range(1, 8))
    found = examples.by_hand([{"name": "a", "input": many, "expect": {"models": 2}},
                              {"name": "b", "input": many, "expect": {"contains": ["x."]}},
                              {"name": "c", "input": "node(1..2). edge(1,2).", "expect": {"all": ["x."]}},
                              {"name": "d", "input": "node(1..8).", "expect": {"optimum": [3]}}])  # 8 facts
    assert [f.split(":")[0] for f in found] == ["example a", "example d"] and "contains (an answer set it must have)" in found[0]
