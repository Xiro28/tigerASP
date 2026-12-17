"""Planning and decomposition: a fresh node is planned before its first draft (--decompose auto), a plan may split
it into subproblems given by name, text and interface only, and the node then composes them."""

import pytest

from tiger import arguments, checks, tree
from tiger.node import Node
from tiger.session import Session, decompose_mode
from tiger.tests.test_session import APPLY_DEG, GOOD, SUB, Tools, guess, root_with_examples  # noqa: F401 (fixture)
from tiger.tools import FLAT, Workbench

TWO_PARTS = [{"name": "choose", "description": "Some edges, as cycle.", "input": ["node/1", "edge/2"],
              "output": ["cycle/2"]},
             {"name": "degree", "description": "Every node has one cycle edge in and one out.",
              "input": ["node/1", "cycle/2"], "output": []}]
TRI = "node(1..3). edge(1,2). edge(2,3). edge(3,1)."


def test_a_fresh_node_is_planned_before_its_first_draft(guess):
    llm = Tools([("write", {"program": GOOD})],
                [("plan", {"parts": [{"name": "guess", "description": "an edge out of each node"},
                                     {"name": "count", "description": "one edge into each node"}],
                           "split": False, "reason": "two rules"})],
                [("write", {"program": GOOD})], [("done", {"reason": "it passes"})])
    report = Session(llm, turns=6, decompose="auto").run(guess)
    assert report.ended == "done" and guess.solution == GOOD
    assert llm.results[0].startswith("Not written: plan first") and "plan it first (plan)" in llm.questions[0]
    assert llm.results[1] == "Planned: one program for this node, its parts in the to-do list. Write the draft now."
    assert "plan" in llm.offered[0] and "decompose" in llm.offered[0] and "plan" not in llm.offered[-1]
    assert "## Plan: one program (guess, count)" in guess.attempts
    assert "A node with no program is planned first" in report.node.path.joinpath(
        "conversations", "001-session.yaml").read_text()  # the system prompt says when to split


def test_a_node_with_a_program_or_a_resumed_draft_is_not_planned_again(guess):
    guess.write_solution(GOOD)
    llm = Tools([("edit", {"old_text": "{ cycle(X,Y)", "new_text": "{ cycle(X,Y)"})], [("done", {"reason": "r"})])
    Session(llm, turns=3, decompose="auto").run(guess, hint="again")
    assert llm.results[0].startswith("Edited.") and "plan" not in llm.offered[0]


def test_a_plan_that_splits_writes_the_subproblems_and_the_node_composes_them(tmp_path):
    root = root_with_examples(tmp_path)
    composed = '__apply_template__("tiger/choose").\n__apply_template__("tiger/degree").\n'
    llm = Tools([("plan", {"parts": TWO_PARTS, "split": True, "reason": "a guess and a check"})],
                # sub/choose (one level down: too deep to split again, so no plan): its examples first
                [("add_examples", {"examples": [{"name": "tri", "input": TRI, "expect": {
                    "contains": ["cycle(1,2). cycle(2,3). cycle(3,1)."]}}], "reason": "a triangle"}),
                 ("write", {"program": "{ cycle(X,Y) : edge(X,Y) }.\n"})], [("done", {"reason": "any edges"})],
                # sub/degree
                [("add_examples", {"examples": [
                    {"name": "ok", "input": "node(1..2). cycle(1,2). cycle(2,1).", "expect": {"sat": True}},
                    {"name": "bad", "input": "node(1..2). cycle(1,2).", "expect": {"sat": False}}],
                    "reason": "one in, one out"}),
                 ("write", {"program": ":- node(Y), #count { X : cycle(X,Y) } != 1.\n"
                                       ":- node(X), #count { Y : cycle(X,Y) } != 1.\n"})],
                [("done", {"reason": "the counts"})],
                # back on the root: its program applies them
                [("write", {"program": composed})], [("done", {"reason": "it applies both"})])
    report = Session(llm, turns=5, depth=1, decompose="auto").run(root)
    planned = next(r for r in llm.results if "written, with" in r)  # plan's, after the sessions on the parts
    assert "tiger/choose: written, with 0 examples (its session writes them first)" in planned
    assert "tiger/degree: solved" in planned and 'write it (write), applying its subproblems' in planned
    assert report.ended == "done" and root.solution == composed and checks.status(root) == "solved"
    assert [c.path.name for c in root.children] == ["choose", "degree"]
    assert all(tree.solved(c) for c in root.children) and "## Decomposition into choose, degree" in root.attempts


def test_always_splits_the_root_and_never_splits_nothing(guess):
    always = Workbench(guess, plan_first=True, must_split=True)
    said = always.plan([{"name": "all", "description": "the whole"}], False, "short")
    assert said.startswith("Not planned: this run decomposes the problem") and not always.planned
    assert always.plan([{"name": "all", "description": "x"}], True, "r").startswith("Not planned: a split has at least 2")
    never = Workbench(guess, can_split=False)
    assert never.decompose([SUB], APPLY_DEG, "r").startswith("This node cannot be split")
    assert [t["function"]["name"] for t in never.offered()].count("decompose") == 0
    llm = Tools([("write", {"program": GOOD})], [("done", {"reason": "r"})])
    Session(llm, turns=3, decompose="never").run(guess)
    assert "plan" not in llm.offered[0] and "decompose" not in llm.offered[0] and llm.results[0].startswith("The draft")
    assert decompose_mode("ALWAYS") == "always"
    with pytest.raises(ValueError):
        decompose_mode("sometimes")


def test_decompose_writes_the_good_subproblems_and_reports_the_others(tmp_path):
    root = root_with_examples(tmp_path)
    bare = {k: v for k, v in SUB.items() if k != "examples"}
    text = Workbench(root).decompose([bare, dict(bare, name="Bad"), {"name": "nodesc"}, "junk"], APPLY_DEG, "r")
    assert "Not written: Bad: the name must be lowercase" in text
    assert "Not written: nodesc: description: Field required" in text and "Not written: subproblem 4: an object" in text
    assert "tiger/deg: written, with 0 examples" in text and "This node's code was not recorded" in text
    assert [c.path.name for c in root.children] == ["deg"] and root.solution is None
    again = Workbench(root).decompose([dict(SUB, name="Bad")], "", "r")
    assert again.startswith("Nothing written") and "lowercase" in again


def test_a_decomposition_without_code_leaves_the_program_to_write(tmp_path):
    root = root_with_examples(tmp_path)
    text = Workbench(root).decompose([SUB], "", "degrees")
    assert "tiger/deg: written, with 3 examples" in text and root.solution is None
    assert 'write it (write), applying its subproblems (__apply_template__("tiger/deg", ...)' in text


def test_a_draft_that_does_not_run_is_no_reason_to_decompose(guess):
    bench = Workbench(guess)
    bench.write("cycle(X,Y) :- edge(X,Y), X < 0.\n")  # runs, and is recorded: the best so far
    said = [bench.write(f"p(X) :- q({i}).\n") for i in range(FLAT + 1)]  # unsafe: none runs
    assert all(s.startswith("The draft has 1 lines. It does not run") for s in said) and bench.flat == 0
    ran = [bench.write(f"cycle(X,Y) :- edge(X,Y), X < 0, {i} = {i}.\n") for i in range(FLAT)]
    assert "ran and did no better than the best attempt (failing now:" in ran[-1]


def test_the_decompose_task_ends_only_once_the_node_is_split(guess):
    guess.write_solution(GOOD)
    bench = Workbench(guess, task="decompose")
    assert bench.done("r").startswith("Not done: this session decomposes the node")
    llm = Tools([("done", {"reason": "r"})], [("ask", {"blocker": "part", "question": "how?", "evidence": "e"})])
    report = Session(llm, turns=3, decompose="never").run(guess, task="decompose")  # a solved node: still a session
    assert report.ended == "ask" and "This session decomposes the node" in llm.questions[0]
    assert "decompose" in llm.offered[0]  # the task splits, whatever the mode


def test_the_decompose_task_splits_before_any_draft(tmp_path):
    root = root_with_examples(tmp_path)
    root.write_solution(GOOD)
    llm = Tools([("edit", {"old_text": "{ cycle(X,Y)", "new_text": "{ cycle(X,Y)"})],
                [("decompose", {"subproblems": [SUB], "reason": "degrees are general"})],
                [("write", {"program": GOOD})], [("done", {"reason": "sub solved"})],  # sub/deg: too deep to split
                [("write", {"program": APPLY_DEG})], [("done", {"reason": "it applies deg"})])
    report = Session(llm, turns=4, depth=1, decompose="never").run(root, task="decompose")
    assert llm.questions[0].startswith("Decompose this node: split it into subproblems first")
    assert llm.results[0].startswith("Not written: this session decomposes the node: call decompose first")
    assert root.solution == APPLY_DEG and report.ended == "done"


def test_always_splits_a_root_that_has_a_program(guess):
    guess.write_solution(GOOD)
    llm = Tools([("write", {"program": GOOD})], [("ask", {"blocker": "part", "question": "q", "evidence": "e"})])
    Session(llm, turns=3, decompose="always").run(guess, hint="again")
    assert llm.results[0].startswith("Not written: plan first") and "plan" in llm.offered[0]
    assert "This run decomposes the problem: plan it first (plan), with split true" in llm.questions[0]


def test_arguments_are_validated_item_by_item():
    good, wrong = arguments.validate(arguments.Part, [{"name": "a", "description": "x", "input": "p/1"},
                                                      {"name": "b", "description": "y", "extra": 1}], "part")
    assert [g["name"] for g in good] == ["b"] and wrong == ["a: input: Input should be a valid list"]
    assert good[0]["title"] == "" and good[0]["input"] == []
    schema = arguments.schema(arguments.Part)
    assert schema["required"] == ["name", "description"] and "$defs" not in schema and "title" in schema["properties"]
