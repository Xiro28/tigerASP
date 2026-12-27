"""A node with no program is planned before its first draft (plan: its parts, the logic needed twice, a split), and
the examples the model writes stay small."""

from tiger import examples as ex
from tiger.tests.test_session import GOOD
from tiger.tests.test_workbench import guess
from tiger.tools import Workbench, todo_items


def test_write_is_refused_until_the_node_is_planned(tmp_path):
    node = guess(tmp_path)
    bench = Workbench(node, plan_first=True)
    assert "plan" in [d["function"]["name"] for d in bench.offered()]
    assert bench.write(GOOD).startswith("Not written: this node has no program yet: plan it first")
    said = bench.plan(parts=[{"name": "guess", "does": "choose the edges"}, {"name": "cycle", "does": "check it"}],
                      twice=["a line reads as its clue: rows, and columns transposed"], split=False, reason="short")
    assert said.startswith("Planned: one program") and "__template__" in said
    assert [i["text"].split(":")[0] for i in todo_items(node)] == ["guess", "cycle", "written once, applied per use"]
    assert "plan" not in [d["function"]["name"] for d in bench.offered()]
    assert bench.write(GOOD).startswith("The draft has")


def test_a_plan_that_splits_asks_for_decompose_before_writing(tmp_path):
    bench = Workbench(guess(tmp_path), plan_first=True)
    said = bench.plan(parts=[{"name": "a", "does": "x"}, {"name": "b", "does": "y"}], twice=[], split=True)
    assert said.startswith("Planned: a split. Call decompose now")
    assert bench.write(GOOD).startswith("Not written: the plan splits this node: call decompose")
    assert {"plan", "decompose"} <= {d["function"]["name"] for d in bench.offered()}  # plan again, or split
    assert bench.plan(parts=[{"name": "a", "does": "x"}], twice=[], split=False).startswith("Planned: one program")
    assert bench.write(GOOD).startswith("The draft has")


def test_a_node_with_a_program_is_not_planned(tmp_path):
    bench = Workbench(guess(tmp_path))
    assert "plan" not in [d["function"]["name"] for d in bench.offered()]
    assert bench.plan(parts=[{"name": "a", "does": "x"}], twice=[]).startswith("Not planned: this node has a program")


def test_big_examples_of_the_model_are_left_out(tmp_path):
    node = guess(tmp_path, examples=False)
    big = {"name": "big", "input": " ".join(f"node({i})." for i in range(1, 20)), "expect": {"sat": True}}
    many = {"name": "many", "input": "node(1..2).", "expect": {"models": 9}}
    small = {"name": "small", "input": "node(1..2). edge(1,2). edge(2,1).",
             "expect": {"all": ["cycle(1,2). cycle(2,1)."]}}
    assert [s.split(":")[0] for s in ex.too_big([big, many, small])] == ["example big", "example many"]
    said = Workbench(node).add_examples([big, many, small], reason="sizes")
    assert said.startswith("1 of 3 written.") and "19 input facts (at most 15)" in said
    assert "9 answer sets (at most 4)" in said
    assert sorted(p.name for p in (node.path / "examples").iterdir()) == ["small.expect.yaml", "small.in.lp"]


def test_logic_needed_twice_is_pushed_to_a_subproblem_when_the_node_stalls(tmp_path):
    import asyncio
    from tiger import checks, state
    node = guess(tmp_path)
    bench = Workbench(node, plan_first=True)
    bench.plan(parts=[{"name": "a", "does": "x"}], twice=["a line reads as its clue: rows and columns"], split=False)
    assert state.load(node).twice == ["a line reads as its clue: rows and columns"]
    bench.write(GOOD)
    outcomes = checks.check_all(node, code=bench.draft)
    bench.flat = 5
    assert "Split it now: decompose" in bench._flat(outcomes) and "a line reads as its clue" in bench._flat(outcomes)
    bench.stuck = 10  # changes that did not run count too
    assert "split it now: decompose" in bench._stuck() and "a line reads as its clue" in bench._stuck()

    async def never(child, note, alone=True):
        raise AssertionError("no block is delegated: the round asks to split instead")
    bench.run_child, bench.ended = never, "round"
    assert asyncio.run(bench.auto_delegate()) == ""


def test_changes_that_do_not_run_count_towards_a_stall(tmp_path):
    from tiger.tools import STUCK
    bench = Workbench(guess(tmp_path))
    said = [bench.write(f"cycle(X,Y) :- edge(X,Y), {i}") for i in range(STUCK)]  # each a syntax error
    assert all("It does not run" in s for s in said)
    assert bench.stuck == STUCK and "did no better than the best attempt (some did not even run)" in said[-1]


def test_a_check_on_the_drafts_own_helpers_is_not_delegated(tmp_path):
    from tiger import delegate
    node = guess(tmp_path)  # inputs node/1, edge/2; output cycle/2
    check = ":- node(X), not seen(X).\n"
    draft = "{ cycle(X,Y) : edge(X,Y) }.\nseen(Y) :- cycle(X,Y).\n\n" + check
    block, problems = delegate.interface(node, draft, check)
    assert block is None and "only checks seen/1, which other rules of the draft derive" in problems[0]
    block, _ = delegate.interface(node, draft, "seen(Y) :- cycle(X,Y).\n\n" + check)  # with the rules it reads
    assert block is not None and block.inputs == ["cycle/2", "node/1"]


def test_a_draft_with_its_own_template_is_not_pushed_to_split(tmp_path):
    from tiger import state
    node = guess(tmp_path)
    bench = Workbench(node, plan_first=True)
    bench.plan(parts=[{"name": "a", "does": "x"}], twice=[{"logic": "all different", "uses": "rows, columns"}])
    assert state.load(node).twice == ["logic: all different; uses: rows, columns"]
    bench.write(GOOD)
    assert bench._twice_unsplit()
    bench.write('__template__("t").\n  ok(X) :- node(X).\n__end__.\n__apply_template__("t").\n' + GOOD)
    assert not bench._twice_unsplit()


def test_a_problem_of_a_known_kind_is_matched_clearly_or_not_at_all(monkeypatch):
    from tiger import semantic, skills
    kinds = [s for s in skills.available().values() if s.kind]
    assert {"planning"} <= {s.name for s in kinds} and all(s.topics for s in kinds)
    first = kinds.index(next(s for s in kinds if s.name == "planning"))
    scores = [0.5] * len(kinds)
    monkeypatch.setattr(semantic, "rank", lambda q, texts, **kw: scores)
    scores[first] = 0.62
    assert skills.kind_of("a text").name == "planning"
    scores[(first + 1) % len(kinds)] = 0.615  # another kind as close (within KIND_MARGIN): neither
    assert skills.kind_of("a text") is None
    monkeypatch.setattr(semantic, "rank", lambda q, texts, **kw: None)  # no semantic search: no kind
    assert skills.kind_of("a text") is None


def test_a_plan_naming_no_template_for_a_problem_of_a_known_kind_is_refused_once(tmp_path, monkeypatch):
    from tiger import skills
    monkeypatch.setattr(skills, "kind_of", lambda text: skills.available()["planning"])
    bench = Workbench(guess(tmp_path), plan_first=True)
    parts = [{"name": "moves", "does": "one move per step", "template": "none"}]
    said = bench.plan(parts=parts, twice=[])
    assert said.startswith("Not planned yet") and "@dumbo/inertia" in said and "The skill planning" in said
    assert "planning" in bench.skills_given and not bench.planned
    assert bench.plan(parts=parts, twice=[], reason="mine").startswith("Planned: one program")  # kept: once only


def test_a_plan_naming_a_template_goes_on_and_steps_see_their_kinds_templates_first(tmp_path, monkeypatch):
    from tiger import skills
    from tiger.tools import _step
    monkeypatch.setattr(skills, "kind_of", lambda text: skills.available()["planning"])
    bench = Workbench(guess(tmp_path), plan_first=True)
    assert bench.plan(parts=[{"name": "moves", "does": "one move per step", "template": "@dumbo/one action per step"},
                             {"name": "goal", "does": "every thing at its place at the end", "template": "none"}],
                      twice=[]).startswith("Planned: one program")
    bench.steps, bench.step = [_step({"name": "goal", "does": "the goal holds at the last time step"})], 0
    brief = bench._step_brief()
    assert "of the templates for problems of this kind (planning)" in brief and "@dumbo/goal at horizon" in brief
