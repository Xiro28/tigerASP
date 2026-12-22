"""The arguments of the tools that take structured data (specify, decompose, add_examples), as Pydantic models: one
definition gives both the JSON schema the model is offered and the validation of what it sends.

Each item is validated on its own (`validate`), so that one malformed subproblem or example is reported and left
out, not the whole call. The expectations of an example are checked by tiger/checks.py (their meaning, not only their
types), so the Expect model is here for the schema only.
"""

import json
import re

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

ATOM = re.compile(r"\s*([a-z_][A-Za-z0-9_']*)\s*\(([^()]*)\)")  # name(A,B), maybe followed by what it means


def signature(text: str) -> str:
    """name/arity from the forms models write: `p/2`, `p(X,Y)`, `p(X,Y): what it means`; anything else as it is (the
    check of the signature then says what is wrong). In nono, two plans were refused for
    `line_filled(L,P): cell at position P of line L is filled`."""
    text = str(text)
    if (found := ATOM.match(text)) and "/" not in text.split(":")[0]:
        arguments = [a for a in found.group(2).split(",") if a.strip()]
        return f"{found.group(1)}/{len(arguments)}"
    return text.split(":")[0].strip() if re.fullmatch(r"\s*[a-z_]\w*/\d+\s*(:.*)?", text, re.S) else text


class Expect(BaseModel):
    """What the answer sets of the program must be on the example's input."""
    sat: bool | None = Field(None, description="false: no answer set")
    models: int | None = Field(None, description="how many answer sets, on the output predicates")
    contains: list[str] | None = Field(None, description=(
        "outputs that must be answer sets; each item is one whole answer set, all its output atoms in one string "
        "(\"run(1,1,2). run(1,4,2).\"): two items are two different answer sets. For single atoms: cautious, brave"))
    rejects: list[str] | None = Field(None, description="outputs that must not be answer sets (each item one whole "
                                                        "answer set, all its output atoms in one string)")
    all: list[str] | None = Field(None, description="exactly these outputs (each item one whole answer set, all its "
                                                    "output atoms in one string)")
    optimum: list[int] | None = Field(None, description="the optimal cost per level, highest first")
    brave: str | None = Field(None, description="atoms true in some answer set")
    cautious: str | None = Field(None, description="atoms true in every answer set")
    never: str | None = Field(None, description="atoms true in no answer set")


class Example(BaseModel):
    name: str
    input: str = Field(description="its input facts")
    expect: Expect = Field(description="what its answer sets must be")


class Part(BaseModel):
    """A part of a node, as decompose names it: a subproblem."""
    model_config = ConfigDict(extra="ignore")
    name: str = Field(description="lowercase letters, digits and _: its template is then PREFIX/NAME")
    title: str = Field("", description="a few words")
    description: str = Field(description="what it must do, in its own terms; a condition taken from this node's text "
                                         "is quoted word for word")
    input: list[str] = Field(default_factory=list, description="signatures name/arity (task/3), given to it as facts")
    output: list[str] = Field(default_factory=list, description="signatures name/arity of what it computes; none "
                                                                "for a check")
    @field_validator("input", "output", mode="before")
    @classmethod
    def _signatures(cls, value):
        return [signature(s) for s in value] if isinstance(value, list) else value

    covers: list[str] = Field(default_factory=list, description="the requirements of the specification it says "
                                                                "whole (R1, R2, ...): every requirement is in some "
                                                                "part; a helper subproblem may say none")
    steps: list[str] = Field(default_factory=list, description=(
        "optional: how you see it done, one sentence a step (a choice, a rule deriving one predicate, a count, a "
        "constraint, a template applied); its session reads them as a suggestion"))


class Term(BaseModel):
    """A predicate of the specification's vocabulary."""
    model_config = ConfigDict(extra="ignore")
    predicate: str = Field(description="name/arity, e.g. edge/2")
    role: str = Field("helper", description="input (given as facts), output (computed), or helper (in between)")
    meaning: str = Field(description="what an atom says, with its arguments: edge(X,Y): a road from X to Y")


class Requirement(BaseModel):
    """A requirement of the specification: one condition of the text, said plainly."""
    model_config = ConfigDict(extra="ignore")
    text: str = Field(description="one sentence, in the words of the vocabulary")
    quote: str = Field(description="the words of the problem's text it comes from, copied exactly (pieces joined "
                                   "with ...)")


class Subproblem(Part):
    meanings: list[str] = Field(default_factory=list, description=(
        "what an atom of each predicate of its input and output says, its arguments in order, one item each: "
        "\"lent(D,B,R): on day D, book B is lent to reader R\". Every predicate this node's text does not describe "
        "needs one: its session reads only its own text, and guesses what it is not told"))
    examples: list[dict] = Field(default_factory=list, max_length=6, description=(
        "optional: up to 6 small and basic ones, in its own predicates, each checking one thing on the smallest input "
        "that shows it (at most 15 facts, at most 4 answer sets), checkable at a glance: an answer set it must have "
        "(contains), one it must not (rejects), whether there is one (sat); every answer set, their number or the "
        "optimum only on at most 6 facts. tiger adds those it can take from this node's examples through code; "
        "without any, its session writes its examples first"))
    brief: str = Field("", description="optional: for the session that solves it, what you know and its text does "
                                       "not say: a reading chosen, a pitfall, the shape this node will give its "
                                       "input, how this node will apply it")
    code: str = Field("", description="optional: a program for it, its first attempt (tested on its examples); with "
                                      "split_program, the rules of this part copied from the current program "
                                      "(predicates may be renamed to the part's own, consistently)")


def schema(model: type[BaseModel], **items: dict) -> dict:
    """The JSON schema of model as a tool's parameter: inline, no titles, an optional field as its plain type (small
    models read anyOf with null poorly). items: the schema of the items of a list field, when the model's says
    nothing (Subproblem.examples are dicts here, Example for the model)."""
    raw = model.model_json_schema()
    defs = raw.pop("$defs", {})

    def clean(node):
        if isinstance(node, list):
            return [clean(n) for n in node]
        if not isinstance(node, dict):
            return node
        if "$ref" in node:
            return clean(defs[node["$ref"].split("/")[-1]] | {k: v for k, v in node.items() if k != "$ref"})
        if "anyOf" in node:
            kinds = [k for k in node["anyOf"] if k.get("type") != "null"]
            if len(kinds) == 1:
                node = {**{k: v for k, v in node.items() if k != "anyOf"}, **kinds[0]}
        return {k: clean(v) for k, v in node.items()  # a title that is a string is an annotation, not a field
                if not (k == "title" and isinstance(v, str)) and not (k == "default" and v in (None, "", []))}

    found = clean(raw)
    for field, item in items.items():
        found["properties"][field]["items"] = item
    found.pop("description", None)
    return found


def _parsed(item):
    """An item, an object given as JSON text read as the object."""
    if isinstance(item, str) and item.strip().startswith("{"):
        try:
            return json.loads(item)
        except ValueError:
            pass
    return item


def validate(model: type[BaseModel], items: list, label: str = "") -> tuple[list[dict], list[str]]:
    """The items that are well formed, as dicts, and a problem for each one that is not ("NAME: field: message")."""
    good, problems = [], []
    if isinstance(items, str):  # in fortress, a list of subproblems sent as JSON text
        try:
            items = json.loads(items)
        except ValueError:
            return [], [f"{label or 'items'}: a list of objects is expected, not text"]
    items = [_parsed(item) for item in (items if isinstance(items, list) else [items])]
    for i, item in enumerate(items or []):
        name = str(item.get("name", "")) if isinstance(item, dict) else ""
        where = name or f"{label or 'item'} {i + 1}"
        if not isinstance(item, dict):
            problems.append(f"{where}: an object is expected")
            continue
        try:
            good.append(model.model_validate(item).model_dump() | {k: v for k, v in item.items()
                                                                   if k not in model.model_fields})
        except ValidationError as e:
            problems += [f"{where}: {'.'.join(map(str, err['loc'])) or 'it'}: {err['msg']}" for err in e.errors()]
    return good, problems


EXAMPLE = schema(Example)
