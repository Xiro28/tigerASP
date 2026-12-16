"""Blame across levels: a subproblem stubbed by a free choice of its outputs."""

import json
import shutil
from pathlib import Path

import pytest

from tiger import blame, checks, context
from tiger.agent import Agent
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
    assert Agent.example_problems([example]) == []  # it is a well-formed example of the subproblem


def test_a_node_whose_own_rules_are_wrong_is_blamed(tree):
    tree.write_solution('__apply_template__("tiger/guess", (cycle, chosen)).\n'
                        '__apply_template__("tiger/connected", (cycle, chosen)).\n')  # cycle/2 is never defined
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
    assert "## Where the failure is" in context.describe(tree)
    assert "counterexample" in Agent.choices(tree)
    report = Agent(None).counterexample(tree)
    assert report.lines == ["tiger/connected: example from_parent_square (square of this node)"]
    assert checks.status(connected) == "failing" and [c.path.name for c in Agent.pending(tree)] == ["connected"]
    assert "counterexample" not in Agent.choices(tree)  # written once
    assert "## Counterexample from tiger" in connected.attempts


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
