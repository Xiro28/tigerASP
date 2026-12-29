"""The shared library: a template solved in one tree, applied in another, with its examples."""

import re
import shutil
from pathlib import Path

import pytest

from tiger import checks, context, library, templates
from tiger.node import Node, init

DEMO = Path(__file__).parent / "demo" / "hamiltonian"


@pytest.fixture
def shared(tmp_path, monkeypatch) -> Path:
    folder = tmp_path / "shared"
    monkeypatch.setenv(library.ENV, str(folder))
    return folder


@pytest.fixture
def tree(tmp_path) -> Node:
    shutil.copytree(DEMO, tmp_path / "h", ignore=shutil.ignore_patterns("attempts*", "conversations"))
    return Node(tmp_path / "h")


def test_no_library_unless_it_is_set(monkeypatch, tree):
    monkeypatch.delenv(library.ENV, raising=False)
    assert library.entries() == [] and library.search("graph") == []
    with pytest.raises(ValueError, match="no shared library"):
        library.add(Node(tree.path / "sub" / "guess"))


def test_a_template_is_shared_with_its_examples_and_applied_elsewhere(shared, tree, tmp_path):
    guess = Node(tree.path / "sub" / "guess")
    entry = library.add(guess)
    assert entry.template_name == "lib/guess" and (shared / "guess" / "examples" / "forced.in.lp").exists()
    assert '__template__("lib/guess")' in entry.definition
    assert all(o.ok for o in library.check(entry))
    assert library.add(guess) == entry  # the same template: not twice
    other = init(tmp_path / "other", "Pick one successor per node", ["node/1", "edge/2"], ["cycle/2"])
    (other.path / "examples" / "tri.in.lp").write_text("node(1..3). edge(1,2). edge(2,3). edge(3,1).\n")
    (other.path / "examples" / "tri.expect.yaml").write_text('contains: ["cycle(1,2). cycle(2,3). cycle(3,1)."]\n')
    other.write_solution('__apply_template__("lib/guess").\n')
    assert checks.status(other) == "solved"
    assert '"lib/guess"' in context.find_templates(other, "one edge in and one edge out")


def test_a_node_applying_its_own_trees_templates_is_not_shared(shared, tree):
    assert "its own tree" in library.shareable(tree)
    with pytest.raises(ValueError, match="cannot be shared"):
        library.add(tree)


def test_the_tree_hides_shared_templates_too(shared, tree):
    library.add(Node(tree.path / "sub" / "guess"))
    text = re.sub(r"^hide_templates:.*\n", "", (tree.path / "problem.md").read_text(), flags=re.M)  # the demo's own
    (tree.path / "problem.md").write_text(text.replace("output: [cycle/2]", 'output: [cycle/2]\nhide_templates: ["lib/*"]'))
    assert templates.is_hidden(tree, "lib/guess") and '"lib/guess"' not in context.find_templates(tree, "guess successor")


def test_search_ranks_by_the_words_of_the_text(shared, tree):
    library.add(Node(tree.path / "sub" / "guess"))
    library.add(Node(tree.path / "sub" / "connected"))
    assert [e.name for e in library.search("every node reached from the smallest node")][0] == "connected"


