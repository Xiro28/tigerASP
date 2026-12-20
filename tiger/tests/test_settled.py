"""Whether a node is solved, known without running its examples again when its attempt failed and nothing changed."""

import os
import shutil
import time

from tiger import attempts, checks, tree
from tiger.node import Node
from tiger.tests.test_session import DEMO, LOOSE


def test_a_recorded_failure_stands_until_a_file_of_the_node_changes(tmp_path, monkeypatch):
    shutil.copytree(DEMO, tmp_path / "h", ignore=shutil.ignore_patterns("attempts*", "conversations", "sub",
                                                                        "solution.lp", "_tiger"))
    node = Node(tmp_path / "h")
    node.write_solution(LOOSE)
    attempts.sync(node)  # recorded, with its failures
    assert tree.known_failing(node) and not tree.solved(node)
    ran = []
    monkeypatch.setattr(checks, "check_all", lambda *a, **k: ran.append(1) or [])
    assert not tree.solved(node) and not ran  # no example run again
    monkeypatch.undo()
    example = next((node.path / "examples").iterdir())
    later = time.time() + 5
    os.utime(example, (later, later))  # an example changed: checked again
    assert not tree.known_failing(node)
