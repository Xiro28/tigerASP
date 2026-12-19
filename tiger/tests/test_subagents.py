"""Subproblems are solved as Claude Code runs subagents: each in a session of its own, briefed by the parent
(brief), reporting back (done's report), and siblings at once (TIGER_SUBAGENTS), each with its own display."""

import asyncio
import io

from pydantic_ai.messages import ModelRequest, UserPromptPart
from rich.console import Console

from tiger import checks
from tiger.display import Buffered, Rich
from tiger.node import BRIEF, REPORT, Node, init
from tiger.session import Session
from tiger.tests.scripted import Tools
from tiger.tests.test_decompose import TWO_PARTS
from tiger.tests.test_session import root_with_examples
from tiger.tools import Workbench

CHOOSE = "% the guess\n{ cycle(X,Y) : edge(X,Y) }.\n"
DEGREE = ":- node(Y), #count { X : cycle(X,Y) } != 1.\n:- node(X), #count { Y : cycle(X,Y) } != 1.\n"
EXAMPLES = {"choose": [{"name": "tri", "input": "node(1..3). edge(1,2). edge(2,3). edge(3,1).",
                        "expect": {"contains": ["cycle(1,2). cycle(2,3). cycle(3,1)."], "never": "cycle(1,3)."}}],
            "degree": [{"name": "ok", "input": "node(1..2). cycle(1,2). cycle(2,1).", "expect": {"sat": True}},
                       {"name": "bad", "input": "node(1..2). cycle(1,2).", "expect": {"sat": False}}]}


def test_the_brief_is_kept_and_shown_and_the_report_comes_back(tmp_path):
    root = root_with_examples(tmp_path)
    parts = [dict(TWO_PARTS[0], brief="Edges may be chosen freely: the degrees are checked apart."), TWO_PARTS[1]]
    Workbench(root).decompose(parts, reason="r")
    choose = next(c for c in root.children if c.path.name == "choose")
    assert (choose.path / BRIEF).read_text().startswith("Edges may be chosen freely")
    assert not (root.path / "sub" / "degree" / BRIEF).exists()
    from tiger import context
    assert "## The brief of the parent's session" in context.describe(choose)
    bench = Workbench(choose)
    bench.add_examples(EXAMPLES["choose"], reason="r")
    bench.write(CHOOSE)
    assert bench.done("passes", report="cycle/2: any subset of edge/2; no degree is checked.") == "Done."
    assert (choose.path / REPORT).read_text().startswith("cycle/2: any subset")
    assert "Its report: cycle/2: any subset" in context.describe(root)


def test_siblings_are_solved_at_once_up_to_the_limit(tmp_path):
    root = root_with_examples(tmp_path)
    active, peak = [0], [0]

    async def child(node, note, alone=True):
        assert not alone
        active[0] += 1
        peak[0] = max(peak[0], active[0])
        await asyncio.sleep(0.05)
        active[0] -= 1
        return f"{node.template_name}: ok"
    said = Workbench(root, run_child=child, subagents=3).decompose(TWO_PARTS, reason="r")
    assert peak[0] == 2 and said.index("@tiger/choose: ok") < said.index("@tiger/degree: ok")


def test_a_buffered_display_shows_its_session_whole_when_it_ends(tmp_path):
    out = io.StringIO()
    main = Rich(Console(file=out, width=100))
    root = root_with_examples(tmp_path)
    main.session(root, 0, "c.yaml")
    side = Buffered(main)
    side.session(root, 1, "d.yaml")
    side.call("write", {"program": "a."})
    assert "write" not in out.getvalue()
    side.end(type("R", (), {"ended": "done", "turns": 1, "reason": ""})())
    text = out.getvalue()
    assert "  ╭ session on" in text and "● write" in text and "╰ done" in text


class ByNode(Tools):
    """A scripted model whose turns depend on the node of the session (found in its first prompt): sessions that
    run at once each get their own."""

    def __init__(self, **turns):
        super().__init__()
        self.by_node = {k: list(v) for k, v in turns.items()}

    def next_turn(self, messages, info):
        first = next(str(p.content) for m in messages if isinstance(m, ModelRequest) for p in m.parts
                     if isinstance(p, UserPromptPart))
        name = next(k for k in self.by_node if f"# Node @tiger/{k}" in first or (k == "root" and "the root" in first))
        self.offered.append([t.name for t in info.function_tools])
        self.who = getattr(self, "who", []) + [name]
        if not self.by_node[name]:
            raise AssertionError(f"{name}: no turn left; results: {self.results}")
        return self.by_node[name].pop(0)


def test_a_session_solves_its_subproblems_at_once(tmp_path, monkeypatch):
    monkeypatch.setenv("TIGER_SUBAGENTS", "3")
    root = root_with_examples(tmp_path)
    composed = ('__apply_template__("@tiger/choose").\n__apply_template__("@tiger/degree").\n'
                ':- cycle(X,X).\n')
    spec = {"vocabulary": [{"predicate": "node/1", "role": "input", "meaning": "node(N): a node"},
                           {"predicate": "edge/2", "role": "input", "meaning": "edge(X,Y): an edge"},
                           {"predicate": "cycle/2", "role": "output", "meaning": "cycle(X,Y): a chosen edge"}],
            "requirements": [{"text": "Edges are chosen.", "quote": "what must be computed"},
                             {"text": "One in, one out.", "quote": "what is given"}]}
    parts = [dict(TWO_PARTS[0], covers=["R1"]), dict(TWO_PARTS[1], covers=["R2"])]
    composed = "% R1, R2: the guess and its check\n" + composed
    llm = ByNode(
        root=[[("specify", spec)],
              [("decompose", {"subproblems": parts, "reason": "a guess and a check"})],
              [("write", {"program": composed})], [("done", {"reason": "it applies both"})]],
        choose=[[("add_examples", {"examples": EXAMPLES["choose"], "reason": "r"}), ("write", {"program": CHOOSE})],
                [("edit", {"old_text": "% the guess", "new_text": "% R1: the guess"})],
                [("done", {"reason": "any edges", "report": "cycle/2: any subset of the edges"})]],
        degree=[[("add_examples", {"examples": EXAMPLES["degree"], "reason": "r"}),
                 ("write", {"program": "% R2\n" + DEGREE})],
                [("done", {"reason": "the counts"})]])
    out = io.StringIO()
    report = Session(llm, Rich(Console(file=out, width=120)), turns=6, depth=1, decompose="auto").run(root)
    assert llm.results[0].startswith("Written to spec.md")
    assert report.ended == "done" and checks.status(root) == "solved"
    assert {c.node.path.name for c in report.children} == {"choose", "degree"}
    outcome = next(r for r in llm.results if "@tiger/choose: solved" in r)
    assert "its report: cycle/2: any subset of the edges" in outcome and 'apply it: __apply_template__("@tiger/choose"' in outcome
    text = out.getvalue()
    choose, degree = text.index("session on @tiger/choose"), text.index("session on @tiger/degree")
    first, second = sorted([choose, degree])
    assert text.index("╰ done", first) < second  # each session's block whole, not interleaved


def test_a_subproblem_with_no_input_is_not_written(tmp_path):
    root = root_with_examples(tmp_path)
    said = Workbench(root).decompose([dict(TWO_PARTS[0], name="domain", input=[], output=[]), TWO_PARTS[1]],
                                     reason="r")
    assert "Not written: domain: no input" in said and [c.path.name for c in root.children] == ["degree"]


def test_done_says_whose_examples_fail(tmp_path):
    root = root_with_examples(tmp_path)
    Workbench(root).decompose(TWO_PARTS, reason="r")
    degree = next(c for c in root.children if c.path.name == "degree")
    bench = Workbench(degree)
    bench.add_examples(EXAMPLES["degree"], reason="r")
    bench.write(":- node(X), not node(X).\n")  # accepts everything: bad fails
    said = bench.done("r")
    assert "examples you wrote: bad" in said and "of the human" not in said


def test_done_names_the_errors_of_a_node_that_passes(tmp_path):
    root = root_with_examples(tmp_path)
    Workbench(root).decompose(TWO_PARTS, reason="r")
    degree = next(c for c in root.children if c.path.name == "degree")
    bench = Workbench(degree)
    bench.add_examples(EXAMPLES["degree"], reason="r")
    bench.write(DEGREE)
    (degree.path / "examples" / "ok.in.lp").write_text("node(1..2). cycle(1,2). cycle(2,1). size(2).\n")
    said = bench.done("r")
    assert "passes every example, but the node has errors" in said and "size/1, which is not an input" in said


def test_an_example_with_facts_of_no_input_is_not_written(tmp_path):
    root = root_with_examples(tmp_path)
    Workbench(root).decompose(TWO_PARTS, reason="r")
    degree = next(c for c in root.children if c.path.name == "degree")
    said = Workbench(degree).add_examples([dict(EXAMPLES["degree"][0], input="node(1). cycle(1,1). size(1).")],
                                          reason="r")
    assert said.startswith("0 of 1 written.") and "facts of size/1, which is no input of this node" in said


def test_a_session_beside_others_is_announced_and_shows_its_status_live(tmp_path):
    out = io.StringIO()
    main = Rich(Console(file=out, width=100))
    root = root_with_examples(tmp_path)
    main.session(root, 0, "c.yaml")
    side = Buffered(main)
    side.session(root, 1, "d.yaml")
    assert "a session beside the others" in out.getvalue()
    side.turn(2, 10)
    side.call("write", {"program": "a."})
    side.result("write", "The draft has 1 lines. All 3 examples pass.")
    side.stream("thinking", "now the counts", 12, 3.0)
    assert list(main.sides.values()) == [side]
    live = io.StringIO()
    Console(file=live, width=100).print(main._live())  # its own panel, in the live part of the main display
    shown = live.getvalue()
    assert "r · thinking · 12 tokens" in shown and "● write" in shown and "All 3 examples pass" in shown
    assert "now the counts" in shown
    side.end(type("R", (), {"ended": "done", "turns": 1, "reason": ""})())
    assert main.sides == {}


def test_sessions_beside_each_other_get_panels_one_below_the_other(tmp_path):
    root = root_with_examples(tmp_path)
    for width, across in ((150, False), (70, False)):
        main = Rich(Console(file=io.StringIO(), width=width))
        main.session(root, 0, "c.yaml")
        for name in ("first", "second"):
            side = Buffered(main)
            side.session(root, 1, "d.yaml")
            side.label = name
            main.beside(name, side)
            side.call("run", {"input": name})
        live = io.StringIO()
        Console(file=live, width=width).print(main._live())
        rows = [line for line in live.getvalue().splitlines() if "first" in line or "second" in line]
        assert any("first" in r and "second" in r for r in rows) == across


def test_a_subproblem_saying_what_another_node_says_is_not_written(tmp_path):
    root = root_with_examples(tmp_path)
    Workbench(root).decompose([{"name": "latin", "description": "Check that a square is a Latin square: each "
                                "value once in each row and column.", "input": ["entry/3"], "output": []}], reason="r")
    said = Workbench(root).decompose([{"name": "grid", "description": "Verify that a grid is a Latin square: each "
                                       "row and each column contains each value once.", "input": ["g/3"],
                                       "output": []}], reason="r")
    assert "grid: it says what @tiger/latin says already" in said and "apply that one" in said


def test_covers_are_read_leniently_and_a_requirement_of_another_node_is_pointed_at(tmp_path):
    from tiger import spec
    assert spec.ids(["R1: each square", "r2", "R3, R4"]) == ["R1", "R2", "R3", "R4"]
    root = root_with_examples(tmp_path)
    (root.path / "problem.md").write_text("---\ninput: [node/1, edge/2]\noutput: [cycle/2]\n---\n# R\n\nChoose "
                                          "edges. Each node has one in and one out.\n")
    from tiger.tests.test_decompose import GUESS_SPEC
    Workbench(root).specify(GUESS_SPEC["vocabulary"], [{"text": "R1: Edges are chosen.", "quote": "choose edges"},
                                                       {"text": "One in, one out.", "quote": "one in and one out"}])
    assert "R1. Edges are chosen." in spec.text(root)  # not "R1. R1: ..."
    Workbench(root).decompose([dict(TWO_PARTS[0], covers=["R1: edges"]), dict(TWO_PARTS[1], covers=["R2"])],
                              reason="r")
    choose = next(c for c in root.children if c.path.name == "choose")
    said = Workbench(choose)._coverage([{"name": "again", "covers": ["R2: one in"]}], complete=False)
    assert "again: covers R2, which is no requirement of this node" in said[0]
    assert "@tiger/degree says R2 already" in said[0]


def test_the_status_line_goes_back_to_the_parent_and_shows_sessions_beside_each_other(tmp_path):
    from tiger.display import Status, fork
    shown = []
    root = root_with_examples(tmp_path)
    Workbench(root).decompose(TWO_PARTS, reason="r")
    choose, degree = sorted(root.children, key=lambda c: c.path.name)
    ended = type("R", (), {"ended": "done", "turns": 1, "reason": ""})()
    main = Status(shown.append)
    main.session(root, 0, "c")
    main.session(choose, 1, "c")
    main.turn(3, 10)
    assert shown[-1] == "@tiger/choose: turn 3"
    main.end(ended)
    main.turn(2, 10)
    assert shown[-1] == "r: turn 2"  # back on the parent
    a, b = fork(main), fork(main)
    a.session(choose, 1, "c")
    b.session(degree, 1, "c")
    a.turn(1, 10)
    assert "r: turn 2" in shown[-1] and "@tiger/choose: turn 1" in shown[-1] and "@tiger/degree: session" in shown[-1]
    a.end(ended)
    b.end(ended)
    assert shown[-1] == "r: turn 2"


def test_the_outcomes_of_subagents_are_shown_whole(tmp_path):
    out = io.StringIO()
    display = Rich(Console(file=out, width=200))
    display.session(root_with_examples(tmp_path), 0, "c")
    display.result("decompose", "\n".join(f"line {i}" for i in range(12)))
    display.result("write", "\n".join(f"w {i}" for i in range(12)))
    text = out.getvalue()
    assert "line 11" in text and "w 3" in text and "w 4" not in text


def test_an_expectation_given_as_one_string_is_one_output_and_its_errors_are_its_own():
    from tiger import examples as ex
    one = {"name": "a", "input": "clue(1,1,1,7).", "expect": {"contains": "square(1,1,1,7)."}}
    assert ex.expectations(one["expect"]) == {"contains": ["square(1,1,1,7)."]}
    found = ex.problems([one], ["square/4", "clue/4"], [])
    assert len(found) == 1 and "no output of this node" in found[0] and "it is a check" in found[0]
    assert ex.problems([dict(one, expect={"contains": ["p("]})])[0].startswith(
        "example a: its expectation contains ('p(') is not a set of facts")
    assert "its input is not a set of facts" in ex.problems([dict(one, input="clue(1)")])[0]
    assert "end with a period" in ex.problems([dict(one, input="clue(1)")])[0]


def test_a_human_at_the_terminal_answers_ask_and_the_session_goes_on(tmp_path):
    from tiger import tree
    root = root_with_examples(tmp_path)
    asked = []
    bench = Workbench(root)
    bench.human = lambda node, question: asked.append(question) or "the example is right: count runs, not cells"
    said = bench.ask("example", "Is example tri right?", "it has three nodes")
    assert said.startswith("The human answers: the example is right") and not bench.ended
    assert "Is example tri right?" in asked[0] and "## To answer" not in asked[0]
    assert not tree.waiting(root) and "by the human: the example is right" in (root.path / "_tiger/.trace/attempts.md").read_text()
    bench = Workbench(root)
    bench.human = lambda node, question: ""  # no answer: the node waits, as without a human
    assert bench.ask("example", "Again?") == "Asked: the node waits for a human." and bench.ended == "ask"
    assert tree.waiting(root)


def test_a_node_does_not_ask_again_what_a_subproblem_asks_already(tmp_path):
    from tiger import tree
    root = root_with_examples(tmp_path)
    Workbench(root).decompose(TWO_PARTS, reason="r")
    choose = next(c for c in root.children if c.path.name == "choose")
    assert Workbench(choose).ask("example", "Is tri right?") == "Asked: the node waits for a human."
    said = Workbench(root).ask("part", "Can you confirm what choose asks?")
    assert said.startswith("Not asked: @tiger/choose asks a human already") and not tree.waiting(root)
    assert [n.template_name for n in tree.all_waiting(root)] == ["@tiger/choose"]


def test_the_humans_answer_is_kept_for_the_later_sessions_of_the_node(tmp_path):
    from tiger import context, tree
    root = root_with_examples(tmp_path)
    Workbench(root).decompose(TWO_PARTS, reason="r")
    choose = next(c for c in root.children if c.path.name == "choose")
    Workbench(choose).ask("example", "Is tri right, or should it be sat false?", "three nodes")
    tree.answered(choose, "hint: it is unsat", "it is unsat")
    assert not (choose.path / tree.QUESTION).exists()
    shown = context.describe(choose)
    assert "## Answers to questions of this node" in shown and "(by the human)" in shown
    assert "Is tri right, or should it be sat false?" in shown and "it is unsat" in shown
    assert "three nodes" not in shown  # the question, not its evidence
    assert "Answers to questions" not in context.describe(root)


def test_twins_on_renamed_data_and_only_applicable_templates_are_pointed_to(tmp_path):
    from tiger import checks
    root = init(tmp_path / "g", "G", ["height/1", "width/1", "row_clue/3", "col_clue/3"], ["filled/2"])
    rows = {"name": "check_rows", "description": "For each row, the runs of filled cells match the row_clue facts.",
            "input": ["filled/2", "row_clue/3", "height/1", "width/1"], "output": []}
    cols = {"name": "check_cols", "description": "For each column, the runs of filled cells match the col_clue facts.",
            "input": ["filled/2", "col_clue/3", "height/1", "width/1"], "output": []}
    found = Workbench(root)._same_interfaces([rows, cols])
    assert len(found) == 1 and found[0].startswith("check_cols: it says what check_rows says, on data of the same "
                                                   "shape (only col_clue/3, row_clue/3 differ)")
    # a cousin's subproblem cannot be applied here: never pointed to
    init(root.path / "sub" / "a", "A", ["filled/2"], [])
    cousin = init(root.path / "sub" / "a" / "sub" / "runs", "Runs", ["filled/2"], ["run/3"],
                  "The runs of filled cells.")
    cousin.write_solution("run(1,1,1) :- filled(1,1).\n")
    b = init(root.path / "sub" / "b", "B", ["filled/2"], [])
    mine = {"name": "runs", "description": "The runs of filled cells.", "input": ["filled/2"], "output": ["run/3"]}
    assert Workbench(b)._same_interfaces([mine]) == []
    said = Workbench(Node(root.path / "sub" / "a"))._same_interfaces([dict(mine, name="runs_again")])
    assert len(said) == 1 and "@tiger/a/runs" in said[0] and "call subproblem with its name" in said[0]
    # the program's own syntax error is not the templates'
    assert checks.expansion_error('p :- q, not (r, s).\n__apply_template__("@tiger/x").') .startswith("syntax error")
    assert checks.expansion_error('p.\n__apply_template__("@tiger/x").') == "template expansion"


def test_a_terminal_is_seen_also_while_the_live_display_replaces_stdout(monkeypatch):
    import sys
    from tiger import cli

    class Tty(io.StringIO):
        def isatty(self):
            return True
    monkeypatch.setattr(sys, "__stdin__", Tty())
    monkeypatch.setattr(sys, "__stdout__", Tty())
    monkeypatch.setattr(sys, "stdout", io.StringIO())  # Rich's Live proxy: no terminal
    assert cli.at_terminal()


def test_auto_mode_answers_a_question_with_the_model_as_a_reviewer_of_the_whole_problem(tmp_path):
    from pydantic_ai.messages import ModelResponse, TextPart
    from tiger import context, tree
    from tiger.session import Session
    root = root_with_examples(tmp_path)
    Workbench(root).decompose(TWO_PARTS, reason="r")
    choose = next(c for c in root.children if c.path.name == "choose")
    asked = []

    class Model:
        settings = None

        async def turn(self, agent, conversation, text, deps, progress=None, answered=None):
            asked.append(text)
            conversation.messages.append(ModelResponse(parts=[TextPart("No: the text says every node has one edge.")]))

        def fresh(self):
            return self
    session = Session(None, auto=True)
    session.llm = Model()
    session.agent = lambda system, tools=True, llm=None: None
    assert session.auto and session.human == session.auto_answer
    bench = Workbench(choose)
    bench.human, bench.answerer = session.human, "the model (auto mode)"
    said = bench.ask("example", "May a node choose no edge?", "tri")
    assert said.startswith("The model (auto mode) answers: No: the text says") and not bench.ended
    assert "# The whole problem" in asked[0] and root.description.strip()[:20] in asked[0]  # not isolated
    assert "May a node choose no edge?" in asked[0] and "The part that asks: @tiger/choose" in asked[0]
    assert not tree.waiting(choose)
    assert "## Answer (by the model (auto mode))" in (choose.path / "_tiger/answer.md").read_text()
    assert "No: the text says" in context.describe(choose)


def test_auto_mode_answers_from_within_a_session_whose_loop_holds_the_connections(tmp_path):
    """The ask tool runs while the session's event loop runs: the reviewer answers on a thread with a loop of its
    own, and a model's HTTP connections belong to the loop that used it first ("bound to a different event loop")."""
    from functools import cached_property
    from tiger.llm import Conversation

    class Bound(Tools):
        @cached_property
        def model(self):
            self.loop = asyncio.get_running_loop()
            return super().model

        async def _stream(self, messages, info):
            assert asyncio.get_running_loop() is self.loop, "bound to a different event loop"
            async for piece in super()._stream(messages, info):
                yield piece
    root = root_with_examples(tmp_path)
    llm = Bound("hi", "Yes: the text says so.")
    session = Session(llm, auto=True)

    async def in_a_session():
        await llm.turn(session.agent("s", tools=False), Conversation(system="s"), "hi", None)  # the session's loop
        return session.auto_answer(root, "Is it so?")
    assert asyncio.run(in_a_session()) == "Yes: the text says so."


def test_a_contains_item_that_is_part_of_an_answer_set_says_an_output_is_a_whole_one(tmp_path):
    from tiger import checks
    node = init(tmp_path / "c", "C", ["filled/2"], ["run/3"])
    (node.path / "examples" / "two.in.lp").write_text("filled(1,1). filled(1,4).\n")
    (node.path / "examples" / "two.expect.yaml").write_text("contains:\n- run(1,1,2).\n- run(1,4,2).\n")
    node.write_solution("run(1,1,2) :- filled(1,1). run(1,4,2) :- filled(1,4).\n")
    [outcome] = checks.check_all(node)
    assert not outcome.ok and "An output is a whole answer set" in str(outcome.details)
    (node.path / "examples" / "two.expect.yaml").write_text("contains:\n- run(1,1,2). run(1,4,2).\n")
    assert checks.check_all(node)[0].ok


def test_a_subproblem_no_program_applies_is_set_aside_at_done_and_taken_back_when_applied(tmp_path):
    from tiger import context, lint, state, templates, tree
    root = root_with_examples(tmp_path)
    Workbench(root).decompose(TWO_PARTS, reason="r")
    choose, degree = (next(c for c in root.children if c.path.name == n) for n in ("choose", "degree"))
    choose.write_solution(CHOOSE)
    degree.write_solution(DEGREE)
    root.write_solution('__apply_template__("@tiger/choose", (node, node), (edge, edge), (cycle, cycle)).\n' + DEGREE)
    said = Workbench(root)._set_aside()
    assert "Set aside, as no program applies it: degree" in said and state.unused(degree) and not state.unused(choose)
    assert tree.in_use(root) == [choose] and "Set aside (not applied): degree" in root.attempts
    assert "@tiger/degree" not in dict(templates.available(root)) and "@tiger/choose" in dict(templates.available(root))
    assert not [i for i in lint.lint(root) if "not applied" in i.text]
    assert "(1 set aside, not applied)" in context.status_line(root)
    assert "### degree (set aside" in context.describe(root)
    assert Workbench(root)._set_aside() == ""  # said once
    root.write_solution(root.solution + '__apply_template__("@tiger/degree", (node, node), (cycle, cycle)).\n')
    assert not state.unused(degree) and tree.in_use(root) == [choose, degree]  # applied again (restore): back


def test_a_split_kept_aside_keeps_its_subproblems(tmp_path):
    from tiger import attempts, state, tree
    root = root_with_examples(tmp_path)
    Workbench(root).decompose(TWO_PARTS, reason="r")
    split = ('__apply_template__("@tiger/choose", (node, node), (edge, edge), (cycle, cycle)).\n'
             '__apply_template__("@tiger/degree", (node, node), (cycle, cycle)).\n')
    attempts.record(root, split, "decompose")
    attempts.record(root, "{ cycle(X,Y) : edge(X,Y) } = 1 :- node(X).\n:- node(Y), #count { X : cycle(X,Y) } != 1.\n",
                    "draft")
    assert tree.split_aside(root) is not None
    assert tree.set_aside(root) == [] and not any(state.unused(c) for c in root.children)


def test_done_writes_what_tiger_checked_after_the_models_report(tmp_path):
    root = root_with_examples(tmp_path)
    Workbench(root).decompose([dict(p, examples=EXAMPLES[p["name"]]) for p in TWO_PARTS], reason="r")
    degree = next(c for c in root.children if c.path.name == "degree")
    degree.write_solution(DEGREE + ":- cycle(X,X).\n")  # implied: no example tells it
    said = Workbench(degree).done("passes", report="Every node: one edge in, one out. Every constraint is needed.")
    assert said.startswith("Done.")
    report = (degree.path / REPORT).read_text()
    assert report.startswith("Every node: one edge in, one out.")  # the model's, then tiger's
    assert "## What tiger checked" in report and "`#false :- cycle(X,X).`" in report
    assert "## What tiger checked" in degree.attempts
    Workbench(degree).done("again", report="Shorter.")  # said again: replaced, not added twice
    assert (degree.path / REPORT).read_text().count("## What tiger checked") == 1


def test_a_solved_subproblem_that_nothing_changed_is_not_run_again(tmp_path):
    # in nono, the root called compute_domains 7 times to "show the solution": 7 sessions of 1 turn, done
    import asyncio
    from tiger.node import Node, init
    from tiger.tools import Workbench
    root = init(tmp_path / "p", "p", ["a/1"], ["b/1"], "Copy a to b.")
    child = init(root.path / "sub" / "copy", "copy", ["x/1"], ["y/1"], "Copy x to y.")
    child.write_solution("y(X) :- x(X).\n")
    (child.path / "examples").mkdir(exist_ok=True)
    (child.path / "examples" / "one.in.lp").write_text("x(1).\n")
    (child.path / "examples" / "one.expect.yaml").write_text("all:\n- y(1).\n")
    (child.path / "examples" / "none.in.lp").write_text("x(1).\n")
    (child.path / "examples" / "none.expect.yaml").write_text("rejects:\n- y(2).\n")
    runs = []

    def run_child(node, note, alone=True):
        runs.append(note)
        return f"{node.template_name}: solved, after 1 turns (done)"
    bench = Workbench(Node(root.path), run_child=run_child)
    call = lambda note="": asyncio.run(bench.asubproblem("copy", note))
    from tiger import tree
    assert tree.solved(Node(child.path))
    call()
    assert call().startswith("Not run: @tiger/copy is solved and nothing changed") and len(runs) == 1
    said = call("x(3) gives y(3)")  # a note is always run
    assert not said.startswith("Not run") and len(runs) == 2
    said = call("show me the program")  # nothing changed: the program is shown after the session
    assert len(runs) == 3 and "@tiger/copy is as it was" in said and "y(X) :- x(X)." in said and "x/1 -> y/1" in said
    said = call()
    assert said.startswith("Not run") and "y(X) :- x(X)." in said and len(runs) == 3
    (child.path / "examples" / "two.in.lp").write_text("x(2).\n")  # something changed: run
    (child.path / "examples" / "two.expect.yaml").write_text("all:\n- y(2).\n")
    call()
    assert len(runs) == 4


def test_interactive_mode_proposes_an_answer_that_enter_accepts(tmp_path, monkeypatch):
    from pydantic_ai.messages import ModelResponse, TextPart
    from tiger import cli, tree
    from tiger.session import Session
    root = root_with_examples(tmp_path)

    class Model:
        settings = None

        async def turn(self, agent, conversation, text, deps, progress=None, answered=None):
            conversation.messages.append(ModelResponse(parts=[TextPart("Yes: the text says one edge per node.")]))

        def fresh(self):
            return self
    session = Session(None)
    session.llm = Model()
    session.agent = lambda system, tools=True, llm=None: None
    assert session.propose(root, "Is tri right?") == "Yes: the text says one edge per node."

    class Display:
        def pause(self): pass
        def resume(self): pass
    typed = iter(["", "no: two edges", "wait"])
    monkeypatch.setattr(cli.console, "input", lambda prompt="": next(typed))
    bench = Workbench(root)
    bench.human = cli.ask_human(Display(), session)
    said = bench.ask("example", "Is example tri right?", "it has three nodes")  # Enter: the proposal
    assert said.startswith("The human (the model's proposal, accepted) answers: Yes: the text says")
    assert "## Answer (by the human (the model's proposal, accepted))" in (root.path / "_tiger/answer.md").read_text()
    said = Workbench(root, human=bench.human).ask("example", "And loop?")  # an answer of the human's own
    assert said.startswith("The human answers: no: two edges")
    waiting = Workbench(root, human=bench.human)
    assert waiting.ask("example", "And chain?") == "Asked: the node waits for a human." and tree.waiting(root)


def test_a_proposal_that_does_not_come_in_time_is_left_out(tmp_path, monkeypatch):
    import asyncio
    from tiger import session as sessions
    from tiger.session import Session
    root = root_with_examples(tmp_path)

    class Slow:
        settings = None

        async def turn(self, *args, **kwargs):
            await asyncio.sleep(5)

        def fresh(self):
            return self
    session = Session(None)
    session.llm = Slow()
    session.agent = lambda system, tools=True, llm=None: None
    monkeypatch.setattr(sessions, "PROPOSE_SECONDS", 0.2)
    assert session.propose(root, "Is tri right?") is None
