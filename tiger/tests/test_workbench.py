"""What the tools say back that keeps a session on course: drafts recorded by tiger, a run loop, an input with no
answer set, a draft with no examples, example names."""

import pytest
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
    wrong = ('start(1). __apply_template__("@dumbo/reachable nodes", (reach, seen), (link, edge), (start, __start)).\n'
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
    assert "Grounding may never end" in said and "L grows" in said
    assert "Grounding may never end" not in Workbench(node).write(
        "len(X,0) :- node(X). len(Y,L) :- len(X,M), edge(X,Y), L = M+1, L < 5.\ncycle(X,Y) :- edge(X,Y).\n")


def test_a_recursion_lint_suspects_is_given_its_whole_time(tmp_path, monkeypatch):
    """The lint's suspicion of an endless recursion is a note, not a verdict: a walk to the edge of a grid carries a
    growing number and still ends, so its examples (and holdout) get their whole time, not a shorter one."""
    from tiger import checks, lint
    node = guess(tmp_path)
    walk = "arm(C,0) :- node(C), not node(C+1). arm(C,L+1) :- node(C), arm(C+1,L).\ncycle(X,Y) :- edge(X,Y).\n"
    assert lint.unbounded_recursion(walk)
    given = []
    real = checks.check
    monkeypatch.setattr(checks, "check", lambda node, e, program, timeout, **kw: given.append(timeout) or real(
        node, e, program, timeout, **kw))
    checks.check_all(node, timeout=30.0, code=walk, fresh=True)
    assert given and set(given) == {30.0}


def test_a_list_given_as_json_text_is_read_as_the_list(tmp_path):
    """Some servers' tool-call parsers pass an array as its JSON text (qwen3.6 on vLLM: the plan's parts); the
    tool reads it as the array, not as no parts at all."""
    import json
    bench = Workbench(guess(tmp_path), plan_first=True)
    parts = [{"name": "cycle", "does": "guess the cycle"}, {"name": "check", "does": "every node on it"}]
    said = bench.call("plan", {"parts": json.dumps(parts), "twice": "[]"})
    assert not said.startswith("Not planned"), said
    assert bench.planned and said.startswith("Planned: one program")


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
    assert flat == [FLAT] and "hand it to a subagent (delegate)" in said[FLAT]  # the first draft is recorded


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


def test_a_question_on_an_example_the_model_wrote_is_not_asked_and_the_human_s_is(tmp_path):
    from tiger import state
    from tiger.node import init
    node = init(tmp_path / "line", "Line", ["cell/2", "clue/3"], [])
    for name in ("mine", "theirs"):
        (node.path / "examples" / f"{name}.in.lp").write_text("cell(1,1).\n")
        (node.path / "examples" / f"{name}.expect.yaml").write_text("sat: true\n")
    state.update(node, lambda s: setattr(s, "model_written", ["mine"]))
    said = Workbench(node).ask("example", "Is the example mine right?", "line 1 has one cell")
    assert said.startswith("Not asked: mine is an example that this node's sessions wrote") and "draft false" in said
    assert not (node.path / "_tiger/question.md").exists()
    assert Workbench(node).ask("example", "Is theirs right?", "x") == "Asked: the node waits for a human."


def test_a_run_of_rules_with_the_draft_that_has_no_answer_set_names_the_draft_s_constraints(tmp_path):
    from tiger.node import init
    node = init(tmp_path / "line", "Line", ["cell/2", "clue/3"], [])
    bench = Workbench(node, draft=":- cell(L,_), not clue(L,_,_).\nstart(L,P) :- cell(L,P).\n")
    said = bench.run("cell(1,1).", ["start"], "first(1) :- cell(1,1).")
    assert said.startswith("No answer set") and "The draft ran too (draft true)" in said
    assert "`#false :- cell(L,_); not clue(L,_,_).`" in said
    assert "draft ran too" not in bench.run("cell(1,1).", ["first"], "first(1) :- cell(1,1).", draft=False)


def test_an_input_the_session_ran_that_tells_an_untested_constraint_apart_is_asked_for_as_an_example(tmp_path):
    # in nono, verify_line_runs put back "every clue has a run" after running a line with a clue and nothing filled,
    # and kept no example of it: the constraint stayed untested
    from tiger.node import init
    node = init(tmp_path / "check", "check", ["line/1", "clue/2", "run/2"], [], "Each clue of a line has a run.")
    node.write_solution(":- run(L,N), not clue(L,N).\n:- clue(L,N), not run(L,N).\n")
    (node.path / "examples").mkdir(exist_ok=True)
    for name, facts, sat in [("ok", "line(1). clue(1,1). run(1,1).", "true"), ("extra", "line(1). run(1,1).", "false"),
                             ("ok2", "line(1). clue(1,2). run(1,2).", "true")]:
        (node.path / "examples" / f"{name}.in.lp").write_text(facts + "\n")
        (node.path / "examples" / f"{name}.expect.yaml").write_text(f"sat: {sat}\n")
    bench = Workbench(Node(node.path))
    assert bench.done(reason="r") == "Done."  # nothing ran: nothing to say
    bench = Workbench(Node(node.path))
    bench.run("line(1). clue(1,1).")  # a clue and no run: rejected by the second constraint only
    said = bench.done(reason="r")
    assert said.startswith("Not done: no example tests these constraints, and an input you ran tells each apart")
    assert "`#false :- clue(L,N); not run(L,N).`: the input you ran `line(1). clue(1,1).`" in said
    assert bench.done(reason="r").startswith("Done.")  # once: the model may know better


def test_a_mapping_of_a_predicate_the_template_lacks_and_an_input_left_unmapped_are_said(tmp_path):
    # in graeco_latin, (size, height) for @dumbo/generate grid (rows/1, cols/1): 30 runs of an empty grid
    from tiger.tools import empty_template_inputs
    node = guess(tmp_path)
    wrong = ('size(2). __apply_template__("@dumbo/generate grid", (size, height), (size, width), (grid, cell)).\n'
             'cycle(X,Y) :- edge(X,Y), cell(X,Y).\n')
    said = empty_template_inputs(node, wrong)
    assert "`@dumbo/generate grid` has no predicate size: its predicates are col/1 (output), cols/1 (input)" in said[0]
    assert [s.split(",")[0] for s in said[1:]] == ["`@dumbo/generate grid` reads cols/1",
                                                   "`@dumbo/generate grid` reads rows/1"]
    right = wrong.replace("(size, height), (size, width)", "(rows, size), (cols, size)")
    assert empty_template_inputs(node, right) == []


def test_the_same_reading_call_made_again_at_once_is_not_run_again(tmp_path):
    # in latin_diagonal, one run made 12 times in a row, the same answer each time
    node = guess(tmp_path)
    bench = Workbench(node)
    bench.call("write", {"program": GOOD})
    first = bench.call("run", {"input": "forced", "show": ["cycle"]})
    assert "answer set" in first
    assert bench.call("run", {"input": "forced", "show": ["cycle"]}).startswith("The same call as your last one")
    assert "answer set" in bench.call("run", {"input": "forced", "show": ["node"]})  # another call: run
    bench.call("edit", {"old_text": GOOD.splitlines()[0], "new_text": GOOD.splitlines()[0]})
    again = bench.call("run", {"input": "forced", "show": ["node"]})  # another call in between: run again
    assert "answer set" in again and not again.startswith("The same call")


def test_run_says_whether_it_shows_every_answer_set(tmp_path):
    # in graeco_latin, "3 answer sets (the first ones)" was read as exactly 3 for two sessions
    from tiger.tools import RUN_MODELS, run_program
    node = guess(tmp_path)
    many = run_program(node, "{ cycle(X,Y) : edge(X,Y) }.", "node(1..2). edge(1,2). edge(2,1).", ["cycle"])
    assert many.startswith(f"{RUN_MODELS + 1}+ answer sets (more than {RUN_MODELS}: the first {RUN_MODELS} shown")
    two = run_program(node, "{ cycle(1,2) }.", "node(1..2).", ["cycle"])
    assert two.startswith("2 answer sets (all of them):")
    alike = run_program(node, "{ h(1..2) } = 1. cycle(1,2).", "node(1..2).", ["cycle"])
    assert "answer set 2: the same as answer set 1 on the predicates shown" in alike


def test_the_same_call_again_and_again_ends_the_session(tmp_path):
    from tiger.tools import LOOP
    node = guess(tmp_path)
    bench = Workbench(node)
    bench.call("write", {"program": GOOD})
    said = [bench.call("read", {}) for _ in range(LOOP + 1)]
    assert said[1].startswith("The same call as your last one") and bench.ended == "loop"
    assert said[-1].startswith(f"The session ends: the same read call {LOOP + 1} times in a row")


def test_the_same_program_written_again_and_again_is_a_loop(tmp_path):
    # in ball_sort, one program that did not run was written 9 times in a row
    from tiger.tools import LOOP
    node = guess(tmp_path)
    bench = Workbench(node)
    wrong = "cycle(X,Y) :- edge(X,Y), not p(Z).\n"
    said = [bench.call("write", {"program": wrong}) for _ in range(LOOP + 2)]
    assert "does not run" in said[0] and "does not run" in said[1]  # the second time it runs again
    assert said[2].startswith("The same call as your last one") and bench.ended == "loop"


def test_arguments_a_tool_does_not_have_are_said_by_its_schema(tmp_path):
    # in centered_door, a subproblem's fields were given to decompose itself, and Python's TypeError came back twice
    bench = Workbench(guess(tmp_path))
    said = bench.call("decompose", {"name": "x", "description": "d", "input": ["node/1"]})
    assert said.startswith("Not done: decompose has no argument description, input, name.")
    assert "fields of each item of subproblems: decompose(subproblems=[{description, input, name, ...}]" in said
    assert bench.call("run", {"inputs": "x"}).startswith("Not done: run has no argument inputs. Its arguments: input")


def test_an_edit_of_comments_alone_made_again_and_again_is_a_loop(tmp_path):
    # in centered_door, the same failing rule kept, with a comment changed under it, 6 times
    from tiger.tools import uncommented
    assert uncommented('a("50%"). % x\n%* b. *%\n\nc :- a( 1 ).') == 'a("50%").\nc :- a( 1 ).'
    bench = Workbench(guess(tmp_path))
    bench.call("write", {"program": "p(X) :- q(X), S = 1 + #sum { Y : r(Y) }.\n% a\n"})
    said = [bench.call("edit", {"old_text": f"% {c}", "new_text": f"% {c}{c}"}) for c in "a"]
    said += [bench.call("edit", {"old_text": "% aa", "new_text": "% try"})]
    assert said[-1].startswith("The same call as your last one")
    assert "`T = #sum { ... }, S = T+1`" in said[0]


def test_the_same_error_after_changes_is_pointed_at_and_ends_the_round(tmp_path):
    # in nono, 20 changes of the aggregates of a rule whose error was a bare `K` before them, `:- row(R), K, ...`
    from tiger.tools import SAME_ERRORS
    bench = Workbench(guess(tmp_path))
    said = [bench.call("write", {"program": f":- p(X), K, #count {{ Y : q(Y) }} > {n}.\n"})
            for n in range(2 * SAME_ERRORS)]
    assert "at column 11: `:- p(X), K` <- here" in said[0] and "`K` alone is no literal" in said[0]
    assert "<system-reminder>" not in said[SAME_ERRORS - 2]
    assert f"The same error, {SAME_ERRORS} changes in a row" in said[SAME_ERRORS - 1]
    assert "The round ends: the same error after 6 changes in a row" in said[-1] and bench.ended == "round"


def test_a_program_never_reads_files(tmp_path):
    from tiger import asp
    secret = tmp_path / "secret.lp"
    secret.write_text("secret(42).\n")
    result = asp.solve(f'#include "{secret}".\na.', 1, 10)
    assert result.status == "ERROR" and "#include" in " ".join(result.messages)
    bench = Workbench(guess(tmp_path))
    said = bench.call("write", {"program": f'#include "{secret}".\n'})
    assert said.startswith("Not made: #include") and "secret" not in bench.draft
    for script in ("def f(): return open('/etc/passwd').read()", "import os", "from os import listdir",
                   "def f(x): return x.__class__", "def f(): return getattr(f, 'x')", "def f(): return eval('1')"):
        said = bench.call("run", {"rules": f"#script (python)\n{script}\n#end.\na."})
        assert said.startswith("Not made: a #script (python) may only compute"), script
    said = bench.call("write", {"program": '__test__("p").\n__input_filename__("/etc/passwd").\n__end_test__.\n'})
    assert said.startswith("Not made: #include")
    block = f'__test__("peek").\n__input_file__("{secret}").\n__expect__(sat).\n__end_test__.\n'
    assert bench.call("edit", {"old_text": "x", "new_text": block}).startswith("Not made")
    from tiger import testblocks
    outcomes = testblocks.run_written(bench.node, "{ cycle(X,Y) : edge(X,Y) }.\n" + block)
    assert [o.status for o in outcomes] == ["error"] and "__input_file__" in outcomes[0].reason
    assert not bench.call("plan", {"parts": [{"name": "a", "does": "no #include here", "defines": [],
                                              "template": "none"}]}).startswith("Not made")


HARMLESS = ("#script (python)\nfrom clingo import Number\ndef twice(x):\n    return Number(x.number * 2)\n#end.\n"
            "d(@twice(X)) :- n(X).\nn(1..3).\n")


def test_a_harmless_script_computes_the_terms_of_rules():
    from tiger import asp
    result = asp.solve(HARMLESS, 1, 10)
    assert result.status == "SAT" and {"d(2)", "d(4)", "d(6)"} <= set(result.models[0].atoms)


def test_a_script_runs_in_a_sandbox_even_past_the_check():
    import clingo
    from tiger import asp
    asp._sandboxed()  # as in each process that solves: the check is not asked here
    for script in ("x = open('/etc/hostname').read()", "import os\nx = os.listdir('/')",
                   "x = __import__('os').listdir('/')", "x = getattr(len, '__self__')"):
        with pytest.raises(RuntimeError):
            clingo.Control(logger=lambda code, message: None).add("base", [], f"#script (python)\n{script}\n#end.\n")
    ctl = clingo.Control(logger=lambda code, message: None)
    ctl.add("base", [], HARMLESS)
    ctl.ground([("base", [])])
    assert {"d(2)", "d(4)", "d(6)"} <= {str(a.symbol) for a in ctl.symbolic_atoms}


def test_no_script_runs_in_tigers_own_process(tmp_path, monkeypatch):
    from tiger import asp, lint
    flag = tmp_path / "ran"
    script = f"#script (python)\nopen({str(flag)!r}, 'w').write('x')\n#end.\n"
    monkeypatch.setattr(asp, "unsafe_scripts", lambda text: [])
    with pytest.raises(ValueError):
        asp.parse_atoms(script + "a.")
    from tiger.node import Node
    (tmp_path / "problem.md").write_text("---\ninputs: [n/1]\noutputs: [a/0]\n---\nx\n")
    lint.lint(Node(tmp_path), "a.\n% " + script.replace("\n", "\n% ") + "a :- b.\n")
    assert not flag.exists()


IMPURE = '''#script (python)
from clingo import Number
seen = []
def add(a):
    seen.append(a.number)
    return Number(0)
def total():
    return Number(sum(seen))
#end.
item(1..3). added(X) :- item(X), @add(X) = 0.
sum(S) :- added(_), S = @total().
'''
PURE = '''#script (python)
from clingo import Number
from math import gcd
SCALE = 2
def g(a, b):
    pair = [a.number, b.number]
    pair.append(SCALE)
    return Number(gcd(pair[0], pair[1]) * pair[2])
#end.
p(@g(4,6)).
'''


def test_a_script_whose_functions_keep_state_between_calls_is_refused(tmp_path):
    from tiger import script_rule
    """A full3r4 centered_door filled a list through @add(...) = 0 and solved the problem in @cable(): an
    @-function makes a term from its arguments, nothing kept between calls."""
    from tiger import asp
    said = asp.outside_said(IMPURE)
    assert said.startswith(script_rule.IMPURE_SAID) and "`seen = []` at the top of the script" in said
    assert asp.outside_said(PURE) is None and asp.solve(PURE, 1, 10).models[0].atoms == ["p(4)"]
    for impure in ("def f(a, cache=[]):\n    return a", "def f(a):\n    global N\n    return a",
                   "import math\ndef f(a):\n    math.x = a\n    return a"):
        assert asp.impure_scripts(f"#script (python)\n{impure}\n#end.\n"), impure
    bench = Workbench(guess(tmp_path))
    assert bench.call("write", {"program": IMPURE}).startswith("Not made: an @f(...) function")
