"""What the predicates of a subproblem hold: decompose and interface say it, its text keeps it, ask answers with it,
and the parent is told it when it applies the subproblem. Without it, two sessions may read the arguments of one
predicate in two orders, and each still passes its own examples."""

import pytest

from tiger import splits
from tiger.node import Node, init
from tiger.tools import Workbench

LIBRARY = ("# Library\n\n- `book(B)`: B is a book.\n- `reader(R)`: R is a reader.\n- `day(D)`: D is a day.\n\n"
           "Output: `lent(D,B,R)`: on day D, book B is lent to reader R.\n")
SHELF = {"name": "shelf", "description": "Which books are on the shelf each day.",
         "input": ["book/1", "day/1", "out/3"], "output": ["shelved/2"]}


@pytest.fixture(autouse=True)
def meanings_required(monkeypatch):
    monkeypatch.setenv("TIGER_MEANINGS", "1")


@pytest.fixture
def library(tmp_path):
    return init(tmp_path / "library", "Library", ["book/1", "reader/1", "day/1"], ["lent/3"], LIBRARY)


def test_a_subproblem_without_the_meaning_of_a_predicate_of_its_own_is_not_written(library):
    said = Workbench(library).decompose([SHELF], reason="r")
    assert "Not written" in said or "Nothing written" in said
    assert "no meaning for out/3" in said and "no meaning for shelved/2" in said
    assert "no meaning for book/1" not in said  # the parent's text says what book/1 holds
    assert not library.children


def test_a_meaning_must_write_the_atom_with_its_arguments_in_order(library):
    sub = dict(SHELF, meanings=["out(D,B): book B is out on day D", "shelved/2: the books on the shelf"])
    said = Workbench(library).decompose([sub], reason="r")
    assert "the meaning of out/3 writes out(D,B): not 3 arguments" in said
    assert "the meaning of shelved/2 does not write its atom with its arguments" in said


def test_the_meanings_are_written_in_the_subproblems_text(library):
    sub = dict(SHELF, meanings=["out(D,B,R): on day D, book B is with reader R",
                                "`shelved(D,B)`: book B is on the shelf on day D"])
    Workbench(library).decompose([sub], reason="r")
    child = library.children[0]
    text = child.description.split("## What its predicates hold")[1]
    assert "- `book(B)`: B is a book." in text  # the parent's, as before
    assert "- `out(D,B,R)`: on day D, book B is with reader R" in text
    assert "- `shelved(D,B)`: book B is on the shelf on day D" in text
    assert splits.meanings(child)["out/3"] == "out(D,B,R): on day D, book B is with reader R"


def test_ask_answers_what_a_predicate_holds_from_the_text(library):
    sub = dict(SHELF, meanings=["out(D,B,R): on day D, book B is with reader R",
                                "shelved(D,B): book B is on the shelf on day D"])
    Workbench(library).decompose([sub], reason="r")
    child = Node(library.children[0].path)
    said = Workbench(child).ask("interface", "What are the arguments of `out/3`, in which order?")
    assert said.startswith("Not asked: what this node's predicates hold is for its text and its parent")
    assert "- out/3: out(D,B,R): on day D, book B is with reader R" in said
    assert not (child.path / "_tiger" / "question.md").exists()


def test_ask_on_a_predicate_nothing_describes_says_to_choose_and_report(tmp_path):
    root = init(tmp_path / "r", "R", ["a/1"], ["b/1"], "# R\n\n- `a(X)`: X is given.\n- `b(X)`: X is kept.\n")
    child = init(root.path / "sub" / "c", "C", ["a/1", "w/3"], [], "# C\n\nA check.\n")
    said = Workbench(Node(child.path)).ask("other", "Which argument of w(…) is the step?")
    assert "Nothing says what w/3 holds: choose the order of the arguments" in said
    assert "say it in the report of done (w(...): what each argument is)" in said


def test_interface_needs_the_meaning_of_each_new_input_and_writes_it(library):
    sub = dict(SHELF, meanings=["out(D,B,R): on day D, book B is with reader R",
                                "shelved(D,B): book B is on the shelf on day D"])
    Workbench(library).decompose([sub], reason="r")
    child = Node(library.children[0].path)
    bench = Workbench(child)
    assert bench.interface(["late/2"], reason="the late books").startswith("Not changed: no meaning for late/2")
    said = bench.interface(["late/2"], reason="the late books", meanings=["late(B,D): book B is due back on day D"])
    assert said.startswith("The input is now book/1, day/1, out/3, late/2")
    assert splits.meanings(Node(child.path))["late/2"] == "late(B,D): book B is due back on day D"
    assert "- `late(B,D)`: book B is due back on day D" in Node(library.path).attempts


def test_the_parent_applying_a_subproblem_is_told_what_it_reads_once(library):
    sub = dict(SHELF, meanings=["out(D,B,R): on day D, book B is with reader R",
                                "shelved(D,B): book B is on the shelf on day D"])
    Workbench(library).decompose([sub], reason="r")
    bench = Workbench(Node(library.path))
    program = ('{ lent(D,B,R) : reader(R) } <= 1 :- book(B), day(D).\n'
               '__apply_template__("@tiger/shelf", (out, lent)).\n')
    said = bench.write(program)
    assert "What the subproblems you apply read and write" in said
    assert "@tiger/shelf:" in said and "out/3, given lent/3: out(D,B,R): on day D, book B is with reader R" in said
    assert "shelved/2, given shelved/2: shelved(D,B): book B is on the shelf on day D" in said
    assert "What the subproblems you apply" not in bench.write(program + "% the same call\n")  # said once
    renamed = program.replace("(out, lent)", "(out, lent), (shelved, on_shelf)")
    assert "shelved/2, given on_shelf/2" in bench.write(renamed)  # another mapping: said again


def test_decompose_needs_the_program_applying_the_subproblems_and_shows_it_to_them(library, monkeypatch):
    monkeypatch.setenv("TIGER_DECOMPOSE_CODE", "1")
    sub = dict(SHELF, meanings=["out(D,B,R): on day D, book B is with reader R",
                                "shelved(D,B): book B is on the shelf on day D"])
    said = Workbench(library).decompose([sub], reason="r")
    assert said.startswith("Nothing written: give code, this node's program applying every subproblem")
    assert not library.children
    code = ('{ lent(D,B,R) : reader(R) } <= 1 :- book(B), day(D).\n'
            '__apply_template__("@tiger/shelf", (out, lent)).\n')
    Workbench(library).decompose([sub], code=code, reason="r")
    text = library.children[0].description
    assert "## How the parent applies it" in text and '__apply_template__("@tiger/shelf", (out, lent)).' in text
    wrong = code.replace("@tiger/shelf", "@tiger/shelves")
    said = Workbench(library).decompose([dict(sub, name="other")], code=wrong, reason="r")
    assert said.startswith("Nothing written") and '"@tiger/shelves" is not a subproblem' in said
