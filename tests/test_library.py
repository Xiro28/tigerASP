"""The supplementary templates (core/library/supplementary.yaml): their tests, their application as "@lib/<name>", and
the switch LIBRARY_SUPPLEMENTARY."""

import pytest

from core.asp import predicate_of, run
from core.library import SUPPLEMENTARY, load_libraries, load_library, supplementary_template
from core.template_search import catalogue
from core.templater import applied_templates, expand

from agent import LIBRARY

SUPPLEMENTARY_TEMPLATES = load_library(SUPPLEMENTARY, "@lib/", "supplementary_tests.yaml")


def test_every_supplementary_template_has_a_source_and_tests():
    assert len(SUPPLEMENTARY_TEMPLATES) >= 20
    for t in SUPPLEMENTARY_TEMPLATES:
        assert t.call == f"@lib/{t.name}" and t.source.startswith("[") and t.description and t.tests, t.name


@pytest.mark.parametrize("template", SUPPLEMENTARY_TEMPLATES, ids=lambda t: t.name)
def test_a_supplementary_template_has_exactly_the_answer_sets_of_its_tests(template):
    outputs = {s.split("/")[0] for s in template.outputs}
    for test in template.tests:
        found = run(template.code + "\n" + test["facts"], models=0)
        assert found["status"] in ("SAT", "UNSAT"), (test["case"], found["error"])
        got = sorted(sorted(a for a in m if predicate_of(a) in outputs) for m in found["answers"])
        assert got == sorted(sorted(a) for a in test["answers"]), test["case"]


def test_a_supplementary_template_is_applied_with_its_predicates_renamed():
    code = ('road(1,2). town(1). town(2). paint(red). paint(blue).\n'
            '__apply_template__("@lib/graph colouring", (node, town), (link, road), (colour, paint), (coloured, painted)).\n')
    program, error, origins = expand(code, {})
    assert not error and applied_templates(code) == ["@lib/graph colouring"]
    assert origins["painted"] == "graph colouring"
    answers = run(program, models=0)["answers"]
    assert sorted(sorted(a for a in m if a.startswith("painted")) for m in answers) == [
        ["painted(1,blue)", "painted(2,red)"], ["painted(1,red)", "painted(2,blue)"]]


def test_an_unknown_supplementary_template_is_an_error_of_the_encoding():
    assert supplementary_template("@lib/no such pattern") is None
    _, error, _ = expand('__apply_template__("@lib/no such pattern", (a, b)).\n', {})
    assert "there is no template @lib/no such pattern" in error


def test_the_catalogue_names_each_template_as_it_is_applied_and_the_switch_leaves_out_the_supplementary_ones():
    both, dumbo = load_libraries(LIBRARY, True), load_libraries(LIBRARY, False)
    assert len(both) == len(dumbo) + len(SUPPLEMENTARY_TEMPLATES) and all(t.prefix == "@dumbo/" for t in dumbo)
    shown = catalogue(both)
    assert '- "@dumbo/transitive closure":' in shown and '- "@lib/hamiltonian cycle":' in shown
    assert len({t.name for t in both}) == len(both)  # no name in both libraries
