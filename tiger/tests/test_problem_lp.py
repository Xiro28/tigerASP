"""problem.lp: problem.md and the examples as a template whose body is solution.lp (tiger bench's kilo-template)."""
import shutil
from pathlib import Path

import pytest

from tiger import claude_code, mcp_server, problem_lp, testblocks
from tiger.node import PROBLEM, Node

DEMO = Path(__file__).parent.parent / "demo"
TEXT = """# Hashi

Islands, to be connected with bridges.

## Input Format (facts)

- `grid_size(R,C)`: the map has `R` rows and `C` columns.
- `island(R,C,B)`: cell `(R,C)` is an island reached by "exactly" `B` bridges.


## Output Format

`bridge(R1,C1,R2,C2,N)`: `N` bridges connect `(R1,C1)` and `(R2,C2)`.
"""


@pytest.fixture
def ham(tmp_path) -> Node:
    shutil.copytree(DEMO / "hamiltonian", tmp_path / "hamiltonian")
    return Node(tmp_path / "hamiltonian")


def test_the_text_and_the_interface_become_the_template():
    opening, sections = problem_lp.parts(TEXT)
    assert opening.strip() == "Islands, to be connected with bridges." and sections.startswith("## Input Format")
    assert problem_lp.described(TEXT, "island/3").startswith("island(R,C,B): cell `(R,C)`")
    assert problem_lp.described(TEXT, "bridge/5").startswith("bridge(R1,C1,R2,C2,N): `N` bridges")
    assert problem_lp.described(TEXT, "grid/2") == ""
    assert problem_lp.described("- budget(B): the costs add up to at most B.", "budget/1") == \
        "budget(B): the costs add up to at most B."


def test_problem_lp_states_the_problem_and_its_examples(ham):
    text = problem_lp.text(ham)
    assert text.startswith("% Hamiltonian cycle\n\n__template__(\"Hamiltonian cycle\").\n    __doc__(\"Given a directed")
    assert '    __input__(node, 1, "node/1, as the comments below say").' in text
    assert '    __output__(cycle, 2, ' in text
    assert f"    {problem_lp.INCLUDE}\n__end__." in text
    for name in ("no_way_back", "square", "triangle"):
        assert f'__test__("{name}").\n    __input_file__("examples/{name}.in.lp").\n' in text
    assert "__expect__(unsat)." in text and "__apply_template__(\"Hamiltonian cycle\")." in text


def test_an_example_a_script_judges_expects_an_answer_set(ham):
    (ham.path / "examples" / "triangle.expect.yaml").write_text("judge: judge.py triangle\n")
    text = problem_lp.text(Node(ham.path))
    block = text[text.index('__test__("triangle")'):]
    assert f"    % {problem_lp.JUDGED}\n    __expect__(sat).\n__end_test__." in block
    assert "a script judges it" in testblocks.program_tests(Node(ham.path))  # elsewhere, still left out


def test_with_solution_lp_included_problem_lp_runs_as_a_template_and_its_tests_judge_it(ham):
    text = problem_lp.text(ham)
    right = problem_lp.compose(text, ham.solution, ham)
    assert "__input_file__" not in right and "__include_file__" not in right
    assert {o.status for o in testblocks.run_written(ham, code=right, timeout=60)} == {"pass"}
    wrong = problem_lp.compose(text, "cycle(X,Y) :- edge(X,Y).", ham)
    assert "fail" in {o.status for o in testblocks.run_written(ham, code=wrong, timeout=60)}


def test_place_moves_the_text_and_keeps_the_interface(ham):
    inputs, outputs = ham.inputs, ham.outputs
    problem_lp.place(ham.path)
    moved = Node(ham.path)
    assert (ham.path / problem_lp.FILE).read_text().startswith("% Hamiltonian cycle")
    assert (moved.inputs, moved.outputs) == (inputs, outputs)
    assert moved.description == problem_lp.POINTER and "hide_templates" in (ham.path / PROBLEM).read_text()


def test_the_guide_and_the_server_say_problem_lp(ham):
    said = problem_lp.guide(claude_code.guide(ham, "mcp"))
    assert problem_lp.GUIDE_TO in said and problem_lp.KEEP_TO in said and "problem of\n`problem.md`" not in said
    assert problem_lp.instructions(mcp_server.INSTRUCTIONS, ham.path) == mcp_server.INSTRUCTIONS
    problem_lp.place(ham.path)
    assert problem_lp.INSTRUCTIONS_TO in problem_lp.instructions(mcp_server.INSTRUCTIONS, ham.path)
    with pytest.raises(ValueError):
        problem_lp.guide("another guide")
