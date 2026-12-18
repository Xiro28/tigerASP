"""What the tools say back that keeps a session on course: drafts recorded by tiger, a run loop, an input with no
answer set, a draft with no examples, example names."""

import shutil

from tiger.node import Node
from tiger.tests.test_cli import DEMO
from tiger.tests.test_session import GOOD, LOOSE
from tiger.tools import RUNS, Workbench


def guess(tmp_path, examples=True) -> Node:
    ignore = ["attempts*", "conversations", "solution.lp"] + ([] if examples else ["examples"])
    shutil.copytree(DEMO / "sub" / "guess", tmp_path / "guess", ignore=shutil.ignore_patterns(*ignore))
    return Node(tmp_path / "guess")


def test_runs_that_change_nothing_are_called_a_loop(tmp_path):
    bench = Workbench(guess(tmp_path))
    bench.write(LOOSE)
    said = [bench.run("forced") for _ in range(RUNS)]
    assert all("<system-reminder>" not in s for s in said[:-1])
    assert f"{RUNS} runs since the draft or the examples last changed" in said[-1]
    bench.edit(LOOSE.strip(), GOOD.strip())  # a change: the count starts again
    assert "<system-reminder>" not in bench.run("forced")


def test_no_answer_set_asks_whether_the_input_has_one(tmp_path):
    bench = Workbench(guess(tmp_path))
    said = bench.run("node(1).", rules=":- node(1).", draft=False)
    assert said.startswith("No answer set") and "does this input have a solution at all, by the text?" in said


def test_a_draft_with_no_examples_is_untested_and_examples_record_it(tmp_path):
    node = guess(tmp_path, examples=False)
    bench = Workbench(node)
    assert bench.write(GOOD).startswith("The draft has 2 lines. No examples yet: nothing tests the draft.")
    assert node.solution is None
    said = bench.add_examples([{"name": "Two-Loops", "input": "node(1..2). edge(1,2). edge(2,1).",
                                "expect": {"all": ["cycle(1,2). cycle(2,1)."]}}], reason="a 2-cycle")
    assert said.startswith("1 of 1 written.") and (node.path / "examples" / "two_loops.in.lp").exists()
    assert "The draft on the examples now: All 1 examples pass. Recorded as attempt 1: the solution now." in said
    assert node.solution == GOOD


def test_a_template_input_mapped_to_nothing_is_said(tmp_path):
    from tiger.tools import empty_template_inputs
    node = guess(tmp_path)  # inputs node/1, edge/2
    wrong = ('start(1). __apply_template__("@dumbo/reachable nodes", (reached, seen), (start, __start)).\n'
             'cycle(X,Y) :- edge(X,Y), seen(X).\n')
    [said] = empty_template_inputs(node, wrong)
    assert "reads its start from __start, which nothing defines" in said and "map (start, start)" in said
    right = wrong.replace("(start, __start)", "(start, start)")
    assert empty_template_inputs(node, right) == []
    assert "reads its start from __start" in Workbench(node).write(wrong)


def test_a_template_input_with_another_arity_is_said(tmp_path):
    from tiger.tools import empty_template_inputs
    node = guess(tmp_path)
    program = ('size(2). value(1..2). clue(((1,1),1)).\n'
               '__apply_template__("@dumbo/Latin Square", (clue, clue), (assign, square)).\n'
               'cycle(X,Y) :- edge(X,Y), square((X,Y),1).\n')
    [said] = empty_template_inputs(node, program)
    assert "reads its clue/2 from clue/2, but the program defines clue with arity 1" in said
    assert empty_template_inputs(node, program.replace("clue(((1,1),1))", "clue((1,1),1)")) == []


def test_a_recursion_whose_numbers_grow_without_bound_is_said(tmp_path):
    node = guess(tmp_path)
    said = Workbench(node).write("len(X,0) :- node(X). len(Y,L) :- len(X,M), edge(X,Y), L = M+1.\n"
                                 "cycle(X,Y) :- edge(X,Y).\n")
    assert "Grounding never ends" in said and "L grows" in said
    assert "Grounding never ends" not in Workbench(node).write(
        "len(X,0) :- node(X). len(Y,L) :- len(X,M), edge(X,Y), L = M+1, L < 5.\ncycle(X,Y) :- edge(X,Y).\n")


def test_examples_are_checked_in_parallel(tmp_path, monkeypatch):
    from tiger import checks
    node = guess(tmp_path)
    monkeypatch.setattr(checks, "PARALLEL", 4)
    parallel = checks.check_all(node, code="cycle(X,Y) :- edge(X,Y).\n")
    monkeypatch.setattr(checks, "PARALLEL", 1)
    assert [(o.example, o.status) for o in parallel] == [(o.example, o.status) for o in checks.check_all(
        node, code="cycle(X,Y) :- edge(X,Y).\n")]


def test_parallel_checks_never_run_the_main_program_again(tmp_path):
    import subprocess, sys
    node = guess(tmp_path / "tree")
    script = tmp_path / "main_script.py"  # no __main__ guard: a child that imports it would print again
    script.write_text(f"""print("MAIN", flush=True)
from pathlib import Path
from tiger import checks
from tiger.node import Node
checks.PARALLEL = 4
node = Node(Path({str(node.path)!r}))
for _ in range(15):
    assert all(o.ok for o in checks.check_all(node, code="cycle(X,Y) :- edge(X,Y).\\n")) or True
""")
    out = subprocess.run([sys.executable, str(script)], capture_output=True, text=True, timeout=300)
    assert out.stdout.count("MAIN") == 1, out.stdout + out.stderr


def test_changes_that_never_improve_suggest_decompose(tmp_path):
    from tiger.tools import FLAT
    bench = Workbench(guess(tmp_path))
    said = [bench.write(f"cycle(X,Y) :- edge(X,Y), X < 0, {i} = {i}.\n") for i in range(FLAT + 1)]
    flat = [i for i, s in enumerate(said) if "did no better than the best attempt" in s]
    assert flat == [FLAT] and "decompose with split_program" in said[FLAT]  # the first draft is recorded


def test_a_long_draft_is_refused_while_the_node_may_be_split(tmp_path):
    node = guess(tmp_path)
    long = GOOD + "".join(f"aux{i}(X) :- node(X).\n" for i in range(5))  # 7 rules
    bench = Workbench(node, max_rules=4)
    said = bench.write(long)
    assert said.startswith("Not written: the draft would have 7 rules of its own, more than the 4")
    assert "decompose" in said and bench.draft == ""
    assert bench.write(GOOD).startswith("The draft has 2 lines.")
    assert bench.edit(GOOD.strip(), long.strip()).startswith("Not written")
    calls = GOOD + "".join(f'__apply_template__("@dumbo/reachable nodes", (start, s{i}), (reached, r{i})).\n'
                           for i in range(5))
    assert not bench.write(calls).startswith("Not written")  # template calls do not count
    bench.can_split = False  # too deep, or decomposition off: any length
    assert not bench.write(long).startswith("Not written")
    bench.can_split = True
    shorter = long.replace("aux4(X) :- node(X).\n", "")
    assert bench.write(shorter).startswith("The draft has")  # a long draft may shrink


def test_check_gives_the_results_of_the_draft(tmp_path):
    bench = Workbench(guess(tmp_path))
    assert bench.check() == "The draft is empty: write it first."
    bench.write(GOOD)
    assert bench.check().startswith("All ")


def test_examples_written_for_an_untested_constraint_are_told_whether_they_test_it(tmp_path):
    from tiger.node import init
    node = init(tmp_path / "pick", "Pick", ["node/1"], ["pick/1"])
    (node.path / "examples" / "one.in.lp").write_text("node(1..2).\n")
    (node.path / "examples" / "one.expect.yaml").write_text("contains:\n- pick(1).\n")
    node.write_solution("{ pick(X) } :- node(X).\n:- pick(X), pick(Y), X < Y.\n:- pick(3).\n")
    bench = Workbench(node)
    told = "\n".join(bench.notes())
    assert "#false :- pick(3)." in told and "the other rules imply it" in told and len(bench.untested_told) == 2
    said = bench.add_examples([{"name": "three", "input": "node(3).", "expect": {"rejects": ["pick(3)."]}}], "r")
    assert "Tested now (the solution without it fails an example): `#false :- pick(3).`" in said
    assert "three passes also without it, so no example tests it yet" in said and "A rejects of an output" in said
    said = bench.add_examples([{"name": "two", "input": "node(1..2).", "expect": {"models": 3}}], "r")
    assert "Tested now" in said and "pass also without" not in said and bench.untested_told == []
