"""The library of templates (core/library/templates.yaml, dumbo-asp's, applied as "@dumbo/<name>"; and
core/library/supplementary.yaml, common patterns of ASP from textbooks and guides, applied as "@lib/<name>"): the
agent finds them with search_templates and applies them in its encoding; PLAN reads of them only what each does in plain
words (core/library/plain.yaml). Each has dumbo-asp's
tests (core/library/tests.yaml, read on its own predicates: dumbo_test) or tests written for tigerASP
(core/library/supplementary_tests.yaml for the supplementary ones)."""

import fnmatch
import re
from dataclasses import dataclass, field
from functools import cache, cached_property
from pathlib import Path

import yaml

from core.asp import analyze, atoms_of, names, predicate_of, rename_atom, run
from dumbo_asp.primitives.programs import SymbolicProgram
from dumbo_asp.primitives.templates import Template as DumboTemplate
from core.llm import env
from core.templater import applied_templates
from core.validate import PAIR, read_test


@dataclass
class Template:
    """A template of the library."""

    name: str
    description: str
    code: str
    tests: list[dict] = field(default_factory=list)  # its dumbo-asp tests, on its own predicates (template_test)
    prefix: str = "@dumbo/"  # what its name is applied with: "@dumbo/" (dumbo-asp's), "@lib/" (supplementary)
    source: str = ""  # where its pattern comes from (the supplementary ones)

    @property
    def call(self) -> str:
        """Its name as __apply_template__ takes it."""
        return self.prefix + self.name

    @property
    def plain(self) -> str:
        """What it does in plain words, without ASP (core/library/plain.yaml): what PLAN reads of it."""
        return plain_words()[self.call]

    @cached_property
    def parts(self) -> list[str]:
        """The templates a composite one applies, in order (its modules); [] for a module."""
        return applied_templates(self.code)

    @cached_property
    def rules(self) -> str:
        """Its rules as clingo reads them: its code, the templates it applies expanded."""
        if not self.parts:
            return self.code
        found = DumboTemplate.expand_program(SymbolicProgram.parse(supplementary_definitions(self.parts) + self.code), prefix="auto")
        return "\n".join(str(r) for r in found if not str(r).startswith("__debug__(")) + "\n"

    @cached_property
    def outputs(self) -> list[str]:
        """Predicates the template defines (local __ predicates excluded)."""
        return sorted(s for s in analyze(self.rules).heads if not s.startswith("__"))

    @cached_property
    def inputs(self) -> list[str]:
        """Predicates the template reads and does not define (local __ predicates excluded)."""
        info = analyze(self.rules)
        return sorted(s for s in info.used - info.heads if not s.startswith("__"))


SUPPLEMENTARY = Path(__file__).resolve().parent / "library" / "supplementary.yaml"  # the supplementary templates
PLAIN = SUPPLEMENTARY.with_name("plain.yaml")  # what each template does, in plain words


@cache
def plain_words() -> dict[str, str]:
    """What each template does in plain words, by its name as applied."""
    return yaml.safe_load(PLAIN.read_text(encoding="utf-8"))


def load_library(path: Path, prefix: str = "@dumbo/", tests: str = "tests.yaml") -> list[Template]:
    """The templates of a library file, applied with prefix, each with its tests (the file tests next to it)."""
    templates = [Template(e["name"], e["description"], e["code"], prefix=prefix, source=e.get("source", ""))
                 for e in yaml.safe_load(path.read_text(encoding="utf-8"))]
    found = path.parent / tests
    tests = yaml.safe_load(found.read_text(encoding="utf-8")) if found.exists() else []
    for t in templates:
        t.tests = [template_test(t, test) for test in tests if test["template"] == t.name]
    return templates


def load_libraries(path: Path, supplementary: bool = True) -> list[Template]:
    """dumbo-asp's templates (path), and the supplementary ones ("@lib/") when supplementary."""
    return load_library(path) + (load_library(SUPPLEMENTARY, "@lib/", "supplementary_tests.yaml") if supplementary else [])


HIDE_FILE = ".hide_templates"  # the same for one problem folder, one per line (bench: hide_templates in its meta.yaml)


def hidden_patterns(folder: Path | None = None) -> list[str]:
    """The hidden templates: HIDE_TEMPLATES, then the .hide_templates of the folder (lines starting with # are notes)."""
    hidden = env("HIDE_TEMPLATES", "")  # templates the agent neither sees nor applies: names or glob patterns, comma-separated
    found = [p.strip() for p in hidden.split(",") if p.strip()]
    file = Path(folder) / HIDE_FILE if folder else None
    if file and file.is_file():
        found += [line.strip() for line in file.read_text(encoding="utf-8").splitlines() if line.strip() and not line.startswith("#")]
    return found


def is_hidden(call: str, patterns: list[str]) -> bool:
    """Whether a template, by its name as applied (@dumbo/..., @lib/...), is hidden."""
    return any(fnmatch.fnmatchcase(call, p) for p in patterns)


def hidden_error(code: str, patterns: list[str]) -> str:
    """Why code cannot run when it applies a hidden template ("" when it applies none)."""
    found = [n for n in applied_templates(code) if is_hidden(n, patterns)]
    return f'the template "{found[0]}" is hidden in this problem: write what it does instead' if found else ""


@cache
def supplementary_codes() -> dict[str, str]:
    """The code of each supplementary template, by its name as applied ("@lib/<name>")."""
    return {f"@lib/{e['name']}": e["code"] for e in yaml.safe_load(SUPPLEMENTARY.read_text(encoding="utf-8"))}


def supplementary_template(call: str) -> str | None:
    """A supplementary template as dumbo-asp reads it, defined in the program that applies it, after the templates it
    applies (a composite: its modules); None: no such one."""
    return supplementary_definitions([call])


def supplementary_definitions(calls: list[str]) -> str | None:
    """The definitions dumbo-asp needs to apply the supplementary templates calls: each one after the templates it
    applies, each once; None when one of them is not in the library."""
    done, found = set(), []

    def define(call: str) -> bool:
        if call in done:
            return True
        code = supplementary_codes().get(call)
        if code is None:
            return False
        done.add(call)
        if not all(define(inner) for inner in applied_templates(code)):
            return False
        found.append(f'__template__("{call}").\n{code.rstrip()}\n__end__.\n')
        return True
    return "".join(found) if all(define(c) for c in calls) else None


def template_test(template: Template, test: dict) -> dict:
    """A test of a template on its own predicates: one written for tigerASP (facts and all the answer sets) as it is,
    a dumbo-asp one (program) read by dumbo_test."""
    if "program" not in test:
        return read_test(test | {"case": test.get("case") or test["source"], "template": template.name})
    return dumbo_test(template, test)


def dumbo_test(template: Template, test: dict) -> dict:
    """A dumbo-asp test on the template's own predicates: the facts of its inputs, from the test program without the
    call, renamed back; what it expects on its outputs."""
    call = re.search(rf'__apply_template__\(\s*"{re.escape(template.call)}"(.*?)\)\s*\.', test["program"], re.S)
    pairs = dict(PAIR.findall(call.group(1)))
    setup = DumboTemplate.expand_program(SymbolicProgram.parse(test["program"].replace(call.group(0), "")), prefix="auto")
    model = run(str(setup))["answers"][0]
    facts = [rename_atom(a, {pairs.get(p, p): p}) for p in sorted(names(template.inputs)) for a in model if predicate_of(a) == pairs.get(p, p)]
    back = {pairs.get(o, o): o for o in names(template.outputs)}
    expect = test["expect"]
    found = {"case": f"dumbo-asp {test['source']}", "facts": " ".join(f"{a}." for a in facts), "template": template.name,
             "unsat": expect.get("unsat", False)}
    found |= {k: " ".join(rename_atom(a, back) for a in atoms_of(expect[k]) if predicate_of(a) in back) for k in ("exactly", "contains") if k in expect}
    found |= {"count": {back[p]: n for p, n in expect["count"].items()}} if "count" in expect else {}
    return read_test(found)
