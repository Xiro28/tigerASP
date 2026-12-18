"""Planning and decomposition: a fresh node is planned before its first draft (--decompose auto), a plan may split
it into subproblems given by name, text and interface only, and the node then composes them."""

import pytest

from tiger import arguments, checks, context, tree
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


def test_a_fresh_node_is_planned_before_its_first_draft(guess):
    tagged = "% R1, R2: one edge out and one in\n" + GOOD
    llm = Tools([("write", {"program": GOOD})],
                [("plan", {"parts": [{"name": "guess", "description": "x"}], "reason": "r"})],
                [("specify", GUESS_SPEC)],
                [("plan", {"parts": [{"name": "guess", "description": "an edge out of each node", "covers": ["R1"]},
                                     {"name": "count", "description": "one edge into each node"}],
                           "reason": "two rules"})],
                [("plan", {"parts": [{"name": "guess", "description": "an edge out of each node", "covers": ["R1"],
                                      "steps": ["choose one edge out of each node"]},
                                     {"name": "count", "description": "one edge into each node", "covers": ["R2"],
                                      "steps": ["no node with a count of chosen edges in other than 1"]}],
                           "reason": "two rules"})],
                [("write", {"program": GOOD})], [("done", {"reason": "it passes"})],
                [("edit", {"old_text": GOOD, "new_text": tagged})], [("done", {"reason": "it passes"})])
    report = Session(llm, turns=9, decompose="auto").run(guess)
    assert report.ended == "done" and guess.solution == tagged
    assert llm.results[0].startswith("Not written: specify first") and "(specify)" in llm.questions[0]
    assert llm.results[1].startswith("Not planned: specify first")
    assert llm.results[2].startswith("Written to spec.md") and "R2. Every node has one chosen edge in." in llm.results[2]
    assert llm.results[3].startswith("Not planned: refine each part into its steps") and "guess, count" in llm.results[3]
    assert llm.results[4] == ("Planned: one program for this node, 2 steps (about 8 rules of its own at most), its "
                              "parts in the to-do list. Write the draft now.")
    assert llm.results[6].startswith("Not done: no rule says R1 (Every node has one chosen edge out.); R2")
    assert "plan" in llm.offered[0] and "decompose" in llm.offered[0] and "plan" not in llm.offered[-1]
    assert "## Plan: one program (guess, count)" in guess.attempts
    assert "A node with no program is first specified" in report.node.path.joinpath(
        "conversations", "001-session.yaml").read_text()  # the system prompt says when to split


def test_a_node_with_a_program_or_a_resumed_draft_is_not_planned_again(guess):
    guess.write_solution(GOOD)
    llm = Tools([("edit", {"old_text": "{ cycle(X,Y)", "new_text": "{ cycle(X,Y)"})], [("done", {"reason": "r"})])
    Session(llm, turns=3, decompose="auto").run(guess, hint="again")
    assert llm.results[0].startswith("Edited.") and "plan" not in llm.offered[0]


def test_a_plan_that_splits_writes_the_subproblems_and_the_node_composes_them(tmp_path):
    root = root_with_examples(tmp_path)
    composed = '__apply_template__("@tiger/choose").\n__apply_template__("@tiger/degree").\n'
    (root.path / "problem.md").write_text("---\ninput: [node/1, edge/2]\noutput: [cycle/2]\n---\n# R\n\nChoose "
                                          "edges as a cycle. Each node has one in and one out.\n")
    vocabulary = [dict(v) for v in GUESS_SPEC["vocabulary"]]
    llm = Tools([("specify", {"vocabulary": vocabulary, "requirements": [
                    {"text": "Some edges are chosen.", "quote": "choose edges"},
                    {"text": "One in, one out.", "quote": "each node has one in and one out"}]})],
                [("plan", {"parts": [dict(TWO_PARTS[0], covers=["R1"]), dict(TWO_PARTS[1], covers=["R2"])],
                           "split": True, "reason": "a guess and a check"})],
                # sub/choose (one level down: too deep to split again, so no plan): its examples first
                [("add_examples", {"examples": [{"name": "tri", "input": TRI, "expect": {
                    "contains": ["cycle(1,2). cycle(2,3). cycle(3,1)."]}}], "reason": "a triangle"}),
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
    planned = next(r for r in llm.results if "written, with" in r)  # plan's, after the sessions on the parts
    assert "@tiger/choose: written, with 0 examples (its session writes them first)" in planned
    assert "@tiger/degree: solved" in planned and 'write it (write), applying its subproblems' in planned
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
    assert llm.results[0].startswith("Not written: specify first") and "specify" in llm.offered[0]
    assert "(specify)" in llm.questions[0] and "This run decomposes the problem: split it." in llm.questions[0]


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
    one = '__apply_template__("@tiger/third", (cycle, cycle)).\n'
    said = bench.decompose([dict(TWO_PARTS[0], name="third")], code=one, reason="r")
    assert "Not written: the program would be one call of @tiger/third" in said.replace("code: ", "Not written: ")


def test_a_subproblem_is_one_program_until_a_draft_of_it_is_too_long(tmp_path):
    root = root_with_examples(tmp_path)
    Workbench(root).decompose(TWO_PARTS, reason="r")
    child = next(c for c in root.children if c.path.name == "choose")
    bench = Workbench(child, max_rules=2)
    assert not bench.may_split and "decompose" not in [d["function"]["name"] for d in bench.offered()]
    assert bench.decompose(TWO_PARTS, reason="r").startswith("Not split: a subproblem is written as one program")
    assert bench.write(GOOD + "a(X) :- node(X).\n").startswith("Not written: the draft would have 3 rules")
    assert bench.may_split and "decompose" in [d["function"]["name"] for d in bench.offered()]


def test_a_program_that_is_one_call_of_its_subproblem_is_refused(tmp_path):
    root = root_with_examples(tmp_path)
    Workbench(root).decompose(TWO_PARTS, reason="r")
    (root.path / "sub" / "choose" / "solution.lp").write_text("{ cycle(X,Y) : edge(X,Y) }.\n")
    bench = Workbench(root)
    one = '__apply_template__("@tiger/choose", (cycle, cycle)).\n'
    assert bench.write(one).startswith("Not written: the program would be one call of @tiger/choose")
    assert not bench.write(one + ":- node(X), not cycle(X,_).\n").startswith("Not written")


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


def test_a_subproblem_must_read_the_data_its_requirements_need(tmp_path):
    from tiger import spec
    from tiger.node import init
    root = init(tmp_path / "mols", "MOLS", ["size/1", "clue/4"], ["square/4"],
                "Fill N x N squares: each value 1..N once per row and column.")
    spec.write(root, [{"predicate": "size/1", "role": "input", "meaning": "size(N): the squares are N x N"},
                      {"predicate": "clue/4", "role": "input", "meaning": "clue(K,R,C,V): a given cell"},
                      {"predicate": "square/4", "role": "output", "meaning": "square(K,R,C,V): a cell"}],
               [{"text": "Every value 1..N appears once in each row and column.",
                 "quote": "each value 1..N once per row and column"}])
    assert spec.bounds("values 1..N, and K..3, A and B") == {"N", "K"}
    assert spec.carriers(root, "N") == ["size/1"] and spec.carriers(root, "V") == ["clue/4"]
    latin = {"name": "latin", "description": "One Latin square.", "input": ["square/4"], "output": [],
             "covers": ["R1"]}
    bench = Workbench(root)
    assert bench._missing_data([latin]) == [
        'latin: it needs N ("..N" in what it covers), which size/1 gives, and it does not read it: add size/1 to its '
        'input. A subproblem receives all the data it needs; its other predicates are its own.']
    assert bench._missing_data([dict(latin, input=["square/4", "size/1"])]) == []
    assert bench._missing_data([dict(latin, covers=[], description="A check.")]) == []  # needs no bound


def test_a_subproblem_that_puts_the_other_parts_together_is_refused(guess):
    line = {"name": "line_check", "description": "A line reads as its clue.", "input": ["node/1", "edge/2"],
            "output": []}
    main = {"name": "main", "description": "Guesses the cycle, applies line_check to rows and columns.",
            "input": ["node/1", "edge/2"], "output": ["cycle/2"]}
    found = Workbench(guess)._composing([line, main])
    assert len(found) == 1 and found[0].startswith("main: it uses line_check, another part of this split")
    alone = dict(main, description="Guesses the cycle; @tiger/line_check_rows is not a part.")
    assert Workbench(guess)._composing([line, alone]) == []


def test_a_split_leaves_to_this_node_what_no_subproblem_covers(guess):
    from tiger import spec
    root = guess
    assert Workbench(root).specify(**GUESS_SPEC).startswith("Written to spec.md")
    parts = [dict(TWO_PARTS[0], covers=["R1"]), dict(TWO_PARTS[1], covers=["R1"])]
    said = Workbench(root).plan(parts, split=True, reason="r")  # R2 in no part: the node's own program says it
    assert "Not planned" not in said and [c.path.name for c in root.children] == ["choose", "degree"]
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


def test_a_part_refined_into_more_than_three_steps_is_a_subproblem_the_others_rules_of_this_node(guess):
    bench = Workbench(guess)
    parts = [{"name": "line", "description": "The runs of a line match its clue.", "input": ["cell/2", "clue/2"],
              "output": [], "steps": LINE_STEPS},
             {"name": "grid", "description": "Guess the filled cells, and apply line to rows and columns.",
              "steps": ["guess filled(R,C) for each cell", "apply line to each row and to each column"]}]
    said = bench.plan(parts, reason="one line check, applied twice")
    assert [c.path.name for c in guess.children] == ["line"] and bench.planned
    assert "This node's own parts: grid (2 steps: about 10 rules of its own at most)" in said
    text = (guess.path / "sub" / "line" / "problem.md").read_text()
    assert "## Its steps, as the parent sees them" in text and "- the length of each run" in text
    assert "guess filled(R,C) for each cell" in (guess.path / "conversations" / "todo.yaml").read_text().replace("\n   ", "")
    eleven = "\n".join(f"p{i}(X) :- node(X)." for i in range(11))
    refused = bench.write(eleven)
    assert refused.startswith("Not written: the draft would have 11 rules of its own, more than the plan gives")
    assert "refine it. Call plan again" in refused and bench.write(eleven[:-len("p10(X) :- node(X).")]).startswith(
        "The draft")


def test_a_plan_without_steps_or_with_a_subproblem_without_interface_is_refused(guess):
    bench = Workbench(guess)
    said = bench.plan([{"name": "line", "description": "x"}], reason="r")
    assert said.startswith("Not planned: refine each part into its steps") and not bench.planned
    said = bench.plan([{"name": "line", "description": "x", "steps": LINE_STEPS}], reason="r")
    assert said.startswith("Not planned: line has more than 3 steps, so it is a subproblem: give its interface")
    assert not guess.children


def test_the_first_plan_names_the_templates_that_match_its_parts_once(guess, monkeypatch):
    monkeypatch.setenv("TIGER_TEMPLATE_CHECK", "1")
    parts = [{"name": "cycle", "description": "A hamiltonian cycle of the graph: every node visited once.",
              "steps": ["guess a cycle", "every node reached"]}]
    bench = Workbench(guess)
    said = bench.plan(parts, reason="r")
    assert said.startswith("Not planned yet: these templates match steps of the parts") and "- cycle: @dumbo/" in said
    assert not bench.planned and bench.plan(parts, reason="r").startswith("Planned: one program")
    looked = Workbench(guess)  # a session that looked at them is not told
    for step in parts[0]["steps"]:
        looked.find_templates(step)
    assert looked.plan(parts, reason="r").startswith("Planned: one program")
    split = Workbench(guess)  # decompose too, once
    assert split.decompose([dict(TWO_PARTS[0], description="A hamiltonian cycle: every node visited once.")],
                           reason="r").startswith("Not split yet: these templates match steps")
