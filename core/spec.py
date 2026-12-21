"""The plan as a spec (the answer of PLAN), in plain words: the predicates, each with the kind of object of its arguments
and its role, and the requirements, each atomic and named R1, R2, ..., with the piece of the library that does it whole,
when there is one. The code checks it without the LLM (issues): what is wrong comes back to PLAN, said precisely.
After the format of the spec decomposer of the Agentic ASP Solver (its predicate schema and atomic requirements).

Each requirement is one block of rules (core/blocks.py), written in the order of the spec (ordered: each after the
requirements it reads from). A requirement whose block cannot be written right is split (split) into smaller ones,
R3 into R3.1, R3.2, ..., in its place; the spec keeps what each split requirement was."""

import re
from typing import Literal

import clingo
from pydantic import BaseModel, Field

from core.asp import atoms_of, symbol_of

KINDS = ("choice", "derived", "constraint", "optimize", "show")
DEFINES = ("choice", "derived")  # the kinds of requirement whose rules define a predicate
NAME = re.compile(r"^[a-z][A-Za-z0-9_']*$")
NONE = {"", "none", "no", "-", "n/a", "null", "empty"}  # a piece that says there is none


class Predicate(BaseModel):
    """A predicate of the code."""
    name: str = Field(description="its name, as the code writes it: lowercase (e.g. given_by)")
    arguments: list[str] = Field(description="the kind of object of each argument, one capitalized word (e.g. Talk, "
                                             "Person); Int for a number; the same word for arguments of the same kind")
    role: Literal["input", "output", "aux"] = Field(description="input: facts the instances give; output: the solution "
                                                               "the problem asks for; aux: anything else the code needs")
    meaning: str = Field(description="what one of its atoms says, in plain words, naming each argument by its kind, in "
                                     "order (e.g. \"the Talk is given by the Person\")")
    defined_by: list[str] = Field(description="the requirements whose rules choose or derive it (e.g. [\"R2\"]); [] for an input")


class Requirement(BaseModel):
    """An atomic requirement of the problem."""
    id: str = Field(description="R1, R2, ... in the order the code is written: each after those it reads from (the "
                                "requirements a requirement R3 is split into: R3.1, R3.2, ...)")
    kind: Literal["choice", "derived", "constraint", "optimize", "show"] = Field(
        description="choice: what the solution decides; derived: what follows without choosing; constraint: what is "
                    "forbidden; optimize: what is minimized or maximized; show: the output printed")
    text: str = Field(description="the requirement alone, in plain words, with the names of the predicates it is about "
                                  "(e.g. \"two talks given_by the same person are never scheduled at the same hour\")")
    piece: str = Field("", description="the name of a piece of the library that does this requirement whole, as the "
                                        "search gives it; empty when none does")


class Spec(BaseModel):
    """The plan as the framework keeps it (notes/spec.json): the spec, and what each split requirement was."""
    predicates: list[Predicate] = []
    requirements: list[Requirement] = []
    notes: str = ""
    split: dict[str, dict] = {}  # id -> {"kind", "text", "into": [ids]}


def piece_of(requirement) -> str:
    """The piece of a requirement; "" when there is none (also when the model writes "none")."""
    piece = requirement.piece.strip().strip("\"'`")
    return "" if piece.lower() in NONE else piece


def signatures(facts: str) -> set[str]:
    """The predicates of some facts (name/arity); none when they do not parse."""
    control = clingo.Control(["--warn=none"])
    try:
        control.add("base", [], facts)
        control.ground([("base", [])])
    except RuntimeError:
        return set()
    return {f"{name}/{arity}" for name, arity, _ in control.symbolic_atoms.signatures}


def expected_signatures(expected: list) -> set[str]:
    """The predicates of the outputs the instances must give, where they are atoms (not UNSAT, not a checker)."""
    found = set()
    for text in expected:
        try:
            atoms = atoms_of(text) if isinstance(text, str) and text.strip() and text.strip() != "UNSAT" else []
            found |= {f"{s.name}/{len(s.arguments)}" for s in map(symbol_of, atoms)}
        except ValueError:
            continue
    return found


def mentions(spec, requirement) -> list[str]:
    """The predicates of the spec a requirement names in its text."""
    return [p.name for p in spec.predicates if re.search(rf"(?<![\w']){re.escape(p.name)}(?![\w'])", requirement.text)]


def issues(spec, facts: list[str], expected: list, pieces: set[str]) -> list[str]:
    """What is wrong in a spec, each said so that it can be fixed; [] when nothing is. facts: the instances; expected:
    what they must give; pieces: the names of the library's templates (lowercase)."""
    found: list[str] = []
    names = [p.name for p in spec.predicates]
    ids = [r.id for r in spec.requirements]
    found += [f"predicate {n} is declared more than once" for n in sorted({n for n in names if names.count(n) > 1})]
    found += [f"requirement {i} is used more than once" for i in sorted({i for i in ids if ids.count(i) > 1})]
    found += [f"{n} is not a name the code can write: lowercase, letters, digits and _" for n in names if not NAME.match(n)]
    if not spec.requirements:
        found.append("there are no requirements")
    by_id = {r.id: r for r in spec.requirements}
    given = set().union(*map(signatures, facts)) if facts else set()
    for p in spec.predicates:
        signature = f"{p.name}/{len(p.arguments)}"
        if p.role == "input":
            if given and signature not in given:
                found.append(f"input {signature} is not in the instances, which give {', '.join(sorted(given))}")
            if p.defined_by:
                found.append(f"input {signature} is given by the instances: its defined_by must be []")
            continue
        if not p.defined_by:
            found.append(f"{p.role} {signature} is defined by no requirement: name in defined_by the requirements that choose or derive it")
        for i in p.defined_by:
            r = by_id.get(i)
            if r is None:
                found.append(f"{signature} is defined by {i}, which is not a requirement")
            elif r.kind not in DEFINES:
                found.append(f"{signature} is defined by {i}, a {r.kind}: only a choice or a derived requirement defines a predicate")
            elif p.name not in mentions(spec, r):
                found.append(f"{signature} is defined by {i}, but the text of {i} does not name {p.name}")
    inputs = {f"{p.name}/{len(p.arguments)}" for p in spec.predicates if p.role == "input"}
    found += [f"the instances give {s}, which is not an input of the spec" for s in sorted(given - inputs)]
    outputs = {f"{p.name}/{len(p.arguments)}" for p in spec.predicates if p.role == "output"}
    wanted = expected_signatures(expected)
    found += [f"the instances must give {s} (their .expected files), which is not an output of the spec" for s in sorted(wanted - outputs)]
    shown = {n for r in spec.requirements if r.kind == "show" for n in mentions(spec, r)}
    found += [f"output {s} is shown by no requirement of kind show" for s in sorted(outputs) if s.split("/")[0] not in shown]
    for r in spec.requirements:
        if spec.predicates and not mentions(spec, r):
            found.append(f"{r.id} names no predicate of the spec: write it with their names")
        if piece_of(r) and piece_of(r).lower() not in pieces:
            found.append(f"{r.id}: there is no piece {piece_of(r)} in the library (search it, or leave piece empty)")
    used = {n for r in spec.requirements for n in mentions(spec, r) if n not in [p.name for p in spec.predicates if r.id in p.defined_by]}
    found += [f"aux {p.name}/{len(p.arguments)} is used by no requirement but those that define it" for p in spec.predicates
              if p.role == "aux" and p.name not in used]
    return found


def text(spec, notes: str = "") -> str:
    """The spec as the later steps read it (notes/direct.md)."""
    lines = ["## Predicates"]
    for p in spec.predicates:
        defined = f", defined by {', '.join(p.defined_by)}" if p.defined_by else ""
        lines.append(f"- {p.name}({', '.join(p.arguments)}): {p.role}{defined}. {p.meaning}")
    lines.append("\n## Requirements")
    for r in spec.requirements:
        piece = f" [piece: {piece_of(r)}]" if piece_of(r) else ""
        lines.append(f"- {r.id} ({r.kind}): {r.text}{piece}")
    for id, was in (getattr(spec, "split", None) or {}).items():
        lines.append(f"- ({id}, split into {', '.join(was['into'])}: {was['text']})")
    if notes.strip():
        lines.append(f"\n## Notes\n{notes.strip()}")
    return "\n".join(lines)


def depth(id: str) -> int:
    """How many times a requirement comes from a split (R3: 0, R3.1: 1)."""
    return id.count(".")


def reads(spec, requirement) -> set[str]:
    """The requirements a requirement reads from: those that define the predicates its text names."""
    by_name = {p.name: p.defined_by for p in spec.predicates}
    return {d for n in mentions(spec, requirement) for d in by_name.get(n, []) if d != requirement.id}


def ordered(spec):
    """The spec with its requirements in an order where each comes after those it reads from (the order of the spec
    where it allows; a cycle keeps it)."""
    left, done, order = list(spec.requirements), set(), []
    while left:
        ids = {r.id for r in left}
        ready = next((r for r in left if not (reads(spec, r) & ids)), left[0])
        order.append(ready)
        done.add(ready.id)
        left.remove(ready)
    return spec.model_copy(update={"requirements": order})


def split(spec: Spec, id: str, predicates: list, requirements: list) -> Spec:
    """The spec with requirement id replaced, in its place, by smaller requirements, and the predicates they add; a
    predicate id defined is defined by the new choice or derived requirements whose text names it (all of them when
    none does)."""
    spec = spec.model_copy(deep=True)
    old = next(r for r in spec.requirements if r.id == id)
    place = spec.requirements.index(old)
    kept = spec.requirements[:place] + [r.model_copy() for r in requirements] + spec.requirements[place + 1:]
    merged = spec.model_copy(update={"requirements": kept, "predicates": spec.predicates + [p.model_copy() for p in predicates],
                                     "split": spec.split | {id: {"kind": old.kind, "text": old.text, "into": [r.id for r in requirements]}}})
    definers = [r for r in requirements if r.kind in DEFINES]
    for p in merged.predicates:
        if id in p.defined_by:
            naming = [r.id for r in definers if p.name in mentions(merged, r)] or [r.id for r in definers]
            p.defined_by = [d for d in p.defined_by if d != id] + naming
    return merged


def split_issues(id: str, requirements: list, predicates: list, spec: Spec) -> list[str]:
    """What is wrong in a split of requirement id, besides the issues of the spec it makes."""
    found = [f"{r.id} is not a part of {id}: name the parts {id}.1, {id}.2, ..." for r in requirements
             if not re.fullmatch(rf"{re.escape(id)}\.\d+", r.id)]
    if len(requirements) < 2:
        found.append(f"split {id} into two requirements at least, each simpler than {id}")
    names = {p.name for p in spec.predicates}
    found += [f"{p.name} is already a predicate of the spec: add only new ones (aux)" for p in predicates if p.name in names]
    found += [f"{p.name} is new: its role is aux" for p in predicates if p.name not in names and p.role != "aux"]
    return found
