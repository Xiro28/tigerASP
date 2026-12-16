"""state.json: what tiger remembers to choose a step, apart from the log for a human."""

import shutil
from pathlib import Path

from tiger import attempts, state
from tiger.agent import Agent
from tiger.node import Node, init

DEMO = Path(__file__).parent.parent / "demo" / "hamiltonian"


def test_a_new_node_has_an_empty_state(tmp_path):
    node = init(tmp_path / "n", "N", ["a/1"], ["b/1"])
    assert state.load(node) == state.State()
    state.update(node, lambda s: s.reviewed.append(3))
    assert state.load(node).reviewed == [3] and (node.path / state.FILE).exists()


def test_an_older_node_is_read_from_its_log(tmp_path):
    node = init(tmp_path / "n", "N", ["a/1"], ["b/1"])
    node.log("## Examples written by the model: one, two")
    node.log("## Example one kept against the solution\nwhy")
    node.log("## Reviewed attempt 2: done")
    node.log("## Examples checked against the text: 0 new")
    node.log("## Decomposition declined\none concern")
    s = state.load(node)
    assert s.model_written == ["one", "two"] and s.disputed == ["one"] and s.reviewed == [2] and s.text_reviewed
    assert s.declined_at == 0  # no attempt after the decline


def test_once_written_the_log_is_not_read_back(tmp_path):
    node = init(tmp_path / "n", "N", ["a/1"], ["b/1"])
    state.save(node, state.State())
    node.log("## Examples checked against the text: 0 new")  # a heading written (or edited) by hand
    assert not state.load(node).text_reviewed and not Agent.text_reviewed(node)


def test_a_decline_holds_until_the_next_attempt(tmp_path):
    root = init(tmp_path / "r", "R", ["node/1"], ["p/1"])
    state.update(root, lambda s: setattr(s, "declined_at", len(attempts.all_of(root))))
    assert Agent.declined(root) and "decompose" not in Agent.choices(root)
    attempts.record(root, "p(X) :- node(X).\n", "encode")
    assert not Agent.declined(root)


def test_the_demos_need_no_state_file(tmp_path):
    shutil.copytree(DEMO, tmp_path / "h", ignore=shutil.ignore_patterns("attempts*", "state.json"))
    assert state.load(Node(tmp_path / "h")) == state.State()
