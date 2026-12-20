"""The review of the whole tree at the root's done (tiger/review.py): the reviewer's inputs checked on the solution,
only the disagreements said, once a session."""

from tiger import review
from tiger.tests.test_session import GOOD, LOOSE
from tiger.tests.test_workbench import guess
from tiger.tools import Workbench

ANSWER = """Two suspicions.
```json
[{"input": "node(1..2). edge(1,2).", "sat": false, "why": "no cycle: 2 has no edge out"},
 {"input": "node(1..2). edge(1,2). edge(2,1).", "sat": true, "why": "the cycle 1-2"},
 {"input": "colour(1).", "sat": false, "why": "not an input: left out"},
 {"input": "node(1).", "why": "no sat: left out"}]
```"""


def test_the_reviewers_answer_is_read_and_only_cases_on_the_inputs_the_solution_disagrees_with_are_said(tmp_path):
    node = guess(tmp_path)
    found = review.cases(ANSWER)
    assert [c.sat for c in found] == [False, True, False]
    Workbench(node).write(LOOSE)  # it accepts any choice of edges
    said = review.disagreements(node, found)
    assert len(said) == 1 and "node(1..2). edge(1,2)." in said[0] and "no answer set, the solution an answer set" in said[0]
    assert review.cases("nothing to say") == [] and review.cases("```json\n[]\n```") == []


def test_the_view_has_every_node_in_use(tmp_path):
    node = guess(tmp_path)
    Workbench(node).write(GOOD)
    seen = review.view(node)
    assert "(the whole problem)" in seen and "interface: input node/1, edge/2" in seen and "cycle(X,Y)" in seen


def with_a_part(node):
    """The reviewer looks where parts meet: a root with a subproblem (the review is for trees, not one node)."""
    import shutil
    (node.path / "sub").mkdir()
    shutil.copytree(node.path, node.path / "sub" / "part", ignore=shutil.ignore_patterns("sub", "_tiger*"))
    return node


def test_a_program_of_one_node_is_not_reviewed(tmp_path):
    node = guess(tmp_path)
    bench = Workbench(node)
    bench.reviewer = lambda root: '```json\n[{"input": "node(1..2). edge(1,2).", "sat": true, "why": "x"}]\n```'
    bench.write(GOOD)
    assert bench.done("solved") == "Done."  # no part meets another: compare checks a single program


def test_done_at_the_root_is_refused_once_by_the_reviews_disagreements(tmp_path):
    node = with_a_part(guess(tmp_path))
    asked = []
    misread = '```json\n[{"input": "node(1..2). edge(1,2).", "sat": true, "why": "a misreading"}]\n```'
    bench = Workbench(node)
    bench.reviewer = lambda root: asked.append(root) or misread
    bench.write(GOOD)
    said = bench.done("solved")
    assert said.startswith("Not done: a reviewer who saw the whole tree") and "node(1..2). edge(1,2)." in said
    assert bench.done("the reviewer misread it").startswith("Done.") and len(asked) == 1
    assert "## Review of the whole tree" in (node.path / "_tiger/.trace/attempts.md").read_text()

    node = with_a_part(guess(tmp_path / "good"))
    bench = Workbench(node)
    bench.reviewer = lambda root: ANSWER
    bench.write(GOOD)
    assert bench.done("solved").startswith("Done.")  # it agrees with every case (the part, unused, set aside)
