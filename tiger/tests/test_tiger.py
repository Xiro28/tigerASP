import shutil
from pathlib import Path

import pytest

from tiger import asp, checks, templates
from tiger.node import Node, init

DEMO = Path(__file__).parent.parent / "demo" / "hamiltonian"


@pytest.fixture
def tree(tmp_path) -> Node:
    shutil.copytree(DEMO, tmp_path / "hamiltonian")
    for folder in (tmp_path / "hamiltonian").rglob("attempts"):  # start with no attempts
        shutil.rmtree(folder)
    for log in (tmp_path / "hamiltonian").rglob("attempts.md"):
        log.unlink()
    return Node(tmp_path / "hamiltonian")


def test_tree_layout(tree):
    assert [c.path.name for c in tree.children] == ["connected", "guess"]
    assert all(c.path.parent == tree.path / "sub" for c in tree.children)
    assert tree.children[1].template_name == "tiger/guess"
    assert tree.children[1].root == tree
    assert tree.inputs == ["node/1", "edge/2"] and tree.outputs == ["cycle/2"]
    assert [e.name for e in tree.examples] == ["no_way_back", "square", "triangle"]


def test_demo_is_solved(tree):
    for node in [*tree.descendants(), tree]:
        assert checks.status(node) == "solved", [o.text() for o in checks.check_all(node)]


def test_helpers_become_local(tree):
    text = templates.template_of(Node(tree.path / "sub" / "connected"))
    assert "__first(X)" in text and "(reach,__reached)" in text and "#false :- node(X); not __reached(X)." in text
    assert "(link,cycle)" in text  # interface predicates keep their name


def test_failures_are_reported(tree):
    tree.write_solution('__apply_template__("tiger/guess").\n')  # the connectivity check left out
    outcomes = {o.example: o for o in checks.check_all(tree)}
    assert outcomes["triangle"].ok
    assert outcomes["no_way_back"].status == checks.FAIL
    assert outcomes["square"].status == checks.FAIL and "expected to be rejected" in outcomes["square"].reason


def test_syntax_error_is_an_error(tree):
    tree.write_solution("cycle(X,Y) :- edge(X,Y)\n")
    assert {o.status for o in checks.check_all(tree)} == {checks.ERROR}


def test_open_and_decomposed(tmp_path):
    root = init(tmp_path / "p", "P", ["a/1"], ["b/1"])
    assert checks.status(root) == "open"
    init(tmp_path / "p" / "notes", "Not a subproblem", [], [])  # outside sub/: not a child
    assert checks.status(root) == "open" and Node(tmp_path / "p" / "notes").parent is None
    part = init(tmp_path / "p" / "sub" / "part", "Part", ["a/1"], ["b/1"])
    deep = init(tmp_path / "p" / "sub" / "part" / "sub" / "deep", "Deep", ["a/1"], ["b/1"])
    assert checks.status(root) == "decomposed"
    assert root.children == [part] and part.children == [deep] and deep.root == root
    assert part.template_name == "tiger/part" and deep.template_name == "tiger/part/deep"


def test_promote_to_library(tree):
    templates.promote(Node(tree.path / "sub" / "connected"), "connected_from_min")
    assert ("lib/connected_from_min", "The chosen edges are connected") in templates.available(tree)
    tree.write_solution('__apply_template__("tiger/guess").\n__apply_template__("lib/connected_from_min").\n')
    assert checks.status(tree) == "solved"


def test_timeout():
    assert asp.solve("p(X) :- X = 1..100000000.", timeout=0.5).status == "TIMEOUT"


def test_forcing_is_exact():
    program = "{ b(1..2) }.\n" + checks.forcing(["b(1)"], ["b/1"])
    assert [m.atoms for m in asp.solve(program, models=0).models] == [["__expected(b(1))", "b(1)"]]


def test_manual_solution_becomes_an_attempt(tree):
    from tiger import attempts
    guess = Node(tree.path / "sub" / "guess")
    assert attempts.all_of(guess) == []
    first = attempts.sync(guess)
    assert first.number == 1 and first.info["action"] == "manual" and (first.passed, first.total) == (2, 2)
    assert attempts.sync(guess).number == 1  # nothing new
    assert "## Attempt 1: manual, 2/2 passed" in guess.attempts


def test_a_worse_attempt_does_not_replace_the_solution(tree):
    from tiger import attempts
    good = tree.solution
    attempts.sync(tree)
    worse = attempts.record(tree, '__apply_template__("tiger/guess").\n#show cycle/2.\n', "refine",
                            reason="no connectivity", parent=1, conversation="conversations/001-refine.json")
    assert (worse.number, worse.passed, worse.info["from"]) == (2, 1, 1)
    assert tree.solution == good and attempts.current(tree).number == 1
    assert worse.info["conversation"] == "conversations/001-refine.json"
    assert "not kept as the solution" in tree.attempts and "- square: fail" in tree.attempts
    assert [o.status for o in worse.outcomes].count("fail") == 2

    same = attempts.record(tree, good + "% the same, again\n", "refine", parent=2)
    assert tree.solution.endswith("% the same, again\n")  # as good as the best: the latest wins
    attempts.restore(tree, 2)
    assert attempts.current(tree).number == 2 and same.number == 3


def test_hand_edit_after_attempts_is_recorded(tree):
    from tiger import attempts
    attempts.sync(tree)
    tree.write_solution('__apply_template__("tiger/guess").\n')
    attempts.restore(tree, 1)  # restore first keeps the hand-written solution as an attempt
    assert [a.info["action"] for a in attempts.all_of(tree)] == ["manual", "manual"]
    assert attempts.current(tree).number == 1
    assert "not kept" not in tree.attempts  # the hand-written one was the solution until the restore


def test_changed_examples_refresh_the_current_attempt(tree):
    from tiger import attempts
    first = attempts.sync(tree)
    (tree.path / "examples" / "triangle.expect.yaml").write_text('contains: ["cycle(1,2)."]\n')
    again = attempts.sync(tree)
    assert again.number == first.number and (again.passed, again.total) == (2, 3)


def test_expansion_is_deterministic(tree):
    first, second = templates.expand(tree), templates.expand(tree)
    assert first == second and "__reached_1(X)" in first


def test_holdout_is_checked_but_never_shown_to_the_agent(tree):
    from tiger import context, lint
    held = tree.path / "holdout"
    held.mkdir(exist_ok=True)
    for f in held.iterdir():
        f.unlink()
    (held / "secret.in.lp").write_text("node(1..2). edge(1,2). edge(2,1). special_marker_atom(7).\n")
    (held / "secret.expect.yaml").write_text("models: 1\n")
    assert [e.name for e in tree.holdout] == ["secret"] and [e.name for e in tree.examples] == ["no_way_back", "square", "triangle"]
    assert [o.status for o in checks.check_all(tree, holdout=True)] == ["pass"]
    assert "special_marker_atom" in " ".join(i.text for i in lint.lint(tree, holdout=True))  # not an input
    assert "special_marker_atom" not in " ".join(i.text for i in lint.lint(tree))
    assert "secret" not in context.describe(tree) and "special_marker_atom" not in context.describe(tree)
