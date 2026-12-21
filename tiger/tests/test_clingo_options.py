"""clingo's search options: TIGER_CLINGO, `clingo:` in problem.md, `%! clingo:` lines of a program (tiger/asp.py)."""

from tiger import asp, lint, templates
from tiger.node import Node, init

WEIGHTED = "{ a; b; c }.\n:- not a, not b.\n:~ a. [2@1]\n:~ b. [1@1]\n:~ c. [1@2]\n"


def test_only_search_options_are_taken():
    found, refused = asp.parse_options("--opt-strategy=usc --configuration=trendy --models=0 --const n=3 usc")
    assert found == ["--opt-strategy=usc", "--configuration=trendy"]
    assert [r.split(":")[0] for r in refused] == ["--models=0", "--const", "n=3", "usc"]
    assert "changes what tiger checks" in refused[0]


def test_the_later_option_replaces_the_earlier():
    assert asp.merged(["--opt-strategy=bb", "--seed=1"], ["--opt-strategy=usc"]) == ["--seed=1", "--opt-strategy=usc"]


def test_a_program_runs_with_its_directive_and_the_environment(monkeypatch):
    program = "%! clingo: --opt-strategy=usc --models=5\n" + WEIGHTED
    assert asp.requested(program) == ["--opt-strategy=usc"]  # --models refused
    monkeypatch.setenv(asp.CLINGO_ENV, "--opt-strategy=bb --seed=3")
    assert asp.requested(program) == ["--seed=3", "--opt-strategy=usc"]  # the program's own wins
    result = asp.solve(program, 0, 10, ("--opt-mode=optN",))
    assert result.status == "SAT" and [m.cost for m in result.optimal] == [[0, 1]]
    monkeypatch.setenv(asp.CLINGO_ENV, "--opt-strategy=nonsense")
    assert asp.solve(WEIGHTED, 1, 10).status == "ERROR"  # clingo says what is wrong with a value


def test_the_problem_gives_the_default_and_the_program_overrides_it(tmp_path):
    root = init(tmp_path / "r", "R", ["x/1"], ["a/0"])
    text = (root.path / "problem.md").read_text()
    (root.path / "problem.md").write_text(text.replace("---\n", "---\nclingo: [--opt-strategy=usc, --seed=2]\n", 1))
    child = init(root.path / "sub" / "c", "C", ["x/1"], ["a/0"])
    assert templates.problem_options(child) == ["--opt-strategy=usc", "--seed=2"]  # the root's, for the tree
    expanded = templates.expand(root, "%! clingo: --opt-strategy=bb\na.\n")
    assert asp.requested(expanded) == ["--seed=2", "--opt-strategy=bb"]
    assert templates.expand(root, "a.\n").startswith("%! clingo: --opt-strategy=usc --seed=2\n")


def test_lint_says_the_refused_ones(tmp_path):
    node = init(tmp_path / "n", "N", ["x/1"], ["a/0"])
    errors = [i.text for i in lint.solution_errors(node, "%! clingo: --models=0 --opt-strategy=usc\na.\n")]
    assert errors == ["%! clingo: --models=0: " + asp.REFUSED]
    text = (node.path / "problem.md").read_text()
    (node.path / "problem.md").write_text(text.replace("---\n", "---\nclingo: --project\n", 1))
    assert any(i.where == "problem.md" and "--project" in i.text for i in lint.lint(Node(node.path)))


def test_a_program_suggests_options_with_dumbo_facts(tmp_path):
    node = init(tmp_path / "n", "N", ["x/1"], ["a/0"])
    expanded = templates.expand(node, '__clingo_option__("--opt-strategy", "usc").\n' + WEIGHTED)
    assert expanded.startswith("%! clingo: --opt-strategy=usc\n") and "__clingo_option__" not in expanded
    result = asp.solve(expanded, 0, 10, ("--opt-mode=optN",))
    assert result.status == "SAT" and [m.cost for m in result.optimal] == [[0, 1]]


def test_the_templates_applied_suggest_options_and_the_program_wins_at_a_higher_priority(tmp_path):
    node = init(tmp_path / "n", "N", ["weight/2", "value/2", "capacity/1"], ["selected/1"])
    applied = '__apply_template__("@dumbo/knapsack").\n'
    assert "--configuration=crafty" in asp.requested(templates.expand(node, applied))  # measured by dumbo-asp
    tie = '__clingo_option__("--opt-strategy", "usc").\n' + applied  # the template suggests bb, as strongly
    assert "--opt-strategy" not in asp.requested(templates.expand(node, tie))  # left to clingo's default
    assert any("equally suggested" in i.text for i in lint.lint(node, tie))
    wins = '__clingo_option__("--opt-strategy", "usc", 1, 1).\n' + applied
    assert "--opt-strategy=usc" in asp.requested(templates.expand(node, wins))
    assert not any("equally suggested" in i.text for i in lint.lint(node, wins))


def test_lint_says_an_older_directive_as_a_fact_and_refuses_what_is_not_search(tmp_path):
    node = init(tmp_path / "n", "N", ["x/1"], ["a/0"])
    said = [i.text for i in lint.lint(node, "%! clingo: --opt-strategy=usc --eq-dfs\na.\n")]
    assert any('__clingo_option__("--opt-strategy", "usc").` `__clingo_option__("--eq-dfs").`' in t for t in said)
    errors = [i.text for i in lint.solution_errors(node, '__clingo_option__("--models", "0").\na.\n')]
    assert errors and "cannot be suggested" in errors[0]


def test_a_flag_switched_off_is_a_search_option_too(tmp_path):
    assert asp.parse_options("--no-init-moms --no-models")[0] == ["--no-init-moms"]
    node = init(tmp_path / "n", "N", ["x/1"], ["a/0"])
    expanded = templates.expand(node, '__clingo_option__("--no-init-moms").\na.\n')
    assert asp.requested(expanded) == ["--no-init-moms"] and asp.solve(expanded).status == "SAT"
