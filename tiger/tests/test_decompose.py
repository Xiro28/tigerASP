"""Decomposition: the model may split a node into subproblems given by name, text and interface only (--decompose
auto), the root is split first with --decompose always, and the node then composes them."""

import pytest

from tiger import arguments, checks, tree
from tiger.session import Session, decompose_mode
from tiger.tests.test_session import APPLY_DEG, GOOD, SUB, Tools, guess, root_with_examples  # noqa: F401 (fixture)
from tiger.tools import FLAT, Workbench

TWO_PARTS = [{"name": "choose", "description": "Some edges, as cycle.", "input": ["node/1", "edge/2"],
              "output": ["cycle/2"]},
             {"name": "degree", "description": "Every node has one cycle edge in and one out.",
              "input": ["node/1", "cycle/2"], "output": []}]
TRI = "node(1..3). edge(1,2). edge(2,3). edge(3,1)."
GUESS_SPEC = {"vocabulary": [{"predicate": "node/1", "role": "input", "meaning": "node(N): N is a node"},
                             {"predicate": "edge/2", "role": "input", "meaning": "edge(X,Y): an edge from X to Y"},
                             {"predicate": "cycle/2", "role": "output", "meaning": "cycle(X,Y): edge X->Y is chosen"}],
              "requirements": [{"text": "Every node has one chosen edge out.",
                                "quote": "every node has exactly one chosen edge leaving it"},
                               {"text": "Every node has one chosen edge in.",
                                "quote": "exactly one chosen edge entering it"}]}


def test_a_fresh_node_is_written_at_once_and_may_be_split(guess):
    llm = Tools([("write", {"program": GOOD})], [("done", {"reason": "it passes"})])
    report = Session(llm, turns=3, decompose="auto").run(guess)
    assert report.ended == "done" and llm.results[0].startswith("The draft has")
    assert "plan" not in llm.offered[0] and "decompose" in llm.offered[0]


def test_a_split_writes_the_subproblems_and_the_node_composes_them(tmp_path):
    root = root_with_examples(tmp_path)
    composed = '__apply_template__("@tiger/choose").\n__apply_template__("@tiger/degree").\n'
    (root.path / "problem.md").write_text("---\ninput: [node/1, edge/2]\noutput: [cycle/2]\n---\n# R\n\nChoose "
                                          "edges as a cycle. Each node has one in and one out.\n")
    vocabulary = [dict(v) for v in GUESS_SPEC["vocabulary"]]
    llm = Tools([("specify", {"vocabulary": vocabulary, "requirements": [
                    {"text": "Some edges are chosen.", "quote": "choose edges"},
                    {"text": "One in, one out.", "quote": "each node has one in and one out"}]})],
                [("decompose", {"subproblems": [dict(TWO_PARTS[0], covers=["R1"]), dict(TWO_PARTS[1], covers=["R2"])],
                                "reason": "a guess and a check"})],
                # sub/choose (one level down: too deep to split again): its examples first
                [("add_examples", {"examples": [{"name": "tri", "input": TRI, "expect": {
                    "contains": ["cycle(1,2). cycle(2,3). cycle(3,1)."], "never": "cycle(1,3)."}}],
                    "reason": "a triangle"}),
                 ("write", {"program": "% R1\n{ cycle(X,Y) : edge(X,Y) }.\n"})], [("done", {"reason": "any edges"})],
                # sub/degree
                [("add_examples", {"examples": [
                    {"name": "ok", "input": "node(1..2). cycle(1,2). cycle(2,1).", "expect": {"sat": True}},
                    {"name": "bad", "input": "node(1..2). cycle(1,2).", "expect": {"sat": False}}],
                    "reason": "one in, one out"}),
                 ("write", {"program": "% R2\n:- node(Y), #count { X : cycle(X,Y) } != 1.\n"
                                       ":- node(X), #count { Y : cycle(X,Y) } != 1.\n"})],
                [("done", {"reason": "the counts"})],
                # back on the root: its program applies them
                [("write", {"program": composed})], [("done", {"reason": "it applies both"})])
    report = Session(llm, turns=6, depth=1, decompose="auto").run(root)
    assert "R2. One in, one out." in (root.path / "sub" / "degree" / "problem.md").read_text()
    split = next(r for r in llm.results if "written, with" in r)  # decompose's, after the sessions on the parts
    assert "@tiger/choose: written, with 0 examples (its session writes them first)" in split
    assert "@tiger/degree: solved" in split and 'write it (write), applying its subproblems' in split
    assert report.ended == "done" and root.solution == composed and checks.status(root) == "solved"
    assert [c.path.name for c in root.children] == ["choose", "degree"]
    assert all(tree.solved(c) for c in root.children) and "## Decomposition into choose, degree" in root.attempts


def test_always_splits_the_root_and_never_splits_nothing(guess):
    always = Session(None, decompose="always").workbench(guess, 0, "solve", "c.yaml", False)
    assert always.task == "decompose" and always.write(GOOD).startswith("Not written: this session decomposes")
    never = Workbench(guess, can_split=False)
    assert never.decompose([SUB], APPLY_DEG, "r").startswith("This node cannot be split")
    assert [t["function"]["name"] for t in never.offered()].count("decompose") == 0
    llm = Tools([("write", {"program": GOOD})], [("done", {"reason": "r"})])
    Session(llm, turns=3, decompose="never").run(guess)
    assert "decompose" not in llm.offered[0] and llm.results[0].startswith("The draft")
    assert decompose_mode("ALWAYS") == "always"
    with pytest.raises(ValueError):
        decompose_mode("sometimes")


def test_decompose_writes_the_good_subproblems_and_reports_the_others(tmp_path):
    root = root_with_examples(tmp_path)
    bare = {k: v for k, v in SUB.items() if k != "examples"}
    text = Workbench(root).decompose([bare, dict(bare, name="Bad"), {"name": "nodesc"}, "junk"], APPLY_DEG, "r")
    assert "Not written: Bad: the name must be lowercase" in text
    assert "Not written: nodesc: description: Field required" in text and "Not written: subproblem 4: an object" in text
    assert "@tiger/deg: written, with 0 examples" in text and "This node's code was not recorded" in text
    assert [c.path.name for c in root.children] == ["deg"] and root.solution is None
    again = Workbench(root).decompose([dict(SUB, name="Bad")], "", "r")
    assert again.startswith("Nothing written") and "lowercase" in again


def test_a_decomposition_without_code_leaves_the_program_to_write(tmp_path):
    root = root_with_examples(tmp_path)
    text = Workbench(root).decompose([SUB], "", "degrees")
    assert "@tiger/deg: written, with 3 examples" in text and root.solution is None
    assert 'write it (write), applying its subproblems (__apply_template__("@tiger/deg", ...)' in text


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
    assert llm.results[0].startswith("Not written: this session decomposes the node")
    assert "This session decomposes the node: call decompose" in llm.questions[0]


def test_arguments_are_validated_item_by_item():
    good, wrong = arguments.validate(arguments.Part, [{"name": "a", "description": "x", "input": "p/1"},
                                                      {"name": "b", "description": "y", "extra": 1}], "part")
    assert [g["name"] for g in good] == ["b"] and wrong == ["a: input: Input should be a valid list"]
    assert good[0]["title"] == "" and good[0]["input"] == []
    schema = arguments.schema(arguments.Part)
    assert schema["required"] == ["name", "description"] and "$defs" not in schema and "title" in schema["properties"]


def test_a_split_saying_the_same_thing_twice_is_refused(tmp_path):
    node = root_with_examples(tmp_path)
    bench = Workbench(node)
    twice = [{"name": "rows", "description": "A Latin square.", "input": ["size/1"], "output": ["assign/3"]},
             {"name": "cols", "description": "Another Latin square.", "input": ["size/1"], "output": ["assign/3"]}]
    said = bench.decompose(twice, reason="r")
    assert "Not written: cols: it says what rows says, on the same interface" in said and "apply it twice" in said
    assert [c.path.name for c in node.children] == ["rows"]
    said = bench.decompose([dict(twice[1], name="again")], reason="r")
    assert "again: it has the interface of @tiger/rows, a subproblem already: if it says the same thing, apply" in said


def test_two_checks_on_the_same_input_are_one_only_when_they_say_the_same(tmp_path):
    node = root_with_examples(tmp_path)
    check = {"input": ["node/1", "cycle/2"], "output": []}
    said = Workbench(node).decompose([
        dict(check, name="first", description="The first components form a Latin square: once per row and column."),
        dict(check, name="second", description="The second components form a Latin square, once per row and column."),
        dict(check, name="reach", description="Every node is reachable from the start along the chosen edges.")],
        reason="r")
    assert "Not written: second: it says what first says" in said and "colour(X,C)" in said
    assert sorted(c.path.name for c in node.children) == ["first", "reach"]


def test_a_split_leaves_to_this_node_what_no_subproblem_covers(guess):
    from tiger import spec
    root = guess
    assert Workbench(root).specify(**GUESS_SPEC).startswith("Written to spec.md")
    parts = [dict(TWO_PARTS[0], covers=["R1"]), dict(TWO_PARTS[1], covers=["R1"])]
    said = Workbench(root).decompose(parts, reason="r")  # R2 in no part: the node's own program says it
    assert [c.path.name for c in root.children] == ["choose", "degree"]
    assert "This node's own program says what no subproblem covers: R2" in said
    assert "in no part: R2" in Workbench(root)._coverage([dict(TWO_PARTS[0], covers=["R1"])], complete=True)[0]
    assert spec.untagged(root, "% R1\na.") == ["R2"]  # and done still wants a rule that says it


def test_what_every_program_does_and_the_output_format_are_no_requirements(guess):
    from tiger import spec
    root = guess
    (root.path / "problem.md").write_text(root.path.joinpath("problem.md").read_text()
                                          + "\nIf no cycle fits, there is no answer. The answer is cycle(X,Y).\n")
    bad = dict(GUESS_SPEC, requirements=GUESS_SPEC["requirements"] + [
        {"text": "If no cycle fits, there is no answer set.", "quote": "If no cycle fits, there is no answer"},
        {"text": "The output is cycle(X,Y) for the chosen edges.", "quote": "The answer is cycle(X,Y)"}])
    said = Workbench(root).specify(**bad)
    assert said.startswith("Not written") and "R3: not a requirement: that there is no answer" in said
    assert "R4: not a requirement: the output's format is the vocabulary's" in said and not spec.exists(root)


LINE_STEPS = ["the start of each run of filled cells", "the index of each run, counted from the start",
              "the length of each run", "no run whose length is not its clue's"]


def nono(tmp_path):
    from tiger.node import init
    node = init(tmp_path / "nono", "Nonogram", ["height/1", "width/1", "row_clue/3", "col_clue/3"], ["filled/2"],
                "Fill cells so that every row and column reads as its clue.")
    (node.path / "examples" / "one.in.lp").write_text("height(1). width(2). row_clue(1,1,1). col_clue(1,1,1).\n")
    (node.path / "examples" / "one.expect.yaml").write_text("all:\n- filled(1,1).\n")
    return node


ROW_STEPS = ["guess the filled cells of each row", "the runs of filled cells of each row",
             "each run of a row matches the clue's length in order", "a row with no clue has no filled cell"]


def test_an_output_sentence_is_no_requirement():
    from tiger.spec import not_a_requirement
    assert not_a_requirement("Output all filled cells as filled(R,C) facts.")
    assert not not_a_requirement("Every row reads as its clue.")


# the plans of a nono session (results/tiger-bench/nono, 2026-12-18), the twin parts aside: the part that puts the
# node together was refused as composite again and again, until the model merged the steps of every part, and a
# subproblem it had given an interface became rules of the node, with 3 steps
SETUP = {"name": "main", "description": "Set up the grid and guess filled cells.",
         "steps": ["Define row(R) and col(C) from height/width", "Guess filled(R,C) for each cell",
                   "Add constraints for empty rows/cols without clues",
                   "Call verify_runs to verify row and column runs"]}
VERIFY = {"name": "verify_runs", "description": "Given a line with filled cells, verify that run lengths match the clues",
          "input": ["line_filled/2", "line_clue/3", "pos/1", "size/1"], "output": [],
          "steps": ["Identify run starts", "Identify run ends", "Number runs by counting starts",
                    "Compute run lengths and match against clues", "Ensure clue count matches run count"]}


def test_a_subproblem_adds_an_input_it_needs_and_does_not_ask_about_it(tmp_path):
    from tiger import lint
    from tiger.node import Node
    node = nono(tmp_path)
    ok = {"name": "domains", "description": "The number of clues of each row.", "input": ["height/1"],
          "output": ["max_run_row/2"], "steps": ["count the clues of each row"]}
    Workbench(node).decompose([ok], reason="r")
    sub = node.children[0]
    sub.write_solution("row_clue(R,I,K) :- height(R), I = 1..0, K = 1..0.\n"
                       "max_run_row(R,M) :- height(R), M = #max { I : row_clue(R,I,_) }.\n")
    assert any("defines row_clue/3, an input of the problem this node is part of" in i.text for i in lint.lint(sub))
    bench = Workbench(sub)
    assert bench.ask("interface", "May row_clue/3 be an input?").startswith("Not asked: this node's input may be")
    (sub.path / "examples" / "mine.in.lp").write_text("height(2).\n")  # the session's own, kept
    (sub.path / "examples" / "mine.expect.yaml").write_text("sat: true\n")
    (sub.path / "examples" / "from_parent_one.in.lp").write_text("height(1).\n")  # made on the old interface
    (sub.path / "examples" / "from_parent_one.expect.yaml").write_text("all:\n- max_run_row(1,0).\n")
    from tiger import state
    state.update(node, lambda s: s.counterexamples.__setitem__("domains", ["from_parent_one"]))
    said = bench.interface(["row_clue/3"], reason="to count the clues of each row")
    assert said.startswith("The input is now height/1, row_clue/3. Add examples that give facts of row_clue/3")
    assert "removed (from_parent_one)" in said and not (sub.path / "examples" / "from_parent_one.in.lp").exists()
    assert "domains" not in state.load(node).counterexamples
    assert any("no example gives facts of row_clue/3" in i.text and i.level == lint.ERROR
               for i in lint.lint(Node(sub.path)))  # no example tests the new input: not solved
    again = Node(sub.path)
    assert again.inputs == ["height/1", "row_clue/3"] and again.description == sub.description
    assert "## Interface of @tiger/domains: input + row_clue/3" in node.attempts
    assert bench.interface(["max_run_row/2"]).startswith("Not changed: max_run_row/2 is an output")
    assert Workbench(node).interface(["x/1"]).startswith("Not changed: the root's interface")


def test_a_subproblem_does_not_add_a_predicate_of_a_node_above_its_parent(tmp_path):
    # in nono, verify_runs/compute_runs added the root's row_clue/3 and col_clue/3
    from tiger.node import Node, init
    root = init(tmp_path / "p", "p", ["row_clue/3", "height/1"], ["filled/2"], "Fill.")
    line = init(root.path / "sub" / "verify_runs", "verify_runs", ["clue/3", "cell/2"], [], "A line reads as its clue.")
    runs = init(line.path / "sub" / "compute_runs", "compute_runs", ["cell/2"], ["run/3"], "The runs of a line.")
    said = Workbench(Node(runs.path)).interface(["row_clue/3"], reason="R1 says row_clue")
    assert said.startswith("Not changed: row_clue/3 is a predicate of @tiger, above the node that applies this one "
                           "(@tiger/verify_runs: input clue/3, cell/2; output -)")
    assert Workbench(Node(runs.path)).interface(["clue/3"], reason="the lengths").startswith("The input is now")


def test_decompose_redefines_a_subproblem_no_program_applies(tmp_path):
    # in nono, compute_runs had a wrong interface and its parent could not change it
    from tiger.node import Node
    node = nono(tmp_path)
    runs = {"name": "runs", "description": "The runs of each line, and whether they read as its clue.",
            "input": ["cell/2", "clue/3"], "output": ["run/3"], "steps": ["s"]}
    Workbench(node).decompose([runs], reason="r")
    (node.path / "sub" / "runs" / "examples").mkdir(exist_ok=True)
    (node.path / "sub" / "runs" / "examples" / "old.in.lp").write_text("cell(1,1).\n")
    same = Workbench(node).decompose([runs], reason="r")
    assert "runs: exists already, kept as it is" in same
    new = dict(runs, description="The runs of each line.", input=["cell/2"])
    said = Workbench(node).decompose([new], reason="r")
    assert "runs: redefined" in said and Node(node.path / "sub" / "runs").inputs == ["cell/2"]
    assert not (node.path / "sub" / "runs" / "examples" / "old.in.lp").exists()
    assert "## Redefined @tiger/runs" in node.attempts
    node.write_solution('__apply_template__("@tiger/runs", (cell, cell), (run, run)).\n')
    said = Workbench(Node(node.path)).decompose([dict(new, output=["span/3"])], reason="r")
    assert "runs: it exists, with another interface, and this node's program" in said


def test_a_subproblem_of_a_subproblem_is_never_split_and_a_long_subproblem_is_not_refused(tmp_path):
    # in nono, a check of one line written in 23 rules was refused as too long, split in three, one of them again
    from tiger.node import Node, init
    from tiger.session import Session
    root = init(tmp_path / "p", "p", ["a/1"], ["b/1"], "P.")
    one = init(root.path / "sub" / "one", "one", ["a/1"], ["b/1"], "One.")
    two = init(one.path / "sub" / "two", "two", ["a/1"], ["b/1"], "Two.")
    session = Session(None, decompose="auto")
    assert session.workbench(Node(one.path), 1, "solve", "c.yaml", False).can_split
    assert not session.workbench(Node(two.path), 2, "solve", "c.yaml", False).can_split
    bench = session.workbench(Node(one.path), 1, "solve", "c.yaml", False)
    long = "\n".join(f"b(X) :- a(X), X > {i}." for i in range(30)) + "\n"
    assert not bench.write(long).startswith("Not written")


def test_an_interface_written_as_an_atom_with_its_meaning_is_read_as_a_signature(tmp_path):
    # in nono, two plans were refused for `line_filled(L,P): cell at position P of line L is filled`
    from tiger import arguments
    given, wrong = arguments.validate(arguments.Subproblem, [{
        "name": "v", "description": "d", "input": ["line_filled(L,P): position P of line L is filled", "clue/3: m"],
        "output": []}])
    assert not wrong and given[0]["input"] == ["line_filled/2", "clue/3"]
    _, wrong = arguments.validate(arguments.Subproblem, [{"name": "v", "description": "d", "input": ["a thing"]}])
    assert not wrong  # the signature check of decompose says what is wrong with it


def test_a_split_with_code_gives_its_parts_examples_from_the_nodes(tmp_path):
    """The parts' examples taken from the node's (no LLM) count first there; one the model works out by hand (every
    answer set, a count, the optimum) on a larger input is left out."""
    from tiger import state
    from tiger import context
    root = root_with_examples(tmp_path)
    (root.path / "examples" / "tri.expect.yaml").write_text("all: [\"cycle(1,2). cycle(2,3). cycle(3,1).\"]\n")
    composed = '__apply_template__("@tiger/choose").\n__apply_template__("@tiger/degree").\n'
    many = "node(1..4). edge(1,2). edge(2,3). edge(3,4). edge(4,1)."  # 8 facts
    parts = [dict(TWO_PARTS[0], examples=[{"name": "count", "input": many, "expect": {"models": 3}}]), TWO_PARTS[1]]
    text = Workbench(root).decompose(parts, composed, "a guess and a check")
    assert "left out: example count: it expects models on 8 input facts" in text
    assert "@tiger/choose: " in text and "examples taken from this node's examples" in text
    choose = next(c for c in root.children if c.path.name == "choose")
    assert state.human(choose) and all(n.startswith("parent_") for n in state.human(choose))
    assert "count" not in {e.name for e in choose.examples}
    assert "taken by tiger from the parent's examples" in context._examples(choose)


def test_a_draft_that_applies_the_parts_gives_them_examples_once_it_passes(tmp_path):
    from tiger import state
    root = root_with_examples(tmp_path)
    (root.path / "examples" / "tri.expect.yaml").write_text("all: [\"cycle(1,2). cycle(2,3). cycle(3,1).\"]\n")
    bench = Workbench(root)
    bench.decompose(TWO_PARTS, "", "a guess and a check")  # no code: nothing to take examples from yet
    choose, degree = root.children
    assert not state.load(choose).derived
    choose.write_solution("{ cycle(X,Y) : edge(X,Y) }.\n")
    degree.write_solution(":- node(Y), #count { X : cycle(X,Y) } != 1.\n:- node(X), #count { Y : cycle(X,Y) } != 1.\n")
    bench.write('__apply_template__("@tiger/choose").\n__apply_template__("@tiger/degree").\n')
    assert state.load(choose).derived == ["parent_tri"] and state.load(degree).derived == ["parent_tri"]
