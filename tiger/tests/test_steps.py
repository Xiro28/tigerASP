"""A plan of STEPWISE or more parts, written one step at a time in the same session: tiger opens each step with its
template's interface, shows what the step's predicates derive while the program is partial, and checks the step
before opening the next."""

import shutil
from pathlib import Path

import pytest

from tiger.node import Node
from tiger.tools import Workbench

DEMO = Path(__file__).parent.parent / "demo" / "hamiltonian"
CHOOSE = "{ cycle(X,Y) : edge(X,Y) } = 1 :- node(X).\n:- node(Y), #count { X : cycle(X,Y) } != 1.\n"
FIRST = "first(X) :- X = #min { Y : node(Y) }.\n"
REACH = ('__apply_template__("@dumbo/reachable nodes", (start, first), (link, cycle), (reach, reached)).\n'
         ":- node(X), not reached(X).\n")
def as_template(name: str, inputs: str, outputs: str, rules: str) -> str:
    declare = [("input", i) for i in inputs.split()] + [("output", o) for o in outputs.split()]
    return (f'__template__("{name}").\n' + "".join(f'    __{role}__("{p.split("/")[0]}", {p.split("/")[1]}, "x").\n'
                                                     for role, p in declare) + rules + f'__end__.\n'
            f'__apply_template__("{name}").\n')


CHOOSE_T = as_template("choose edges", "node/1 edge/2", "cycle/2", CHOOSE)
FIRST_T = as_template("first node", "node/1", "first/1", FIRST)
PARTS = [{"name": "choose edges", "does": "one edge out and one in per node", "defines": ["cycle/2"],
          "template": "none"},
         {"name": "first node", "does": "the smallest node", "defines": ["first/1"], "template": "none"},
         {"name": "connected", "does": "every node reached from the first", "defines": ["reached/1"],
          "template": "@dumbo/reachable nodes"}]


@pytest.fixture
def bench(tmp_path) -> Workbench:
    shutil.copytree(DEMO, tmp_path / "h", ignore=shutil.ignore_patterns("attempts*", "conversations", "sub",
                                                                         "solution.lp"))
    return Workbench(Node(tmp_path / "h"), plan_first=True)


def names(bench: Workbench) -> list[str]:
    return [t["function"]["name"] for t in bench.offered()]


def test_a_plan_of_three_parts_is_written_one_step_at_a_time(bench):
    said = bench.plan(PARTS, [], False, "a guess, a start, a check")
    assert "written in 3 steps, one at a time" in said and "Step 1 of 3: choose edges" in said
    assert "It defines: cycle/2." in said and "next_step" in names(bench)
    assert '__template__("choose edges").' in said and '__output__(cycle, 2, ' in said  # the step as a template
    said = bench.write(CHOOSE_T)
    assert "not complete before the last step" in said and "- cycle/2: cycle(1,2). cycle(2,3). cycle(3,1)." in said
    assert bench.flat == 0  # a partial program failing the examples is no stall
    said = bench.next_step("one in, one out")
    assert said.startswith("Step 1 done.") and "Step 2 of 3: first node" in said
    bench.edit(CHOOSE_T, CHOOSE_T + FIRST_T)
    said = bench.next_step("the smallest")
    assert "Step 3 of 3: connected" in said and '__apply_template__("@dumbo/reachable nodes"' in said  # its interface
    assert "This is the last step" in said
    said = bench.edit(FIRST_T, FIRST_T + REACH)  # the whole program passes: the last step closes with it
    assert "All 3 examples pass. All 3 steps are written: the last one (connected) is closed" in said
    assert "next_step" not in names(bench) and bench.next_step("again").startswith("No step is open")
    assert [i["status"] for i in __import__("yaml").safe_load(
        (bench.node.path / "_tiger/.trace/conversations/todo.yaml").read_text())] == ["done"] * 3


def test_a_step_is_checked_before_the_next_one_opens(bench):
    bench.plan(PARTS, [], False, "r")
    assert "the draft is empty" in bench.next_step("nothing yet")
    bench.write("{ chosen(X,Y) : edge(X,Y) }.\n")  # not cycle/2, which the step defines
    said = bench.next_step("guessed")
    assert said.startswith("Not done yet") and "cycle/2, which the step defines, has no atom" in said
    assert "the step is not a template of the program" in said
    assert bench.next_step("I meant it").startswith("Step 1 done.")  # refused once: a second call goes on
    bench.edit("{ chosen(X,Y) : edge(X,Y) }.\n", CHOOSE + FIRST_T.replace('__apply_template__("first node").\n', ""))
    said = bench.next_step("first")
    assert 'the template "first node" is defined and never applied' in said
    bench.edit("__end__.\n", '__end__.\n__apply_template__("first node").\n')
    assert bench.next_step("first").startswith("Step 2 done.")
    bench.edit(FIRST, FIRST + "reached(X) :- first(X).\nreached(Y) :- reached(X), cycle(X,Y).\n")
    said = bench.next_step("my own")
    assert "planned @dumbo/reachable nodes, and the draft does not apply it" in said


def test_a_step_whose_rules_reject_everything_says_so(bench):
    bench.plan(PARTS, [], False, "r")
    said = bench.write(CHOOSE + ":- cycle(1,2).\n:- cycle(1,3).\n")
    assert "no answer set: the rules so far reject every answer there" in said
    assert "Without any one of these constraints of the draft there is an answer set" in said, said
    assert ":- cycle(1,2)." in said or "#false :- cycle(1,2)." in said  # the culprits named, as run names them


def test_a_short_plan_or_stepwise_off_is_written_whole(bench, monkeypatch):
    said = bench.plan(PARTS[:2], [], False, "r")
    assert "Write the draft now." in said and "next_step" not in names(bench)
    monkeypatch.setenv("TIGER_STEPWISE", "0")
    other = Workbench(bench.node, plan_first=True)
    assert "steps" not in other.plan(PARTS, [], False, "r").split(".")[0]
    assert "next_step" not in names(other)


def test_changes_that_leave_what_a_step_derives_as_it_was_are_a_stall(bench, monkeypatch):
    from tiger import tools
    monkeypatch.setenv("TIGER_ROUND", "0")
    bench.plan(PARTS, [], False, "r")
    bench.write(CHOOSE)
    said = ""
    for i in range(tools.FLAT):
        said = bench.edit(CHOOSE if i % 2 == 0 else CHOOSE + "% same\n", CHOOSE + "% same\n" if i % 2 == 0 else CHOOSE)
    assert bench.flat == tools.FLAT and "left what step 1 (choose edges) derives as it was" in said
    other = CHOOSE + ":- cycle(1,2).\n"  # on the triangle: no answer set, something else
    bench.write(other)
    assert bench.flat == 0
    monkeypatch.setenv("TIGER_ROUND", "3")
    for i in range(3):
        said = bench.edit(other + ("% x\n" if i % 2 else ""), other + ("" if i % 2 else "% x\n"))
    assert bench.ended == "round" and "left what step 1 derives as it was" in bench.ending



def test_a_step_predicate_with_another_arity_than_planned_is_shown_and_counts(bench):
    parts = [dict(PARTS[0], defines=["cycle/3"]), *PARTS[1:]]  # planned with an arity the draft does not use
    bench.plan(parts, [], False, "r")
    said = bench.write(CHOOSE_T)
    assert "- cycle/3 (the draft defines cycle/2, not /3 as planned): cycle(1,2)." in said
    assert bench.next_step("one in, one out").startswith("Step 1 done.")  # no doubt: it is defined


def test_a_template_of_the_program_shares_only_what_it_declares(bench):
    from tiger import checks, lint, templates
    own = ('__template__("choose edges").\n    __input__(node, 1, "x").\n    __input__(edge, 2, "x").\n'
           '    __output__(cycle, 2, "x").\n'
           "    { pick(X,Y) : edge(X,Y) } = 1 :- node(X).\n    cycle(X,Y) :- pick(X,Y).\n"
           "    :- node(Y), #count { X : cycle(X,Y) } != 1.\n__end__.\n"
           '__apply_template__("choose edges").\n' + FIRST + REACH)
    assert "__pick(X,Y)" in templates.localized(own)  # a helper: its own
    assert [o.status for o in checks.check_all(bench.node, code=own)] == ["pass"] * 3
    assert not templates.undeclared_reads(own)
    reads = own.replace('    __input__(edge, 2, "x").\n', "")  # edge/2 read, not declared: its own, so empty
    assert templates.undeclared_reads(reads) == [("choose edges", ("edge", 2))]
    said = [i.text for i in lint.lint(bench.node, reads)]
    assert any('the template "choose edges" reads edge/2 without declaring it' in m for m in said)
    plain = own.replace('    __input__(node, 1, "x").\n    __input__(edge, 2, "x").\n    __output__(cycle, 2, "x").\n', "")
    assert templates.localized(plain) == plain  # no interface declared: dumbo-asp's sharing, as it is


def test_the_same_check_is_not_run_twice(bench, monkeypatch):
    from tiger import checks
    code = CHOOSE + FIRST + REACH
    runs = []
    real = checks.check
    monkeypatch.setattr(checks, "check", lambda *a, **k: runs.append(1) or real(*a, **k))
    first = checks.check_all(bench.node, code=code)
    assert len(runs) == 3 and checks.check_all(bench.node, code=code) == first and len(runs) == 3
    e = bench.node.examples[0]
    e.input.write_text(e.input.read_text() + "\n% changed\n")  # an example changed: run again
    checks.check_all(bench.node, code=code)
    assert len(runs) == 6
    found = checks.check_all(bench.node, code=code + ":- node(X).\n", until_failure=True)
    assert not found[-1].ok and all(o.ok for o in found[:-1]) and len(found) < 3  # it stops at the first failure


def test_the_holdout_runs_ahead_and_is_kept_with_the_attempt(bench, monkeypatch):
    import json
    from tiger import attempts, checks
    if not bench.node.holdout:
        pytest.skip("no holdout")
    code = CHOOSE + FIRST + REACH
    (bench.node.path / "solution.lp").write_text(code)
    attempts.sync(bench.node)
    checks.holdout_ahead(bench.node, code)
    first = checks.check_all(bench.node, holdout=True)  # waits for the one ahead, or runs it
    kept = list(bench.node.path.rglob(checks.HOLDOUT_KEPT))
    assert kept and set(json.loads(kept[0].read_text()).popitem()[1][0]) == {"example", "status", "seconds"}
    checks.forget_checks()
    runs = []
    monkeypatch.setattr(checks, "check", lambda *a, **k: runs.append(1))
    assert [o.status for o in checks.check_all(bench.node, holdout=True)] == [o.status for o in first] and not runs


def test_the_plan_is_kept_and_a_later_session_goes_on_from_the_step_reached(bench):
    from tiger import state
    bench.plan(PARTS, ["a line"], False, "a guess, a start, a check")
    kept = state.load(bench.node).plan
    assert kept["stepwise"] and kept["step"] == 0 and kept["reason"] == "a guess, a start, a check"
    assert [p["name"] for p in kept["parts"]] == ["choose edges", "first node", "connected"]
    bench.write(CHOOSE_T)
    bench.next_step("one in, one out")
    assert state.load(bench.node).plan["step"] == 1
    later = Workbench(bench.node, draft=CHOOSE_T)  # a new session (a round, a new tiger solve, --resume)
    assert later.restore_plan() and later.stepping and later.step == 1 and later.restored
    assert "Step 2 of 3: first node" in later._step_brief()
    later.set_aside_plan("round 2: another encoding")
    assert state.load(bench.node).plan["set_aside"] == "round 2: another encoding" and not later.stepping
    assert not any(i["text"].startswith("step ") for i in __import__("tiger.tools").tools.todo_items(bench.node))
    assert not Workbench(bench.node, draft=CHOOSE_T).restore_plan()  # set aside: never gone on with


def test_tiger_ticks_the_parts_of_a_plan_written_whole(bench, monkeypatch):
    from tiger.tools import todo_items
    monkeypatch.setenv("TIGER_STEPWISE", "0")
    bench.plan(PARTS, [], False, "a guess, a start, a check")
    bench.todo(todo_items(bench.node) + [{"text": "mine", "status": "pending"}])
    status = lambda: [i["status"] for i in todo_items(bench.node)]  # noqa: E731
    assert status() == ["pending"] * 4
    bench.write(CHOOSE + FIRST + ":- node(X), not reached(X).\nreached(X) :- first(X).\n"
                "reached(Y) :- reached(X), cycle(X,Y).\n")  # passes, but the template planned is not applied
    assert status() == ["pending"] * 4
    bench.write(CHOOSE + FIRST + REACH)  # passes, and applies the template of the third part
    assert status() == ["pending", "pending", "done", "pending"]
    bench.ended = ""
    bench._plan_todo(passing=False, ended=True)  # done: every part of the plan, not the item of the human's
    assert status() == ["done", "done", "done", "pending"]


def test_the_holdout_is_kept_with_a_timeout_too_and_a_score_checks_it_again(bench, monkeypatch):
    from tiger import attempts, checks
    if not bench.node.holdout:
        pytest.skip("no holdout")
    code = CHOOSE + FIRST + REACH
    (bench.node.path / "solution.lp").write_text(code)
    attempts.sync(bench.node)
    runs = []

    def timing_out(node, example, program=None, timeout=None, diagnose=True):
        runs.append(example.name)
        return checks.Outcome(example.name, checks.TIMEOUT, "no answer", seconds=1.0)
    monkeypatch.setattr(checks, "check", timing_out)
    checks.forget_checks()
    assert all(o.status == checks.TIMEOUT for o in checks.check_all(bench.node, holdout=True))
    checks.forget_checks()  # a later run of tiger: the end of a session, tiger status
    ran = len(runs)
    assert all(o.status == checks.TIMEOUT for o in checks.check_all(bench.node, holdout=True)) and len(runs) == ran
    checks.forget_checks()
    checks.check_all(bench.node, holdout=True, fresh=True)  # a score: the timeouts checked again
    assert len(runs) == 2 * ran


def test_an_incremental_draft_with_no_goal_yet_is_seen_at_a_few_steps(bench):
    parts = [{"name": "moves", "does": "one move per step", "defines": ["do/2"],
              "template": "@dumbo/incremental one action per step"},
             {"name": "effects", "does": "what a move changes", "defines": ["holds/2"], "template": "none"},
             {"name": "goal", "does": "the goal at the end", "defines": [], "template": "@dumbo/incremental goal"}]
    bench.plan(parts, [], False, "incremental")
    said = bench.write('act(a). act(b).\n'
                       '__apply_template__("@dumbo/incremental one action per step", (action, act), (occurs, do)).\n')
    assert "at 2 steps (incremental" in said and ("do(a,1)" in said or "do(b,1)" in said)
    assert "has no atom" not in bench.next_step("the moves")
