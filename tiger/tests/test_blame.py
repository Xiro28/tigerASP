"""Blame across levels: a subproblem stubbed by a free choice of its outputs."""

import json
import shutil
from pathlib import Path

import pytest

from tiger import blame, checks, context, examples, state, tree as tree_
from tiger.node import Node

DEMO = Path(__file__).parent.parent / "demo" / "hamiltonian"
# connected, wrong: it reaches only two steps from the first node; its two examples (3 nodes) do not notice
SHORT_SIGHTED = ("first(X) :- X = #min { Y : node(Y) }.\n"
                 "reached(X) :- first(X).\n"
                 "reached(Y) :- first(X), cycle(X,Y).\n"
                 "reached(Z) :- first(X), cycle(X,Y), cycle(Y,Z).\n"
                 ":- node(X), not reached(X).\n")


@pytest.fixture
def tree(tmp_path) -> Node:
    shutil.copytree(DEMO, tmp_path / "h", ignore=shutil.ignore_patterns("attempts*", "conversations"))
    return Node(tmp_path / "h")


def test_a_subproblem_that_cannot_give_what_the_node_needs_is_blamed(tree):
    connected = Node(tree.path / "sub" / "connected")
    connected.write_solution(SHORT_SIGHTED)
    assert checks.status(connected) == "solved" and checks.status(tree) == "failing"
    [finding] = blame.blame(tree)
    assert finding.example == "square" and finding.verdict == "child" and finding.child == "connected"
    example = finding.counterexample
    assert example["expect"] == {"sat": True} and "cycle(3,4)." in example["input"] and "node(4)." in example["input"]
    assert examples.problems([example]) == []  # it is a well-formed example of the subproblem


def test_a_node_whose_own_rules_are_wrong_is_blamed(tree):
    tree.write_solution('__apply_template__("@tiger/guess", (cycle, chosen)).\n'
                        '__apply_template__("@tiger/connected", (cycle, chosen)).\n')  # cycle/2 is never defined
    found = blame.blame(tree)
    assert found and all(f.verdict == "parent" for f in found) and all(f.counterexample is None for f in found)


def test_a_node_that_passes_or_applies_nothing_is_not_looked_at(tree, tmp_path):
    assert blame.blame(tree) == []
    guess = Node(tree.path / "sub" / "guess")
    guess.write_solution("{ cycle(X,Y) : edge(X,Y) }.\n")
    assert blame.blame(guess) == []  # no subproblems


def test_the_counterexample_step_writes_it_into_the_subproblem(tree):
    connected = Node(tree.path / "sub" / "connected")
    connected.write_solution(SHORT_SIGHTED)
    assert "Where the failure is" in context.blame_text(tree)
    assert "The tool `subproblem` writes what the node needs" in context.blame_text(tree)
    lines = examples.write_counterexamples(tree)
    assert lines == ["@tiger/connected: example from_parent_square (square of this node)"]
    assert checks.status(connected) == "failing" and not tree_.settled(connected)
    assert examples.write_counterexamples(tree) == []  # written once
    assert "## Counterexample from @tiger" in connected.attempts


def test_blame_is_kept_with_the_attempt(tree):
    from tiger import attempts
    connected = Node(tree.path / "sub" / "connected")
    connected.write_solution(SHORT_SIGHTED)
    attempts.sync(tree)
    first = blame.blame_cached(tree)
    saved = json.loads((attempts.current(tree).path / blame.FILE).read_text())
    assert [f["verdict"] for f in saved["findings"]] == [f.verdict for f in first] == ["child"]
    connected.write_solution((DEMO / "sub" / "connected" / "solution.lp").read_text())  # fixed: computed again
    assert blame.blame_cached(tree) == []


def test_a_subproblem_gets_examples_taken_from_the_parents(tree):
    """With the subproblems stubbed and the expected answer set forced, what each application gets and gives is fixed:
    an example of it, with no LLM, that counts first there (as the human's do at the root)."""
    found = blame.derive(tree, tree.solution, {"square", "triangle", "no_way_back"})
    square = "cycle(1,2). cycle(2,3). cycle(3,4). cycle(4,1)."
    guess = {e["name"]: e for e in found["guess"]}
    assert guess["parent_square"]["expect"] == {"contains": [square]}
    assert "edge(1,2)." in guess["parent_square"]["input"] and "node(4)." in guess["parent_square"]["input"]
    assert {e["name"]: e["expect"] for e in found["connected"]} == {"parent_square": {"sat": True},
                                                                    "parent_triangle": {"sat": True}}
    assert "no_way_back" not in str(found)  # sat: false says nothing a part must give
    lines = examples.write_derived(tree, tree.solution)
    assert sorted(line.split(":")[0] for line in lines) == ["@tiger/connected", "@tiger/guess"]
    assert "2 examples taken from this node's examples (parent_square, parent_triangle)" in lines[0]
    connected = Node(tree.path / "sub" / "connected")
    assert {"parent_square", "parent_triangle"} <= state.human(connected)
    assert "parent_square" not in state.model_written(connected) and "one_loop" in state.model_written(connected)
    assert checks.status(Node(tree.path / "sub" / "guess")) == "solved"  # the right program passes them
    assert examples.write_derived(tree, tree.solution) == []  # the same again: nothing written


def test_a_subproblem_that_passes_the_derived_examples_may_dispute_its_own(tree):
    examples.write_derived(tree, tree.solution)
    connected = Node(tree.path / "sub" / "connected")
    (connected.path / "examples" / "one_loop.expect.yaml").write_text("sat: false\n")  # wrong by its text
    assert context.failing_only_own(connected) == {"one_loop"}


def test_a_judged_example_gives_its_accepted_answer_set_to_derive_from(tree):
    """An example judged by a checker has no answer set written: the one its judge accepts from the node's program is
    forced instead. An application whose input only is fixed must still have an answer set there."""
    (tree.path / "judge.py").write_text("import sys\nlines = [l for l in sys.stdin if l.strip()]\n"
                                        "sys.exit(0 if len(lines) == 4 else 1)\n")
    (tree.path / "examples" / "square.expect.yaml").write_text("judge: judge.py\n")
    found = blame.derive(tree, tree.solution, {"square"})
    [guess] = found["guess"]
    [cycle] = guess["expect"]["contains"]
    assert guess["name"] == "parent_square" and cycle.count("cycle(") == 4  # one direction: the one judged
    assert found["connected"] == [{"name": "parent_square", "input": found["connected"][0]["input"],
                                   "expect": {"sat": True}}]
    (tree.path / "judge.py").write_text("import sys\nsys.exit(1)\n")  # nothing accepted: nothing to derive from
    assert blame.derive(tree, tree.solution, {"square"}) == {}


def test_an_output_the_parent_does_not_fix_is_said_by_what_is_fixed(tmp_path):
    """Two outputs, one fixed by the parent's answer and one not: the fixed one is said (brave), the other is not."""
    from tiger.node import init
    root = init(tmp_path / "r", "R", ["item/1"], ["picked/1"])
    (root.path / "examples" / "e.in.lp").write_text("item(1..2).\n")
    (root.path / "examples" / "e.expect.yaml").write_text('all: ["picked(1)."]\n')
    part = init(root.path / "sub" / "pick", "Pick", ["item/1"], ["chosen/1", "spare/1"])
    part.write_solution("chosen(1) :- item(1).\n{ spare(X) : item(X) }.\n")
    code = '__apply_template__("@tiger/pick").\npicked(X) :- chosen(X).\n'
    [example] = blame.derive(root, code, {"e"})["pick"]
    assert example["expect"] == {"sat": True, "brave": "chosen(1)."} and example["input"] == "item(1). item(2)."
