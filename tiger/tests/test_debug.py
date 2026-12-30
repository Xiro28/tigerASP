"""Debug messages (dumbo-asp's __debug__ atoms) as feedback: with an outcome, in run, across template levels, and
tiger's own check of the inputs of a template call."""

import shutil
from pathlib import Path

from tiger import checks, debug
from tiger.node import Node
from tiger.running import run_program

NONOGRAM = Path(__file__).parent / "demo" / "nonogram"


def nonogram(tmp_path) -> Node:
    shutil.copytree(NONOGRAM, tmp_path / "n", ignore=shutil.ignore_patterns("conversations"))
    return Node(tmp_path / "n")


def test_messages_read_as_text():
    assert debug.messages(['__debug__("row ",2," has ",3)', "a(1)", '__debug__("row ",2," has ",3)']) == ["row 2 has 3"]


def test_an_input_of_a_template_call_with_no_atoms_is_said_on_a_failing_example(tmp_path):
    shutil.copytree(NONOGRAM.parent / "hamiltonian", tmp_path / "h")
    node = Node(tmp_path / "h")
    assert "@dumbo/reachable nodes reads its link/2 from cycle/2" in debug.call_checks(node, node.solution)
    assert all(o.ok and not o.debug for o in checks.check_all(node))  # the solution: nothing to say
    broken = node.solution.replace("(link, cycle)", "(link, step)") + "step(X,Y) :- cycel(X,Y).\n"
    square = next(o for o in checks.check_all(node, code=broken) if o.example == "square")
    assert not square.ok and ("debug: tiger: @dumbo/reachable nodes reads its link/2 from step/2, which has no atom on "
                              "this input") in square.text()


def test_the_programs_own_assertions_are_shown_with_passing_examples_and_in_run(tmp_path):
    node = nonogram(tmp_path)
    code = node.solution + '\n__debug__("long row ", R) :- row(R), #count { C : filled(R,C) } > 3.\n'
    heart = next(o for o in checks.check_all(node, code=code) if o.example == "heart")
    assert heart.ok and "debug: long row 2" in heart.text()
    said = run_program(node, code, "heart", ["filled"])
    assert "  debug: long row 2" in said
    assert "debug: long row" in run_program(node, code + ":- filled(1,2).\n", "heart") \
        .split("Without the constraints there is one")[1]


def test_an_assertion_in_a_template_of_the_program_fires(tmp_path):
    node = nonogram(tmp_path)
    code = node.solution.replace("__end__.", '    __debug__("a clue of line ", L, " starts at ", I) :- clue(L,I,_), I < 1.\n__end__.')
    with_zero = (node.path / "examples" / "heart.in.lp").read_text() + "row_clue(1,0,1).\n"
    (node.path / "examples" / "heart.in.lp").write_text(with_zero)
    heart = next(o for o in checks.check_all(node, code=code) if o.example == "heart")
    assert "debug: a clue of line 1 starts at 0" in heart.text()
