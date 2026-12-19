"""The agent: a session per node with a scripted LLM that calls tools; the tools, and the checks behind them."""

import shutil
from pathlib import Path

import pytest

from tiger import attempts, checks, context, examples, splits, state, tree
from tiger.llm import Conversation, load_conversation
from tiger.node import Node, init
from tiger.session import Session
from tiger.tests.scripted import Tools  # noqa: F401 (the other tests take it from here)
from tiger.tools import Workbench, definitions, run_program

DEMO = Path(__file__).parent.parent / "demo" / "hamiltonian"
GOOD = "{ cycle(X,Y) : edge(X,Y) } = 1 :- node(X).\n:- node(Y), #count { X : cycle(X,Y) } != 1.\n"
LOOSE = "{ cycle(X,Y) : edge(X,Y) }.\n"


@pytest.fixture
def guess(tmp_path) -> Node:
    shutil.copytree(DEMO / "sub" / "guess", tmp_path / "guess", ignore=shutil.ignore_patterns("attempts*", "solution.lp"))
    return Node(tmp_path / "guess")


def test_a_session_writes_edits_and_ends_with_done_its_drafts_recorded_by_tiger(guess):
    llm = Tools([("write", {"program": LOOSE})],
                [("edit", {"old_text": "{ cycle(X,Y) : edge(X,Y) }.", "new_text": GOOD.strip()})],
                [("done", {"reason": "it passes"})])
    report = Session(llm, turns=10).run(guess, hint="keep it short")
    assert report.ended == "done" and report.turns == 3 and report.tools == {"write": 1, "edit": 1, "done": 1}
    assert llm.results[0].startswith("The draft has 1 lines. 1 of 2 examples pass. Recorded as attempt 1")
    assert llm.results[1].startswith("Edited. All 2 examples pass. Recorded as attempt 2: the solution now.")
    assert "<system-reminder>" in llm.results[1] and "call done" in llm.results[1] and llm.results[2] == "Done."
    assert guess.solution == GOOD and checks.status(guess) == "solved"
    first, second = report.tried
    assert second.info["action"] == "draft" and second.info["conversation"] == "_tiger/.trace/conversations/001-session.yaml"
    saved = load_conversation(guess.path / "_tiger/.trace/conversations" / "001-session.yaml")
    assert "You are" in saved["system"] and "Hint from the user: keep it short" in saved["messages"][0]["parts"][0]["content"]
    assert [m.kind for m in Conversation.load(guess.path / "_tiger/.trace/conversations" / "001-session.yaml").messages] == [
        "request", "response", "request", "response", "request", "response", "request"]  # it goes on (--resume)
    assert (guess.path / "_tiger/.trace/conversations" / ".gitignore").read_text() == "*\n"
    assert "Examples" in llm.questions[0] and "@dumbo/" in llm.questions[0]
    assert "## Session (done, 3 turns)" in guess.attempts
    assert llm.offered[0] == ["write", "edit", "read", "check", "compare", "run", "template", "find_templates", "skill", "specify", "todo",
                              "remember", "add_examples", "ask", "done"]  # --decompose never: no plan, no decompose


def test_done_is_refused_until_the_node_passes(guess):
    llm = Tools([("done", {"reason": "sure"})], "I am finished.", [("write", {"program": GOOD}),
                                                                   ("done", {"reason": "now"})])
    report = Session(llm, turns=5).run(guess)
    assert llm.results[0].startswith("Not done: it has no solution") and report.ended == "done"
    assert "No tool was called" in llm.questions[1]  # an answer with no call is answered


def test_a_session_ends_when_its_turns_are_over(guess):
    llm = Tools(*[[("write", {"program": LOOSE})]] * 3)
    report = Session(llm, turns=3).run(guess)
    assert report.ended == "turns" and not llm.turns and "One turn left" in llm.questions[-1]


def test_the_draft_is_written_edited_read_and_recorded_when_it_does_better(guess):
    bench = Workbench(guess)
    bench.call("write", {"program": "```asp\n" + LOOSE + "```"})
    assert bench.call("read", {}) == "   1  { cycle(X,Y) : edge(X,Y) }."
    assert guess.solution == LOOSE  # better than nothing: recorded
    assert "is not in the draft" in bench.call("edit", {"old_text": "nope", "new_text": ""})
    said = bench.call("write", {"program": "a. a."})  # no better: not recorded
    assert "Recorded" not in said and guess.solution == LOOSE
    assert "occurs 2 times" in bench.call("edit", {"old_text": "a.", "new_text": ""})
    assert "It does not run" in bench.call("edit", {"old_text": "a. a.", "new_text": "p(X)."})
    assert bench.submit("unsafe").startswith("Not recorded: the draft does not run")  # tiger draft --submit
    assert len(attempts.all_of(guess)) == 1 and guess.solution == LOOSE
    later = Workbench(guess)  # a new session starts from the draft left
    assert later.draft.strip() == "p(X)." and later.unsubmitted
    assert "There is no tool 'submit'" not in bench.call("submit", {"reason": "r"})  # still callable by name
    assert "no tool" in bench.call("bash", {}) and "There is no template" in bench.call("template",
                                                                                       {"name": "@dumbo/nope"})


def test_a_solved_node_gets_a_note_on_untested_constraints(guess):
    bench = Workbench(guess)
    bench.write(GOOD + ":- cycle(X,X), node(X), not node(X).\n")
    text = bench.call("submit", {"reason": "r"})
    assert "<system-reminder>\nThe solution passes all the examples also without any one of these constraints" in text
    assert bench.call("done", {"reason": "it is not needed"}) == "Done."
    assert attempts.current(guess).number in state.load(guess).reviewed


def test_tool_results(guess):
    node = guess
    assert "No answer set" in run_program(node, ":- node(1).", "forced")
    assert run_program(node, "p(X).", "") == ("error:\n- line 1: p(X).\n  error: unsafe variable X: in no positive atom "
                                              "of the body (outside aggregates)")
    assert "give an example's name as input" in run_program(node, "node(1). p(X) :- node(X).", "")
    assert "There is no example 'nosuch': the examples are forced" in run_program(node, "p.", "nosuch")
    assert "does not run" in Workbench(node).write("p(X).")
    bench = Workbench(node, draft="{ cycle(X,Y) : edge(X,Y) } = 1 :- node(X).\nout(X) :- cycle(X,_).\n__in(Y) :- cycle(_,Y).\n")
    text = bench.run("forced")
    assert "cycle(" in text and "out(" in text and "__in(" not in text and "node(" in text
    text = bench.run("forced", show=["out/1", "__in"])
    assert "out(" in text and "__in(" in text and "cycle(" not in text
    assert "No answer set" in bench.run("forced", rules=":- out(1).") or "answer set" in bench.run("forced")
    assert bench.run("node(7).", rules="p(X) :- node(X).", draft=False, show="p").endswith("answer set 1: p(7).")


def test_examples_are_added_never_replaced(guess):
    new = {"name": "loop", "input": "node(1). edge(1,1).", "expect": {"contains": ["cycle(1,1)."]}}
    old = {"name": "forced", "input": "node(9).", "expect": {"sat": True}}
    text = Workbench(guess).call("add_examples", {"examples": [new, old], "reason": "a self loop"})
    assert text.startswith("1 of 2 written.")
    # which one stays, why, and the facts that stay: not the ones given
    assert "- forced: not written again (it is the human's); it stays: node(1..3)" in text
    assert 'run input "forced"' in text and "under a new name" in text
    assert "loop: not written again" not in text
    assert [e.name for e in guess.examples] == ["forced", "loop", "two_loops"]
    assert (guess.path / "examples" / "forced.in.lp").read_text().startswith("node(1..3)")


def test_a_new_example_a_solved_node_fails_is_shown_with_its_answer_sets(guess):
    guess.write_solution(GOOD)
    wrong = {"name": "wrong", "input": "node(1). edge(1,1).", "expect": {"sat": False}}
    text = Workbench(guess).add_examples([wrong], "r")
    assert "The solution, which passed all the others, fails wrong" in text and "cycle(1,1)" in text


def test_malformed_examples_are_reported():
    problems = examples.problems([
        {"name": "Bad", "input": "p(1).", "expect": {"sat": True}},
        {"name": "facts", "input": "p(1).", "expect": {"contains": ["a(."]}},
        {"name": "brave", "input": "p(1).", "expect": {"brave": "b(."}},
        {"name": "empty", "input": "p(1).", "expect": {"contains": []}},
        {"name": "malformed", "input": "p(1).", "expect": {"models": "many"}},
    ])
    assert problems[0] == "example Bad: the name must be lowercase letters, digits and _"
    assert problems[1].startswith("example facts: its expectation contains") and "not a set of facts" in problems[1]
    assert problems[2].startswith("example brave: its expectation brave is not a")
    assert problems[3:] == ["example empty: no expectations",
                            "example malformed: expect: models must be a number or {min: N, max: M}"]


# ---------------------------------------------------------------- decompose, and sessions on subproblems
SUB = {"name": "deg", "title": "Degrees", "description": "One in, one out.", "input": ["node/1", "edge/2"],
       "output": ["cycle/2"], "examples": [
           {"name": "tri", "input": "node(1..3). edge(1,2). edge(2,3). edge(3,1).",
            "expect": {"contains": ["cycle(1,2). cycle(2,3). cycle(3,1)."], "models": 1}},
           {"name": "stuck", "input": "node(1..2). edge(1,2).", "expect": {"sat": False}},
           {"name": "pair", "input": "node(1..2). edge(1,2). edge(2,1).", "expect": {"models": 1}}]}
APPLY_DEG = '__apply_template__("@tiger/deg").\n:- cycle(X,X).\n'  # a node's program adds to its parts


def root_with_examples(tmp_path) -> Node:
    root = init(tmp_path / "r", "R", ["node/1", "edge/2"], ["cycle/2"])
    (root.path / "examples" / "tri.in.lp").write_text("node(1..3). edge(1,2). edge(2,3). edge(3,1).\n")
    (root.path / "examples" / "tri.expect.yaml").write_text("models: 1\n")
    return root


def test_decompose_writes_subproblems_and_solves_each_in_a_session_of_its_own(tmp_path):
    root = root_with_examples(tmp_path)
    root.place("_tiger/spec.md").write_text("# Specification\n\n## Vocabulary\n")  # specified already: no requirements
    bad = dict(SUB, name="Deg")
    llm = Tools([("decompose", {"subproblems": [bad], "code": APPLY_DEG, "reason": "r"})],
                [("decompose", {"subproblems": [SUB], "code": APPLY_DEG, "reason": "degrees are general"})],
                # the session on sub/deg: a subproblem, written as one program (not planned)
                [("write", {"program": GOOD})],
                [("done", {"reason": "passes"})],
                # back on the root, which passes now
                [("done", {"reason": "it applies deg"})])
    report = Session(llm, turns=5, decompose="auto").run(root)
    assert llm.results[0].startswith("Nothing written") and "lowercase" in llm.results[0]
    assert llm.results[1].startswith("The draft has 2 lines.") and "plan" not in llm.offered[2]
    assert "@tiger/deg: written, with 3 examples" in llm.results[3]
    assert "@tiger/deg: solved, after 2 turns (done): passes" in llm.results[3]
    assert "This node's program now passes 1 of 1 examples" in llm.results[3]
    assert report.ended == "done" and [c.node.template_name for c in report.children] == ["@tiger/deg"]
    assert "subproblem" in llm.offered[-1] and "subproblem" not in llm.offered[0]
    deg = Node(root.path / "sub" / "deg")
    assert (deg.path / "examples" / "stuck.expect.yaml").read_text() == "sat: false\n"
    assert "## Decomposition into deg" in root.attempts and root.solution == APPLY_DEG
    assert (deg.path / "_tiger/.trace/conversations" / "001-session.yaml").exists()


def test_a_subproblem_proposed_with_its_code_starts_with_it_as_an_attempt(tmp_path):
    root = root_with_examples(tmp_path)
    text = Workbench(root).decompose([dict(SUB, code=GOOD)], APPLY_DEG, "r")
    assert "@tiger/deg: written, with 3 examples; its code passes 3 of 3 of them" in text
    assert "now passes 1 of 1" in text and Node(root.path / "sub" / "deg").solution == GOOD
    assert "no program to split" in Workbench(root_with_examples(tmp_path / "x")).decompose([SUB], APPLY_DEG, "r",
                                                                                          split_program=True)


def test_without_a_session_for_them_subproblems_wait(tmp_path):
    root = root_with_examples(tmp_path)
    text = Workbench(root).decompose([SUB], APPLY_DEG, "r")
    assert "@tiger/deg: to be solved in a session of its own." in text
    assert "waits for subproblems that are not solved" in text
    assert context.status_line(root).startswith(
        "the solution (attempt 1) applies subproblems not solved yet (@tiger/deg): it cannot run until they are")


def test_a_session_solves_the_subproblems_not_solved_first(tmp_path):
    root = root_with_examples(tmp_path)
    Workbench(root).decompose([SUB], APPLY_DEG, "r")
    llm = Tools([("write", {"program": GOOD}), ("done", {"reason": "r"})])
    report = Session(llm, turns=3).run(root)
    assert [c.node.path.name for c in report.children] == ["deg"] and report.reason == "already solved"


def test_decompose_keeps_existing_subproblems(tmp_path):
    root = root_with_examples(tmp_path)
    init(root.path / "sub" / "deg", "Mine", ["node/1", "edge/2"], ["cycle/2"])
    text = Workbench(root).decompose([SUB], APPLY_DEG, "r")
    assert "exists already" in text and Node(root.path / "sub" / "deg").title == "Mine"


def test_a_wrong_example_of_a_subproblem_is_left_out(tmp_path):
    root = root_with_examples(tmp_path)
    sub = dict(SUB, examples=SUB["examples"] + [{"name": "empty", "input": "node(1).", "expect": {}}])
    text = Workbench(root).decompose([sub], APPLY_DEG, "r")
    assert "Left out: deg: example empty: no expectations" in text
    assert not (root.path / "sub" / "deg" / "examples" / "empty.in.lp").exists()


def test_malformed_decompositions_are_reported():
    subs = [dict(SUB, name="x", input=["bad"]), dict(SUB, name="x", output=["Q/1"])]
    assert splits.problems(None, {"subproblems": subs, "code": '__apply_template__("@tiger/x").'}) == [
        "x: input: not a predicate signature (name/arity): 'bad'", "x: two subproblems with this name",
        "x: output: not a predicate signature (name/arity): 'Q/1'"]


def test_the_code_of_a_decomposition_is_checked(tmp_path):
    root = init(tmp_path / "r", "R", ["size/1", "clue/4"], ["cell/4"])
    latin = dict(SUB, name="latin", input=["size/1", "given/3"], output=["value/3"])

    def problems(code):
        return splits.code_problems(root, {"subproblems": [latin], "code": code})
    good = ('__apply_template__("@tiger/latin", (given, first_clue), (value, first)).\n'
            '__apply_template__("@tiger/latin", (given, second_clue), (value, second)).\n'
            'first_clue(R,C,A) :- clue(R,C,A,_).\nsecond_clue(R,C,B) :- clue(R,C,_,B).\n'
            'cell(R,C,A,B) :- first(R,C,A), second(R,C,B).\n')
    assert problems(good) == []
    assert problems("") == ["code: missing: the program of this node, applying the templates of the subproblems"]
    assert problems('__apply_template__("@tiger/latin", (cell, first)).') == [
        'code: in "@tiger/latin", (cell, first): cell is not an input or output of latin (given, size, value)']
    assert problems('__apply_template__("@tiger/square").') == [
        'code: "@tiger/square" is not a subproblem of this node (they are: "@tiger/latin")',
        'code: the subproblem latin is never applied (__apply_template__("@tiger/latin", ...))']


def test_a_decomposition_may_not_apply_a_hidden_template(tmp_path):
    root = init(tmp_path / "r", "R", ["node/1", "edge/2"], ["cycle/2"])
    text = (root.path / "problem.md").read_text()
    (root.path / "problem.md").write_text(text.replace("---\n", "---\nhide_templates: ['@dumbo/*']\n", 1))
    code = APPLY_DEG + '__apply_template__("@dumbo/reachable nodes", (start, s), (link, cycle), (reach, r)).\n'
    [problem] = splits.code_problems(root, {"subproblems": [SUB], "code": code})
    assert problem.startswith('code: the template "@dumbo/reachable nodes", which is hidden in this tree')


def test_a_subproblem_reads_the_parents_predicates_in_the_parents_format(tmp_path):
    root = init(tmp_path / "r", "R", ["size/1", "edge/2"], ["far/1"],
                "- `size(N)`: the nodes are `1..N`.\n- `edge(A,B)`: an edge.\n")
    for name, facts in (("a", "size(3). edge(1,2). edge(2,3)."), ("b", "size(3). edge(1,2). edge(1,3).")):
        (root.path / "examples" / f"{name}.in.lp").write_text(facts + "\n")
        (root.path / "examples" / f"{name}.expect.yaml").write_text("all: ['far(3).']\n")
    sub = {"name": "ecc", "title": "Eccentricity", "description": "The farthest node.", "input": ["size/1", "edge/2"],
           "output": ["far/1"], "examples": [
               {"name": "list", "input": "size(1). size(2). edge(1,2).", "expect": {"all": ["far(2)."]}},
               {"name": "count", "input": "size(3). edge(1,2). edge(2,3).", "expect": {"all": ["far(3)."]}}]}
    Workbench(root).decompose([sub], '__apply_template__("@tiger/ecc").\n', "r")
    child = Node(root.path / "sub" / "ecc")
    assert "- `size(N)`: the nodes are `1..N`." in child.description and "- `edge(A,B)`: an edge." in child.description


def test_a_renamed_predicate_is_said_so_in_the_subproblems_text(tmp_path):
    root = init(tmp_path / "r", "R", ["link/2"], ["far/1"], "- `link(A,B)`: a link.\n")
    sub = {"name": "ecc", "title": "E", "description": "Farthest.", "input": ["edge/2"], "output": ["far/1"],
           "examples": [{"name": "one", "input": "edge(1,2).", "expect": {"all": ["far(2)."]}}]}
    Workbench(root).decompose([sub], '__apply_template__("@tiger/ecc", (edge, link)).\n', "r")
    assert "- `link(A,B)`: a link. (here `edge`, the parent's `link`)" in Node(root.path / "sub" / "ecc").description


def test_a_subproblem_may_take_another_shape_through_a_derived_predicate_and_a_rename(tmp_path):
    root = init(tmp_path / "r", "R", ["size/1"], ["far/1"], "- `size(N)`: the nodes are `0..N-1`.\n")
    for name, facts in (("a", "size(2)."), ("b", "size(3).")):
        (root.path / "examples" / f"{name}.in.lp").write_text(facts + "\n")
    sub = {"name": "last", "title": "L", "description": "The largest node.", "input": ["node/1"], "output": ["far/1"],
           "examples": [{"name": "two", "input": "node(0). node(1).", "expect": {"all": ["far(1)."]}}]}
    code = 'item(I) :- size(N), I = 0..N-1.\n__apply_template__("@tiger/last", (node, item)).\n'
    assert splits.problems(root, {"subproblems": [sub], "code": code}) == []
    Workbench(root).decompose([sub], code, "r")
    child = Node(root.path / "sub" / "last")
    assert [e.name for e in child.examples] == ["two"] and "size(N)" not in child.description


def test_a_subproblem_may_come_with_a_few_examples_by_schema(guess):
    [tool] = [t for t in definitions(guess) if t["function"]["name"] == "decompose"]
    item = tool["function"]["parameters"]["properties"]["subproblems"]["items"]
    assert item["properties"]["examples"]["maxItems"] == 6 and "examples" not in item["required"]
    assert item["required"] == ["name", "description"] and "title" in item["properties"]
    assert tool["function"]["parameters"]["required"] == ["subproblems", "reason"]  # code: optional
    assert item["properties"]["examples"]["items"]["properties"]["expect"]["properties"]["sat"] == {
        "description": "false: no answer set", "type": "boolean"}  # no anyOf with null, no $ref


# extract: the Hamiltonian cycle written directly, with a connectivity check that looks only two steps ahead
REACH = ("first(X) :- X = #min { Y : node(Y) }.\nreached(X) :- first(X).\nreached(Y) :- first(X), cycle(X,Y).\n"
         "reached(Z) :- first(X), cycle(X,Y), cycle(Y,Z).\n:- node(X), not reached(X).\n")
SPLIT_CODE = '__apply_template__("@tiger/degree").\n__apply_template__("@tiger/reach").\n'


def part(name, inputs, outputs, code, examples):
    return {"name": name, "title": name, "description": name, "input": inputs, "output": outputs, "code": code,
            "examples": examples}


DEGREE_PART = part("degree", ["node/1", "edge/2"], ["cycle/2"], GOOD, SUB["examples"])
REACH_PART = part("reach", ["node/1", "cycle/2"], [], REACH, [
    {"name": "square", "input": "node(1..4). cycle(1,2). cycle(2,3). cycle(3,4). cycle(4,1).", "expect": {"sat": True}},
    {"name": "two", "input": "node(1..4). cycle(1,2). cycle(2,1). cycle(3,4). cycle(4,3).", "expect": {"sat": False}}])


@pytest.fixture
def stuck_root(tmp_path) -> Node:
    shutil.copytree(DEMO, tmp_path / "h", ignore=shutil.ignore_patterns("attempts*", "sub", "solution.lp"))
    root = Node(tmp_path / "h")
    for i in range(3):
        attempts.record(root, GOOD + REACH + f"% try {i}\n", "submit")
    return root


def test_a_stuck_node_gets_a_note_and_its_program_is_split_into_its_parts(stuck_root):
    bench = Workbench(stuck_root)
    bench.write(GOOD + REACH + "% again\n")
    assert "<system-reminder>\nThe last" in bench.submit("again")
    text = bench.decompose([DEGREE_PART, REACH_PART], SPLIT_CODE, "guess and check", split_program=True)
    assert "@tiger/reach: written, with 2 examples; its code passes 1 of 2 of them" in text and "wrong" in text
    degree, reach = (Node(stuck_root.path / "sub" / n) for n in ("degree", "reach"))
    assert degree.solution == GOOD and attempts.current(degree).info["action"] == "extract"
    assert checks.status(degree) == "solved" and checks.status(reach) == "failing"  # the wrong part shows
    assert stuck_root.solution == SPLIT_CODE and bench.tried[-1].info["action"] == "extract"


def test_a_split_that_changes_the_program_is_not_written(stuck_root):
    loose = dict(REACH_PART, code=REACH.replace(":- node(X), not reached(X).\n", ""))  # the check is lost
    text = Workbench(stuck_root).decompose([DEGREE_PART, loose], SPLIT_CODE, "r", split_program=True)
    assert text.startswith("Nothing written") and "does not behave as the current program" in text
    assert not stuck_root.children


# ---------------------------------------------------------------- the human's examples, disputes, questions
WRONG_BY_MODEL = {"name": "unique", "input": "node(1..2). edge(1,2). edge(2,1). edge(1,1). edge(2,2).",
                  "expect": {"models": 1}}  # wrong: the two loops and the two self loops are both answers


@pytest.fixture
def disputed_root(tmp_path) -> Node:
    """The guess node as a root (its examples are the human's), solved, with a wrong example of the model kept
    against the solution."""
    shutil.copytree(DEMO / "sub" / "guess", tmp_path / "g", ignore=shutil.ignore_patterns("attempts*"))
    root = Node(tmp_path / "g")
    attempts.sync(root)
    assert examples.write(root, [WRONG_BY_MODEL]) == 1
    state.update(root, lambda s: setattr(s, "disputed", ["unique"]))
    return root


def test_the_model_may_correct_its_own_examples_but_never_the_humans(tmp_path):
    shutil.copytree(DEMO, tmp_path / "demo", ignore=shutil.ignore_patterns("attempts*", "conversations"))
    root = Node(tmp_path / "demo")
    sub = Node(root.path / "sub" / "guess")
    sub.write_solution(GOOD)
    names = {e.name for e in sub.examples}
    assert state.model_written(sub) == names  # a subproblem's examples are the model's (its decomposition)
    other = {"name": next(iter(names)), "input": "node(1). edge(1,1).", "expect": {"sat": False}}
    assert examples.write(sub, [other]) == 0  # one the solution passes stays
    wrong = {"name": "wrong", "input": "node(1). edge(1,1).", "expect": {"sat": False}}
    assert examples.write(sub, [wrong]) == 1
    sub.write_solution(LOOSE)  # now it fails "wrong": the model may correct it
    assert examples.write(sub, [dict(wrong, expect={"sat": True})]) == 1
    assert "may be wrong" in context.describe(sub) and "add_examples" in context.describe(sub)
    human = next(e.name for e in root.examples)
    root.write_solution("#show cycle/2.\n")  # fails the human's examples: they are never replaced
    assert examples.write(root, [dict(wrong, name=human)]) == 0
    assert examples.write(root, [wrong]) == 1 and state.model_written(root) == {"wrong"}


def test_the_humans_examples_count_first_for_the_best_attempt(disputed_root):
    right = disputed_root.solution
    a = attempts.record(disputed_root, "cycle(X,Y) :- edge(X,Y), X != Y.\n", "submit")
    assert attempts.score(disputed_root, a) == (1, 2)
    assert attempts.score_of(disputed_root, checks.check_all(disputed_root, code=right)) == (2, 2)  # as many...
    assert disputed_root.solution == right  # ...but the human's come first


def test_failing_only_disputed_examples_is_not_stuck_and_done_accepts_it(disputed_root):
    for i in range(3):  # attempts that do not improve
        attempts.record(disputed_root, disputed_root.solution + f"% {i}\n", "submit")
    assert context.only_disputed_fail(disputed_root) and context.stuck(disputed_root) == (0, [])
    bench = Workbench(disputed_root)
    assert "It fails only examples you wrote" in "\n".join(bench.notes())
    assert bench.done("the example is wrong: two answers exist").startswith("Done: attempt")
    assert tree.accepted(disputed_root) and "## Accepted attempt" in disputed_root.attempts


def test_a_split_does_not_replace_a_solution_right_on_the_humans_examples(disputed_root):
    right = disputed_root.solution
    bench = Workbench(disputed_root)
    text = bench.decompose([SUB], APPLY_DEG, "degrees")
    assert disputed_root.solution == right and "it stays until the split" in text
    deg = Node(disputed_root.path / "sub" / "deg")
    deg.write_solution(GOOD)  # the subproblem is solved: the split is compared again, once
    lines = tree.reconsider(disputed_root)
    assert lines == [f"the split (attempt {bench.tried[0].number}) does as well as the solution now: it is the "
                     f"solution"]
    assert disputed_root.solution == APPLY_DEG and tree.reconsider(disputed_root) == []


def test_ask_ends_the_session_and_the_node_waits_until_its_text_or_examples_change(guess):
    llm = Tools([("ask", {"blocker": "example", "question": "Is forced right?", "evidence": "two answers"})])
    report = Session(llm, turns=5).run(guess)
    assert report.ended == "ask" and tree.waiting(guess) and "Is forced right?" in report.outcome()
    assert Session(Tools(), turns=5).run(guess).ended == "waiting"  # no LLM call while it waits
    (guess.path / "problem.md").write_text((guess.path / "problem.md").read_text() + "\nClarified.\n")
    import os
    os.utime(guess.path / "problem.md", (2e9, 2e9))
    assert not tree.waiting(guess) and "## Question answered" in guess.attempts


def test_a_blamed_subproblem_gets_its_counterexample_through_the_subproblem_tool(tmp_path, monkeypatch):
    root = root_with_examples(tmp_path)
    Workbench(root).decompose([SUB], APPLY_DEG, "r")
    seen = []
    bench = Workbench(root, run_child=lambda child, note: seen.append((child.path.name, note)) or "solved")
    monkeypatch.setattr(examples, "write_counterexamples", lambda node: ["@tiger/deg: example ce (tri of this node)"])
    text = bench.call("subproblem", {"name": "deg", "note": "look at ce"})
    assert text.startswith("Written into it: @tiger/deg: example ce") and seen == [("deg", "look at ce")]
    assert "There is no subproblem 'x'" in bench.call("subproblem", {"name": "x"})


def test_a_subproblem_example_name_is_made_valid(tmp_path):
    root = root_with_examples(tmp_path)
    renamed = dict(SUB, examples=[dict(e, name=e["name"].replace("_", "-").title()) for e in SUB["examples"]])
    text = Workbench(root).decompose([renamed], APPLY_DEG, "r")
    assert "Left out" not in text and "written, with 3 examples" in text
    assert {e.name for e in Node(root.path / "sub" / "deg").examples} == {e["name"] for e in SUB["examples"]}



def test_done_accepts_a_solution_failing_only_examples_the_model_wrote_with_none_disputed_before(disputed_root):
    # in graeco_latin, done was refused 16 times: a node was accepted only with its examples disputed already, and
    # only done disputes them
    state.update(disputed_root, lambda s: setattr(s, "disputed", []))
    assert not context.only_disputed_fail(disputed_root) and context.failing_only_own(disputed_root) == {"unique"}
    bench = Workbench(disputed_root)
    assert "It fails only examples you wrote" in "\n".join(bench.notes())
    assert bench.done("unique is wrong by the text").startswith("Done: attempt")
    assert state.load(disputed_root).disputed == ["unique"] and tree.accepted(disputed_root)


def test_a_session_that_loops_on_one_call_ends_and_a_new_round_starts(guess, monkeypatch):
    monkeypatch.setenv("TIGER_ROUNDS", "2")
    llm = Tools(*[[("read", {})]] * 8)
    report = Session(llm, turns=8).run(guess)
    assert report.ended == "loop" and "The session ends" in llm.results[3] and len(llm.results) == 8
    assert "The last round ended: the same read call 4 times in a row." in llm.questions[-1]  # a fresh context


def test_an_error_in_the_facts_given_to_run_quotes_the_fact(tmp_path):
    # in ball_sort, "line 30" with nothing after it: the line was one of the facts given, after the program
    node = init(tmp_path / "guess", "Guess", ["p/1"], ["a/1"])
    said = run_program(node, "a(X) :- p(X).", "p(1).\np([2]).")
    assert "line 3: p([2])." in said or "line 4: p([2])." in said, said
