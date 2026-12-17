"""state.json: what tiger remembers about a node, apart from the log for a human."""

import shutil
from pathlib import Path

from tiger import state
from tiger.node import Node, init

DEMO = Path(__file__).parent.parent / "demo" / "hamiltonian"


def test_a_new_node_has_an_empty_state(tmp_path):
    node = init(tmp_path / "n", "N", ["a/1"], ["b/1"])
    assert state.load(node) == state.State()
    state.update(node, lambda s: s.reviewed.append(3))
    assert state.load(node).reviewed == [3] and (node.path / state.FILE).exists()


def test_once_written_the_log_is_not_read_back(tmp_path):
    node = init(tmp_path / "n", "N", ["a/1"], ["b/1"])
    state.save(node, state.State())
    node.log("## Reviewed attempt 2: done")  # a heading written (or edited) by hand
    assert state.load(node).reviewed == []


def test_keys_no_longer_used_are_ignored(tmp_path):
    node = init(tmp_path / "n", "N", ["a/1"], ["b/1"])
    (node.path / state.FILE).write_text('{"text_reviewed": true, "declined_at": 4, "reviewed": [1]}\n')
    assert state.load(node) == state.State(reviewed=[1])


def test_the_demos_need_no_state_file(tmp_path):
    shutil.copytree(DEMO, tmp_path / "h", ignore=shutil.ignore_patterns("attempts*", "state.json"))
    assert state.load(Node(tmp_path / "h")) == state.State()
