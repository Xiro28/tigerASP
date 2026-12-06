"""The library of templates (core/library/templates.yaml, built by core/library/build.py): the decomposer finds them with search_templates (core/template_search.py)
and names the one that implements a subtask; its writer applies it with dumbo-asp.

Each template has the tests dumbo-asp made with it (core/library/tests.yaml, copied from dumbo-asp), read on the
template's own predicates (dumbo_test), or, for those dumbo-asp does not test, tests written for tigerASP (facts and
all the answer sets); a subtask that applies the template runs them renamed as its writer
renamed the template (core/validate.py on_subtask), when it applies that template alone; a subtask written from
nothing or combining several templates gets its tests from the template designer."""

import re
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path

import yaml

from core.asp import analyze, atoms_of, names, predicate_of, rename_atom, run
from core.dumbo import SymbolicProgram, Template as DumboTemplate
from core.validate import PAIR, read_test


@dataclass
class Template:
    """A template of the library."""

    name: str
    description: str
    code: str
    tests: list[dict] = field(default_factory=list)  # its dumbo-asp tests, on its own predicates (template_test)

    @cached_property
    def outputs(self) -> list[str]:
        """Predicates the template defines (local __ predicates excluded)."""
        return sorted(s for s in analyze(self.code).heads if not s.startswith("__"))

    @cached_property
    def inputs(self) -> list[str]:
        """Predicates the template reads and does not define (local __ predicates excluded)."""
        info = analyze(self.code)
        return sorted(s for s in info.used - info.heads if not s.startswith("__"))


def load_library(path: Path) -> list[Template]:
    """The templates of a library file, each with its tests (tests.yaml next to it)."""
    templates = [Template(e["name"], e["description"], e["code"]) for e in yaml.safe_load(path.read_text(encoding="utf-8"))]
    found = path.parent / "tests.yaml"
    tests = yaml.safe_load(found.read_text(encoding="utf-8")) if found.exists() else []
    for t in templates:
        t.tests = [template_test(t, test) for test in tests if test["template"] == t.name]
    return templates


def template_test(template: Template, test: dict) -> dict:
    """A test of a template on its own predicates: one written for tigerASP (facts and all the answer sets) as it is,
    a dumbo-asp one (program) read by dumbo_test."""
    if "program" not in test:
        return read_test(test | {"case": test.get("case") or test["source"], "template": template.name})
    return dumbo_test(template, test)


def dumbo_test(template: Template, test: dict) -> dict:
    """A dumbo-asp test of a template on the template's own predicates: its facts are the atoms of the template's inputs
    in the model of the test program without the call of the template (the other templates it applies expanded, such
    as collect arguments), renamed back by the call's renaming; what it expects is kept on the template's outputs."""
    call = re.search(rf'__apply_template__\(\s*"@dumbo/{re.escape(template.name)}"(.*?)\)\s*\.', test["program"], re.S)
    pairs = dict(PAIR.findall(call.group(1)))
    setup = DumboTemplate.expand_program(SymbolicProgram.parse(test["program"].replace(call.group(0), "")))
    model = run(str(setup))["answers"][0]
    facts = [rename_atom(a, {pairs.get(p, p): p}) for p in sorted(names(template.inputs)) for a in model if predicate_of(a) == pairs.get(p, p)]
    back = {pairs.get(o, o): o for o in names(template.outputs)}
    expect = test["expect"]
    found = {"case": f"dumbo-asp {test['source']}", "facts": " ".join(f"{a}." for a in facts), "template": template.name,
             "unsat": expect.get("unsat", False)}
    found |= {k: " ".join(rename_atom(a, back) for a in atoms_of(expect[k]) if predicate_of(a) in back) for k in ("exactly", "contains") if k in expect}
    found |= {"count": {back[p]: n for p, n in expect["count"].items()}} if "count" in expect else {}
    return read_test(found)
