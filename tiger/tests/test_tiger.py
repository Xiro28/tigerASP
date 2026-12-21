import re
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
    assert tree.children[1].template_name == "@tiger/guess"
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
    tree.write_solution('__apply_template__("@tiger/guess").\n')  # the connectivity check left out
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
    assert part.template_name == "@tiger/part" and deep.template_name == "@tiger/part/deep"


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


def test_a_result_cut_short_is_written_again(tree):
    from tiger import attempts
    guess = Node(tree.path / "sub" / "guess")
    first = attempts.sync(guess)
    (first.path / "result.json").write_text("")  # a write cut short (Ctrl-C), before results were written aside
    assert first.outcomes == [] and attempts.sync(guess).passed == 2
    assert len(first.outcomes) == 2 and not list(first.path.glob(".result.json.*"))


def test_a_worse_attempt_does_not_replace_the_solution(tree):
    from tiger import attempts
    good = tree.solution
    attempts.sync(tree)
    worse = attempts.record(tree, '__apply_template__("@tiger/guess").\n#show cycle/2.\n', "refine",
                            reason="no connectivity", conversation="_tiger/.trace/conversations/001-refine.json")
    assert (worse.number, worse.passed) == (2, 1) and "from" not in worse.info
    assert tree.solution == good and attempts.current(tree).number == 1
    assert worse.info["conversation"] == "_tiger/.trace/conversations/001-refine.json"
    assert "not kept as the solution" in tree.attempts and "- square: fail" in tree.attempts
    assert [o.status for o in worse.outcomes].count("fail") == 2

    same = attempts.record(tree, good + "% the same, again\n", "refine")
    assert tree.solution.endswith("% the same, again\n")  # as good as the best: the latest wins
    attempts.restore(tree, 2)
    assert attempts.current(tree).number == 2 and same.number == 3


def test_hand_edit_after_attempts_is_recorded(tree):
    from tiger import attempts
    attempts.sync(tree)
    tree.write_solution('__apply_template__("@tiger/guess").\n')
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
    assert first == second and re.search(r"__reached_tiger_\d+\(X\)", first)  # local names: the node's prefix
    assert templates.prefix(Node(tree.path / "sub" / "guess")) == "tiger_guess"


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


@pytest.mark.parametrize("program, status, costs", [
    ("{ a }. :~ a. [1]", "SAT", [[0]]),  # optN: the optimal one, proven
    ("a. :- a.", "UNSAT", []),
    ("a(.", "ERROR", []),
])
def test_what_the_child_process_sends(program, status, costs):
    """The function each clingo child runs, here in this process (coverage does not follow the children)."""
    import multiprocessing
    receive, send = multiprocessing.Pipe(duplex=False)
    asp._child(program, ["0", "--opt-mode=optN"], send)
    result = receive.recv()
    if status != "ERROR":  # first, that grounding ended (and how long it took)
        assert result[0] == asp.GROUNDED and result[1] >= 0
        result = receive.recv()
    while isinstance(result, tuple) and result[0] == asp.FOUND:  # an answer set of an optimization, as found
        result = receive.recv()
    assert result.status == status
    assert [m.cost for m in result.models if m.proven] == costs
    if status == "ERROR":
        assert "syntax error" in result.error


def test_mutants_edge_cases(tmp_path):
    from tiger import mutants
    n = init(tmp_path / "n", "N", ["p/1"], ["a/1"])
    assert mutants.untested(n) == []  # no solution
    n.write_solution("{ a(1) }.\n#minimize { X : a(X) }.\n:- not a(1).\n")
    (n.path / "examples" / "e.in.lp").write_text("p(1).\n")
    (n.path / "examples" / "e.expect.yaml").write_text("contains: \"a(2).\"\n")
    assert mutants.untested(n) == []  # it does not pass: nothing to say
    (n.path / "examples" / "e.expect.yaml").write_text("all: [\"a(1).\"]\n")
    # a(1) is forced anyway: the cost does not matter (the constraint does: without it, the optimum is no a(1))
    assert mutants.untested(n) == [":~ a(X). [X@0]"]  # the #minimize, as clingo prints it
    n.write_solution('__apply_template__("@tiger/nothing").\n')
    assert mutants._key(n, n.solution)  # an expansion that fails still has a key


def test_template_edge_cases(tree, tmp_path):
    guess = Node(tree.path / "sub" / "guess")
    guess.write_solution(guess.solution + "ok :- node(1).\n:- not ok.\n")  # a helper of arity 0
    assert "__ok :- node(1)." in templates.template_of(guess)
    assert templates._doc("no documentation here") == ""
    bare = init(tmp_path / "bare", "Bare", [], [])
    with pytest.raises(ValueError, match="has no solution.lp: it cannot be a template"):
        templates.template_of(bare)
    with pytest.raises(ValueError, match="has no solution"):
        templates.expand(bare)


def test_templates_applying_each_other(tmp_path):
    root = init(tmp_path / "r", "R", [], [])
    a = init(root.path / "sub" / "a", "A", [], [])
    b = init(root.path / "sub" / "b", "B", [], [])
    a.write_solution('__apply_template__("@tiger/b").\n')
    b.write_solution('__apply_template__("@tiger/a").\n')
    root.write_solution('__apply_template__("@tiger/a").\n')
    with pytest.raises(ValueError, match="templates applying each other: @tiger/a -> @tiger/b -> @tiger/a"):
        templates.expand(root)


def test_node_basics(tmp_path):
    folder = tmp_path / "plain"
    folder.mkdir()
    (folder / "problem.md").write_text("No front matter and no heading.\n")
    n = Node(folder)
    assert n.meta == {} and n.title == "plain" and repr(n) == f"Node({folder})"
    assert n == Node(folder) and len({n, Node(folder)}) == 1


def test_attempt_numbers_never_collide(tree, monkeypatch):
    from tiger import attempts
    first = attempts.record(tree, tree.solution, "manual")
    monkeypatch.setattr(attempts, "all_of", lambda node: [])  # as if another tiger made 001 meanwhile
    assert attempts.record(tree, tree.solution, "manual").number == first.number + 1
    (first.path / "result.json").unlink()
    assert attempts.Attempt(first.path).outcomes == []


def test_the_best_attempt_is_shown_when_it_is_not_the_solution(tree):
    from tiger import attempts, context
    good = tree.solution
    attempts.record(tree, good, "manual")
    tree.write_solution("#show cycle/2.\n")  # a hand-written, worse solution
    attempts.sync(tree)
    assert "The best attempt so far is 1 (3/3)" in context.describe(tree)


def test_predicates_in_comparisons_are_collected():
    from dumbo_asp.primitives.programs import SymbolicProgram
    [rule] = SymbolicProgram.parse(":- p(X), X = f(1).")
    assert {(p.name, p.arity) for p in rule.predicates} >= {("p", 1)}


def test_the_predicate_of_an_atom():
    assert asp.predicate("move(1,u,2)") == ("move", 3) and asp.predicate("done") == ("done", 0)
    assert asp.predicate("42") == ("", -1)


def hide(root: Node, *patterns: str) -> Node:
    """The root, read again, with these templates hidden."""
    text = re.sub(r"^hide_templates:.*\n", "", (root.path / "problem.md").read_text(), flags=re.M)  # the demo's own
    (root.path / "problem.md").write_text(text.replace("---\n", f"---\nhide_templates: {list(patterns)}\n", 1))
    return Node(root.path)


def test_hidden_templates_cannot_be_applied(tree, monkeypatch):
    from tiger import context, lint
    connected = Node(tree.path / "sub" / "connected")
    assert "@dumbo/reachable nodes" in context.catalogue(tree)
    tree = hide(tree, "@dumbo/reachable*")
    assert "@dumbo/reachable nodes" not in context.catalogue(tree) + context.catalogue(connected)
    with pytest.raises(ValueError, match='the template "@dumbo/reachable nodes", which is hidden in this tree'):
        templates.expand(connected)
    with pytest.raises(ValueError, match='@tiger/connected applies the template "@dumbo/reachable nodes"'):
        templates.expand(tree)  # through a subproblem
    assert "which is hidden" in " ".join(i.text for i in lint.lint(connected) if i.level == lint.ERROR)
    assert [o.status for o in checks.check_all(connected)] == [checks.ERROR, checks.ERROR]


def test_hidden_templates_from_the_environment(tree, monkeypatch):
    monkeypatch.setenv("TIGER_HIDE_TEMPLATES", "lib/*, @dumbo/reachable nodes")
    assert templates.hidden_patterns(tree)[-2:] == ["lib/*", "@dumbo/reachable nodes"]
    assert templates.is_hidden(Node(tree.path / "sub" / "guess"), "@dumbo/reachable nodes")
    assert not templates.is_hidden(tree, "@dumbo/symmetric closure")


def test_dumbo_utilities_are_hidden_by_default(tree):
    assert templates.is_hidden(tree, "@dumbo/exact copy (arity 1)")
    assert templates.is_hidden(tree, "@dumbo/collect argument 2 of 3")
    assert not templates.is_hidden(tree, "@dumbo/transitive closure")


def test_hidden_templates_are_linted(tree):
    from tiger import lint
    tree = hide(tree, "@dumbo/reachable*", "@dumbo/no such thing")
    found = {i.text for i in lint.lint(tree)}
    assert "hide_templates: '@dumbo/no such thing' matches no template (tiger templates lists them)" in found
    (tree.path / "problem.md").write_text((tree.path / "problem.md").read_text().replace(
        "hide_templates: ['@dumbo/reachable*', '@dumbo/no such thing']", "hide_templates: 3"))
    assert any("hide_templates: expected a list" in i.text for i in lint.lint(Node(tree.path)) if i.level == lint.ERROR)


def test_solving_from_a_program_with_no_file():
    """python - (or an interactive session, a notebook): the main program has no file for the children to import."""
    import subprocess
    import sys
    code = "from tiger import asp\nprint(asp.solve('a. b :- a.').status)\n"
    done = subprocess.run([sys.executable, "-"], input=code, capture_output=True, text=True, timeout=60)
    assert done.stdout.strip() == "SAT", done.stderr[-500:]


def test_a_script_without_a_main_guard_runs_once(tmp_path):
    """The clingo children must not run the caller's script again (no `if __name__ == "__main__"` in it)."""
    import subprocess
    import sys
    log = tmp_path / "runs.log"
    script = tmp_path / "script.py"
    script.write_text(f"from tiger import asp\nopen({str(log)!r}, 'a').write('run\\n')\n"
                      "print([asp.solve('a. b :- a.').status for _ in range(3)])\n")
    done = subprocess.run([sys.executable, str(script)], capture_output=True, text=True, timeout=120)
    assert done.stdout.strip() == "['SAT', 'SAT', 'SAT']", done.stderr[-500:]
    assert log.read_text() == "run\n"


def test_an_expectation_says_its_count():
    from tiger.context import _meaning
    assert _meaning('all:\n  - "a."\n  - "b."\n') == " (exactly these 2 answer sets: a fact, checked by tiger)"
    assert _meaning("sat: false\n") == " (no answer set: a fact, checked by tiger)"
    assert _meaning("models: 1\n") == " (exactly 1 answer set: a fact, checked by tiger)"
    assert _meaning("contains: [a]\n") == _meaning(": [") == _meaning("- a") == ""


def test_the_catalogue_is_an_index_by_topic_and_find_templates_searches():
    from tiger import context
    nonogram = Node(Path(__file__).parents[1] / "demo" / "nonogram")
    text = context.catalogue(nonogram)
    assert "dumbo-asp, grids:\n" in text and "@dumbo/transpose grid" in text and "@dumbo/cycle detection" in text
    assert "@dumbo/runs in line" not in text  # hidden in the demo: it is sub/line/runs
    assert '"@tiger/line"' in text and '"@tiger/line/runs"' in text  # the subproblems of the tree
    assert "@dumbo/collect arguments" not in text  # utilities: not parts
    assert "dumbo-asp, debugging:" in text  # assertions (__debug__): feedback, listed since check shows them
    found = context.find_templates(nonogram, "no cycle among the chosen edges")
    assert any(line.startswith("- @dumbo/cycle detection") for line in found.splitlines()[1:4])  # among the first
    assert "@dumbo/runs in line" not in context.find_templates(nonogram, "runs in a line")  # hidden
    assert '"@tiger/line/runs"' in context.find_templates(nonogram, "runs")
    assert "Give some words" in context.find_templates(nonogram, "  ")
    assert "No template matches" in context.find_templates(nonogram, "zzzz qqqq")


def test_a_subproblem_is_isolated_from_the_larger_problem(tmp_path):
    from tiger import context, memory
    root = init(tmp_path / "r", "R", ["node/1"], ["a/1"], "The whole problem: three squares, all orthogonal.")
    for name in ("first", "second"):
        init(root.path / "sub" / name, name.title(), ["node/1"], ["a/1"], f"The {name} part.")
    memory.add(root, "the squares are three", "session on tiger")
    memory.add(root, "its rows come first", "session on @tiger/first")
    memory.add(root, "rows from 1", "by the user")
    first = Node(root.path / "sub" / "first")
    text = context.describe(first)
    assert "The first part." in text and "## Scope" in text
    assert "three squares" not in text and "@tiger/second" not in text  # not the parent's text, nor its parts
    shown = memory.section(first)
    assert "its rows come first" in shown and "rows from 1" in shown and "the squares are three" not in shown
    assert "the squares are three" in memory.section(root)



def test_a_sum_of_the_weight_alone_is_a_warning():
    from tiger import lint
    code = "d(I,D) :- n(I), D = #sum { N : e(I,_,N) ; N,J : e(J,I,N) }.\n% #sum { X : y }\n"
    assert lint.sums_of_one_term(code) == ["N : e(I,_,N)"]
    assert lint.distinct("N : bridge(R,C,R2,C2,N)") == "N,R,C,R2,C2 : bridge(R,C,R2,C2,N)"
    assert lint.distinct("N : bridge(R,C,_,_,N)") == "N,V1,V2 : bridge(R,C,V1,V2,N)"


def test_a_wrong_number_of_arguments_is_said_so():
    from tiger.lint import _other_arity
    assert "edge/4 is the one that exists" in _other_arity(("edge", 5), {("edge", 4), ("node", 1)})
    assert _other_arity(("edge", 5), {("node", 1)}) == ""


def test_an_all_of_single_atoms_is_a_warning(tree):
    from tiger import lint
    (tree.path / "examples" / "split.in.lp").write_text("node(1..2). edge(1,2). edge(2,1).\n")
    (tree.path / "examples" / "split.expect.yaml").write_text("all:\n- cycle(1,2).\n- cycle(2,1).\n")
    assert any("2 answer sets of one atom each" in i.text for i in lint.lint(tree))


def test_the_prompt_gives_the_results_now_not_the_log(tree):
    from tiger import context
    tree.log("## Attempt 9: decompose, 0/3 passed\n- two_loops: error (it has no solution.lp yet)\n")
    text = context.describe(tree)
    assert "run now: these are the current ones" in text and "Attempt 9" not in text


def test_prompts_may_be_replaced_file_by_file(tmp_path, monkeypatch):
    from tiger import context
    (tmp_path / "fix.md").write_text("Fix these: $errors")
    monkeypatch.setenv("TIGER_PROMPTS", str(tmp_path))
    assert context.prompt("fix", errors="e") == "Fix these: e\n"
    assert context.prompt_file("system") == context.PROMPTS / "system.md"  # the others are tiger's


def test_template_names_start_with_at_and_old_trees_are_read_as_they_are_now(tmp_path):
    from tiger import templates
    from tiger.node import init
    root = init(tmp_path / "r", "R", ["node/1"], ["out/1"])
    sub = init(root.path / "sub" / "copy", "Copy", ["a/1"], ["b/1"])
    sub.write_solution("b(X) :- a(X).\n")
    assert sub.template_name == "@tiger/copy" and root.template_name == "@tiger"
    (root.path / "solution.lp").write_text('__apply_template__("tiger/copy", (a, node), (b, out)).\n')  # written before
    assert root.solution.startswith('__apply_template__("@tiger/copy"')
    assert "out(X)" in templates.expand(root, None).replace(" ", "")
    with pytest.raises(ValueError, match='Did you mean "@dumbo/reachable nodes"'):
        templates.expand(root, '__apply_template__("dumbo/reachable nodes", (link, node)).\n')


def test_a_timeout_says_whether_grounding_or_the_search_did_not_end():
    endless = asp.solve("p(0). p(X+1) :- p(X).", timeout=1)
    assert endless.status == "TIMEOUT" and "grounding did not end" in endless.error
    search = asp.solve("v(1..40). {in(X)} :- v(X). :- #count{X:in(X)} = K, K\\2=1. :- #sum{X:in(X)} != 401.", 0,
                       timeout=1)
    assert search.status == "TIMEOUT" and "grounding ended in" in search.error and "the search did not" in search.error


def test_migrate_moves_the_old_layout_into_tiger_folder(tmp_path):
    """tiger migrate: what tiger wrote at the top of each node goes to _tiger/ (question, answer, spec) and to
    _tiger/.trace/ (the rest); a file whose new place is taken stays, said so; a second run moves nothing."""
    from typer.testing import CliRunner
    from tiger import cli
    root = init(tmp_path / "t", "T", ["a/1"], ["b/1"])
    child = init(root.path / "sub" / "c", "C", ["a/1"], ["b/1"])
    for name in ("attempts.md", "state.json", "spec.md", "question.md", "answers.md", "memory.md"):
        (root.path / name).write_text(name)
    (root.path / "attempts" / "001").mkdir(parents=True)
    (root.path / "conversations").mkdir()
    (root.path / "conversations" / "001-session.yaml").write_text("x")
    (child.path / "brief.md").write_text("brief")
    (child.path / "report.md").write_text("report")
    (child.path / "_tiger").mkdir()
    (child.path / "spec.md").write_text("old")
    (child.path / "_tiger" / "spec.md").write_text("new")
    out = CliRunner().invoke(cli.app, ["migrate", str(tmp_path), "--dry-run"]).output
    assert "10 to move, 1 left" in out and (root.path / "state.json").exists()
    out = CliRunner().invoke(cli.app, ["migrate", str(tmp_path)]).output
    assert "10 moved, 1 left" in out
    assert sorted(p.name for p in root.path.iterdir()) == ["_tiger", "examples", "problem.md", "sub"]
    assert sorted(p.name for p in (root.path / "_tiger").iterdir()) == [".trace", "answer.md", "memory.md",
                                                                       "question.md", "spec.md"]
    assert sorted(p.name for p in (root.path / "_tiger" / ".trace").iterdir()) == [
        "attempts", "attempts.md", "conversations", "state.json"]
    assert (child.path / "_tiger" / ".trace" / "brief.md").read_text() == "brief"
    assert (child.path / "spec.md").read_text() == "old" and (child.path / "_tiger" / "spec.md").read_text() == "new"
    assert "nothing in the old layout" not in CliRunner().invoke(cli.app, ["migrate", str(tmp_path)]).output
    (child.path / "spec.md").unlink()
    assert "nothing in the old layout" in CliRunner().invoke(cli.app, ["migrate", str(tmp_path)]).output


def test_the_profile_of_a_grounding_says_which_predicate_grows():
    program = "n(1..30).\n{ c(X) : n(X) }.\n{ d(X) : n(X) }.\nw(X) :- c(X), d(Y), d(Z), Y < Z.\n"  # 30 atoms
    found = asp.profile(program, 20)
    assert found.ended and found.rules > 10000
    assert found.by_head[0][0] == "w/1" and dict(found.atoms)["w/1"] == 30
    [line] = found.lines()
    assert line.startswith("grounding profile:") and "w/1" in line and "rules for 30 atoms" in line


def test_a_profile_that_does_not_end_says_so():
    found = asp.profile("n(1..2000).\np(X,Y,Z) :- n(X), n(Y), n(Z).\n", 1)
    assert not found.ended and "growing" in found.lines()[0]


def test_an_implied_constraint_that_cuts_the_search_is_not_untested(tmp_path):
    from tiger import mutants
    n = init(tmp_path / "n", "N", ["pigeon/1", "hole/1"], ["in/2"])
    n.write_solution("1 { in(P,H) : hole(H) } 1 :- pigeon(P).\n"
                     ":- hole(H), #count { P : in(P,H) } > 1.\n"
                     ":- #count { P : pigeon(P) } > N, N = #count { H : hole(H) }.\n")  # implied: pigeonhole
    (n.path / "examples" / "e.in.lp").write_text("pigeon(1..8). hole(1..7).\n")
    (n.path / "examples" / "e.expect.yaml").write_text("sat: false\n")
    untested, cuts = mutants._split(n)
    assert list(cuts) == ["#false :- N < #count { P: pigeon(P) }; N = #count { H: hole(H) }."]
    assert re.fullmatch(r"e: \d+ conflicts and choices without it, 1 with it", cuts[next(iter(cuts))])
    assert untested == ["#false :- hole(H); 1 < #count { P: in(P,H) }."]  # implied by the other, and cuts nothing
    assert mutants.untested(n) == untested


CLOSURE = """node(1..40).
link(X,Y) :- node(X), node(Y), X != Y.
__apply_template__("@dumbo/transitive closure", (relation, link), (closure, reach)).
"""


def test_the_rules_a_template_adds_are_shown_expanded_with_their_call(tmp_path):
    n = init(tmp_path / "n", "N", [], ["reach/2"])
    n.write_solution(CLOSURE)
    where = templates.origins(n)
    assert where and set(where.values()) == {("@dumbo/transitive closure", 3)}
    view = templates.expanded_view(n)
    assert "% @dumbo/transitive closure, applied at line 3:" in view and "reach(" in view
    found = asp.profile(templates.expand(n), 20, CLOSURE, where)
    line = found.lines()[0]
    assert "reach/2" in line and "expanded from @dumbo/transitive closure, applied at line 3: `reach(" in line
    assert templates.origins(n, "a.\n") == {}


def test_the_read_tool_shows_the_draft_expanded(tmp_path):
    from tiger.tools import Workbench
    n = init(tmp_path / "n", "N", [], ["reach/2"])
    bench = Workbench(n)
    bench.draft = CLOSURE
    said = bench.read(expanded=True)
    assert said.startswith("The draft as clingo gets it") and "applied at line 3" in said
    assert bench.read().startswith("   1  node(1..40).")
