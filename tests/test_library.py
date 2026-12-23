"""The supplementary templates (core/library/supplementary.yaml): their tests, their application as "@lib/<name>", and
the switch LIBRARY_SUPPLEMENTARY."""

import re

import pytest

from core.asp import predicate_of, run
from core.library import FROM_BENCHMARKS, load_dumbo, load_libraries, load_supplementary, supplementary_template
from core.template_search import catalogue, text_of
from core.llm import ROOT
from core.templater import CALL, applied_templates, expand

SUPPLEMENTARY_TEMPLATES = load_supplementary()


def test_every_supplementary_template_has_a_source_and_tests():
    assert len(SUPPLEMENTARY_TEMPLATES) >= 20
    for t in SUPPLEMENTARY_TEMPLATES:
        assert t.call == f"@lib/{t.name}" and t.source.startswith("[") and t.description and t.tests, t.name


@pytest.mark.parametrize("template", SUPPLEMENTARY_TEMPLATES, ids=lambda t: t.name)
def test_a_supplementary_template_has_exactly_the_answer_sets_of_its_tests(template):
    outputs = {s.split("/")[0] for s in template.outputs}
    for test in template.tests:
        found = run(template.rules + "\n" + test["facts"], models=0)
        assert found["status"] in ("SAT", "UNSAT"), (test["case"], found["error"])
        got = sorted(sorted(a for a in m if predicate_of(a) in outputs) for m in found["answers"])
        assert got == sorted(sorted(a) for a in test["answers"]), test["case"]


def test_a_supplementary_template_is_applied_with_its_predicates_renamed():
    code = ('road(1,2). town(1). town(2). paint(red). paint(blue).\n'
            '__apply_template__("@lib/graph colouring", (node, town), (link, road), (colour, paint), (coloured, painted)).\n')
    program, error, origins = expand(code)
    assert not error and applied_templates(code) == ["@lib/graph colouring"]
    assert origins["painted"] == "graph colouring"
    answers = run(program, models=0)["answers"]
    assert sorted(sorted(a for a in m if a.startswith("painted")) for m in answers) == [
        ["painted(1,blue)", "painted(2,red)"], ["painted(1,red)", "painted(2,blue)"]]


def test_an_unknown_supplementary_template_is_an_error_of_the_encoding():
    assert supplementary_template("@lib/no such pattern") is None
    _, error, _ = expand('__apply_template__("@lib/no such pattern", (a, b)).\n')
    assert "there is no template @lib/no such pattern" in error


def test_the_catalogue_names_each_template_as_it_is_applied_and_the_switch_leaves_out_the_supplementary_ones():
    both, dumbo = load_libraries(True), load_libraries(False)
    assert len(dumbo) > 150 and all(t.prefix == "@dumbo/" for t in dumbo)
    assert len(both) > len(dumbo) + 30
    shown = catalogue(both)
    assert '- "@dumbo/transitive closure":' in shown and '- "@dumbo/hamiltonian cycle":' in shown and '- "@lib/reachability":' in shown
    assert len({t.name for t in both}) == len(both)  # a name in both libraries: dumbo-asp's


def test_dumbo_asp_s_templates_come_from_its_catalogue_without_those_that_cannot_help():
    dumbo = {t.call: t for t in load_dumbo()}
    assert not set(FROM_BENCHMARKS) & set(dumbo) and not [c for c in dumbo if "incremental" in c or "debug" in c or "subset-minimal" in c]
    reach = dumbo["@dumbo/reachable nodes"]
    assert reach.inputs == ["start/1", "link/2"] and reach.outputs == ["reach/1"] and "reach(Y) :- reach(X)" in reach.code
    assert "Reads start/1 [the source nodes], link/2 [directed edges]; defines reach/1 [" in catalogue([reach])
    assert text_of(reach).startswith("reachable nodes (graphs): Compute the nodes reached") and "link: directed edges" in text_of(reach)
    names = [d.name.replace("_", " ") for part in ("test", "validazione") for d in (ROOT / "benchmarks" / part).iterdir() if d.is_dir()]
    named = {(c, n) for c, t in dumbo.items() for n in names if re.search(rf"\b{re.escape(n)}\b", text_of(t), re.I)}
    assert named <= {("@dumbo/Sudoku", "sudoku")}  # no puzzle of the benchmark in a description (that one is hidden there)


@pytest.mark.parametrize("template", load_dumbo(), ids=lambda t: t.name)
def test_a_dumbo_asp_template_expands_as_its_example_applies_it(template):
    call = CALL.search(template.example)
    _, error, _ = expand(call.group(0))
    assert not error, error


def test_a_composite_template_is_its_modules_and_the_catalogue_says_so():
    path = next(t for t in SUPPLEMENTARY_TEMPLATES if t.name == "hamiltonian path")
    assert path.parts == ["@lib/at most one successor and one predecessor", "@lib/single first node", "@lib/reachability",
                          "@lib/every node reached"]
    assert path.inputs == ["link/2", "node/1"] and path.outputs == ["first/1", "path/2"]  # its modules' inner predicates are local
    shown = catalogue([path])
    assert "Made of: @lib/at most one successor and one predecessor, @lib/single first node" in shown
    modules = [t for t in SUPPLEMENTARY_TEMPLATES if not t.parts]
    assert len(modules) >= 30 and all(t.tests for t in modules)


def test_a_path_over_the_nodes_you_choose_is_the_modules_of_a_hamiltonian_path_but_every_node_reached():
    code = ('town(1..4). road(1,2). road(2,3). road(3,4). road(1,4). on(1). on(4).\n'
            '__apply_template__("@lib/at most one successor and one predecessor", (node, on), (link, road), (next, step)).\n'
            '__apply_template__("@lib/single first node", (node, on), (next, step), (first, from)).\n'
            ':- on(X), on(Y), X < Y, not step(X,Y), not step(Y,X).\n')
    program, error, _ = expand(code)
    assert not error, error
    answers = run(program, models=0)["answers"]
    assert [sorted(a for a in m if a.startswith(("step", "from"))) for m in answers] == [["from(1)", "step(1,4)"]]
