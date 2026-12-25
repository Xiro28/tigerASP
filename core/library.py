"""The library of templates: dumbo-asp's, from its own catalogue (applied as "@dumbo/<name>"), and
core/library/supplementary.yaml, common patterns of ASP from textbooks and guides, applied as "@lib/<name>"): the
agent finds them with search_templates and applies them in its encoding; PLAN reads of them only what each does in plain
words (core/library/plain.yaml). dumbo-asp tests its own; the supplementary ones have tests written for tigerASP
(core/library/supplementary_tests.yaml)."""

import fnmatch
import re
from dataclasses import dataclass, field
from functools import cache, cached_property
from pathlib import Path

import yaml

from core.asp import analyze
from dumbo_asp.primitives.programs import SymbolicProgram
from dumbo_asp.primitives.templates import Template as DumboTemplate
from core.llm import env
from core.templater import applied_templates
from core.validate import read_test


@dataclass
class Template:
    """A template of the library."""

    name: str
    description: str
    code: str
    tests: list[dict] = field(default_factory=list)  # its tests, on its own predicates (the supplementary ones)
    prefix: str = "@dumbo/"  # what its name is applied with: "@dumbo/" (dumbo-asp's), "@lib/" (supplementary)
    source: str = ""  # where its pattern comes from (the supplementary ones)
    topic: str = ""  # its topic in dumbo-asp's catalogue
    interface: tuple = ()  # its predicates in dumbo-asp's catalogue, each with its name, arity, role and meaning
    example: str = ""  # an example of its application, from dumbo-asp's catalogue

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
        """The templates a composite supplementary one applies, in order (its modules); [] for a module."""
        return [] if self.interface else applied_templates(self.code)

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
        if self.interface:
            return [f"{p.name}/{p.arity}" for p in self.interface if p.role == "output"]
        return sorted(s for s in analyze(self.rules).heads if not s.startswith("__"))

    @cached_property
    def inputs(self) -> list[str]:
        """Predicates the template reads and does not define (local __ predicates excluded)."""
        if self.interface:
            return [f"{p.name}/{p.arity}" for p in self.interface if p.role == "input"]
        info = analyze(self.rules)
        return sorted(s for s in info.used - info.heads if not s.startswith("__"))


SUPPLEMENTARY = Path(__file__).resolve().parent / "library" / "supplementary.yaml"  # the supplementary templates
PLAIN = SUPPLEMENTARY.with_name("plain.yaml")  # what each template does, in plain words


@cache
def plain_words() -> dict[str, str]:
    """What each template does in plain words, by its name as applied."""
    return yaml.safe_load(PLAIN.read_text(encoding="utf-8"))


LEFT_OUT_TOPICS = ("utilities", "debugging")  # topics of dumbo-asp's catalogue that do no part of a problem
NO_EFFECT = ("@dumbo/incremental *", "@dumbo/subset-minimal *")  # those that need clingo's incremental mode or its
# preferred answer sets: the runs of tigerASP have neither
FROM_BENCHMARKS = ("@dumbo/tree centroids", "@dumbo/undirected forest", "@dumbo/cells enclosed in grid", "@dumbo/no repeated state",
                   "@dumbo/running total along sequence", "@dumbo/rectangular regions of grid cells")  # written from runs on
# the benchmark's own problems (tiger/generated.py of branch tiger-pydantic-ai): never proposed
TYPICAL = re.compile(r"\s*Typical uses?\b.*?(?:(?<!e\.g)(?<!i\.e)\.(?=\s+[A-Z])|$)|\s*\((?:Masyu|Slitherlink)\b[^)]*\)")  # what names
# the puzzles a template is for, some of them in the benchmark: left out of its description


def load_dumbo() -> list[Template]:
    """dumbo-asp's templates that do a part of a problem, as its catalogue describes them; a family (one template for each
    arity) is one of them, with the code of the smallest."""
    found = []
    for e in DumboTemplate.catalogue_entries():
        if e.topic in LEFT_OUT_TOPICS or e.theories or is_hidden(e.name, NO_EFFECT + FROM_BENCHMARKS):
            continue
        lines = str(DumboTemplate.core_template(e.templates[0])).splitlines()
        code = "\n".join(line for line in lines if not line.startswith(("__template__", "__end__"))) + "\n"
        found.append(Template(e.name.removeprefix("@dumbo/"), TYPICAL.sub("", " ".join(e.description.split())), code,
                              topic=e.topic, interface=e.interface, example=e.example))
    return found


def load_supplementary() -> list[Template]:
    """The supplementary templates, each with its tests."""
    templates = [Template(e["name"], e["description"], e["code"], prefix="@lib/", source=e.get("source", ""))
                 for e in yaml.safe_load(SUPPLEMENTARY.read_text(encoding="utf-8"))]
    tests = yaml.safe_load(SUPPLEMENTARY.with_name("supplementary_tests.yaml").read_text(encoding="utf-8"))
    for t in templates:
        t.tests = [read_test(test | {"case": test.get("case") or test["source"]}) for test in tests if test["template"] == t.name]
    return templates


def load_libraries(supplementary: bool = True) -> list[Template]:
    """dumbo-asp's templates, and the supplementary ones ("@lib/") when supplementary, without those that dumbo-asp has
    under the same name (they stay applicable: other supplementary ones apply them)."""
    dumbo = load_dumbo()
    names = {t.name for t in dumbo}
    return dumbo + ([t for t in load_supplementary() if t.name not in names] if supplementary else [])


TEMPLATES = env("TEMPLATES", "on") != "off"  # the templates of the library ("off", an ablation: neither proposed, nor searched, nor applied)
HIDE_FILE = ".hide_templates"  # the same for one problem folder, one per line (bench: hide_templates in its meta.yaml)


def hidden_patterns(folder: Path | None = None) -> list[str]:
    """The hidden templates: HIDE_TEMPLATES, then the .hide_templates of the folder (lines starting with # are notes)."""
    if not TEMPLATES:
        return ["@*"]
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
