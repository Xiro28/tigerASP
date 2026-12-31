"""tiger convert (core/convert.py): the conversions written by the model, run and corrected before anything is written."""

import json
from contextlib import nullcontext

import pytest

from core import convert
from core.folder import Folder
from core.validate import output_asked

PARTS = "## Input predicates\n- `size(N)`: the size.\n- `cell(I,V)`: from 1.\n\n## Output predicates\n- `pick(K,I)`: the K-th.\n\n## Conversions\n```python\n{}\n```\n"
RIGHT = '''def facts(text):
    n, *vs = text.split()
    return f"size({n}). " + " ".join(f"cell({i},{v})." for i, v in enumerate(vs, 1))
def atoms(output, text):
    return [f"pick({k},{i})" for k, i in enumerate(output.split(), 1)]
def answer(atoms, text):
    import re
    return " ".join(i for _, i in sorted((int(k), i) for k, i in (re.findall(r"\\d+", a) for a in atoms)))'''


class Model:
    """A model that gives the answers it was made with, and keeps what it was asked."""
    model = "fake"

    def __init__(self, *codes):
        self.answers, self.asked, self.thinks = [PARTS.format(c) if c else "" for c in codes], [], []

    def tagged(self, **_):
        return nullcontext()

    def chat(self, messages, think=None, most=0):
        self.asked.append(messages)
        self.thinks.append(think)
        return {"role": "assistant", "content": self.answers.pop(0)}


@pytest.fixture
def folder(tmp_path):
    (tmp_path / "instances").mkdir()
    (tmp_path / "problem.md").write_text("# P\n\nPick the cells.\n")
    (tmp_path / "instances" / "a.in").write_text("3\n5 6 7\n")
    (tmp_path / "instances" / "b.in").write_text("2\n8 9\n")
    (tmp_path / "instances" / "a.out").write_text(" ".join(str(i) for i in (3, 1, 2)))
    return Folder(tmp_path)


def test_a_right_conversion_writes_the_facts_and_the_predicates(folder):
    assert convert.convert(folder, Model(RIGHT))["answers"] == 1
    assert folder.instances() == {"a": "size(3). cell(1,5). cell(2,6). cell(3,7).\n", "b": "size(2). cell(1,8). cell(2,9).\n"}
    assert folder.possible("a") == "pick(1,3).\npick(2,1).\npick(3,2).\n"
    assert output_asked(folder.problem()) == {"pick/2": "pick(K,I)"} and folder.problem().startswith("# P\n\nPick the cells.")
    convert.convert(folder, Model(RIGHT))  # again: the predicates are not added twice
    assert folder.problem().count("Input predicates") == 1


def test_an_error_is_told_and_corrected(folder):
    model = Model(RIGHT.replace("text.split()", "text.split(',')", 1).replace("cell({i},{v})", "cell({i},{int(v)})"), RIGHT)
    assert convert.convert(folder, model)["answers"] == 2
    assert "facts, instance" in model.asked[1][-1]["content"]


def test_a_reasoning_without_an_end_is_asked_again_without_reasoning(folder):
    model = Model("", RIGHT)
    assert convert.convert(folder, model)["answers"] == 1 and model.thinks == [None, "false"]


def test_nothing_is_written_when_no_conversion_works(folder):
    with pytest.raises(convert.Failed):
        convert.convert(folder, Model(*["def facts(text): return 'a :- b.'"] * 2), corrections=1)
    assert not folder.instances() and folder.problem() == "# P\n\nPick the cells.\n"


@pytest.mark.parametrize("code, why", [("import os\n" + RIGHT, "import os"), (RIGHT + "\nopen('x')", "open"), (RIGHT + "\n().__class__", "__class__"), (RIGHT + "\nwhile True: pass", "limits")])
def test_code_that_leaves_its_limits_is_not_run(folder, code, why, monkeypatch, tmp_path):
    runner = tmp_path / "runner.py"
    runner.write_text(convert.RUNNER.read_text().replace("SECONDS, MEMORY = 20", "SECONDS, MEMORY = 1"))
    monkeypatch.setattr(convert, "RUNNER", runner)
    results, said = convert.execute(code, [["facts", ["1 2"]]])
    assert results is None and why in said


def test_an_answer_that_needs_the_order_of_the_atoms_is_refused(folder):
    lazy = RIGHT.split("def answer")[0] + "def answer(atoms, text): return ' '.join(a.split(',')[1][:-1] for a in atoms[::-1])"
    errors, *_ = convert.tried(*convert.parts_of(PARTS.format(lazy)), {"a": "3\n5 6 7\n"}, {"a": "3 1 2"})
    assert errors and "is not the same output" in errors[0]


def test_an_output_that_loses_its_equal_lines_is_refused():
    sets = RIGHT.split("def atoms")[0] + "def atoms(output, text): return [f'pick({i},1)' for i in output.split()]\ndef answer(atoms, text): return ' '.join(a[5] for a in atoms)"
    given = {"a": "3\n5 6 7\n"}
    assert not convert.tried(*convert.parts_of(PARTS.format(sets)), given, {"a": "3 1 2"})[0]
    assert "something is lost" in convert.tried(*convert.parts_of(PARTS.format(sets)), given, {"a": "3 1 1"})[0][0]


def test_only_ground_facts_are_facts():
    assert convert.atoms_of("a(1). b(x,2).") == ["a(1)", "b(x,2)"]
    assert all(convert.atoms_of(t) is None for t in ("a :- b.", "{a}.", "a(X).", "#script (python) print(1) #end.", "a(1)"))
    assert json.dumps(convert.atoms_of(""))== "[]"
