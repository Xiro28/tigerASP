"""dumbo-asp's test blocks: written in a solution (run by check, out of the program)."""
import shutil
from pathlib import Path

import pytest

from tiger import checks, templates, testblocks
from tiger.node import Node

DEMO = Path(__file__).parent / "demo"
WRITTEN = '''
__test__("pair").
    node(1..2). edge(1,2). edge(2,1).
    __expect_model__(cycle(1,2), cycle(2,1)).
__end_test__.
__test__.
    node(1..2). edge(1,2). edge(2,1).
    __expect__(unsat).
__end_test__.
'''


@pytest.fixture
def ham(tmp_path) -> Node:
    shutil.copytree(DEMO / "hamiltonian", tmp_path / "hamiltonian")
    return Node(tmp_path / "hamiltonian")


def test_strip_keeps_the_lines_and_finds_the_names():
    code = "a.\n" + WRITTEN + "b.\n"
    stripped = testblocks.strip(code)
    assert stripped.count("\n") == code.count("\n") and "__test__" not in stripped and "b." in stripped
    assert [w.name for w in testblocks.written(code)] == ["pair", "#2"]


def test_written_tests_are_checked_and_never_part_of_the_program(ham):
    (ham.path / "solution.lp").write_text(ham.solution + WRITTEN)
    outcomes = {o.example: o for o in checks.check_all(ham)}
    assert outcomes["test pair"].ok
    assert outcomes["test #2"].status == checks.FAIL and "UNSAT" in outcomes["test #2"].reason
    assert all(outcomes[e.name].ok for e in ham.examples)  # the test facts never reach an example
    assert "__test__" not in templates.expand(ham) and "__expect" not in templates.expand(ham)


def test_a_written_test_that_runs_too_long_times_out(ham):
    slow = '__test__("slow").\n    __timeout__(1).\n    big(1..3000). p(X,Y,Z) :- big(X), big(Y), big(Z).\n' \
           '    __expect__(sat).\n__end_test__.\n'
    (outcome,) = testblocks.run_written(ham, ham.solution + slow)
    assert outcome.example == "test slow" and outcome.status == checks.TIMEOUT


def test_a_test_block_inside_a_template_of_the_program_is_no_test_of_the_program(tmp_path):
    import yaml
    from tiger.node import init
    n = init(tmp_path / "n", "N", ["edge/2"], ["reach/2"])
    (n.path / "examples" / "e.in.lp").write_text("edge(1,2). edge(2,3).\n")
    (n.path / "examples" / "e.expect.yaml").write_text(yaml.safe_dump({"contains": ["reach(1,2). reach(2,3). "
                                                                                   "reach(1,3)."]}))
    n.write_solution('__template__("closure").\n    __input__(edge, 2, "an edge").\n'
                     '    __output__(reach, 2, "reached").\n    reach(X,Y) :- edge(X,Y).\n'
                     '    reach(X,Z) :- reach(X,Y), edge(Y,Z).\n'
                     '    __test__("chain").\n        edge(1,2). edge(2,3).\n        __apply_template__("closure").\n'
                     '        __expect_true__(reach(1,3)).\n    __end_test__.\n__end__.\n'
                     '__apply_template__("closure").\n' + WRITTEN.split("__test__.")[0])
    assert [w.name for w in testblocks.written(n.solution)] == ["pair"]
    outcomes = {o.example: o for o in checks.check_all(Node(n.path))}
    assert set(outcomes) == {"e", "test pair"} and outcomes["e"].ok  # the template's test is not run as the program's
