"""The examples the model writes: their form (tiger/arguments.py: name, input, expect), checks on it, how they are
written into a node (the human's are never replaced), and the examples a node kept against its solution."""

import os
import re

import yaml

from tiger import asp, blame, checks, context, lint, state
from tiger.node import EXAMPLES, SUB, Node

MODEL_WRITTEN = "## Examples written by the model: "  # an entry of attempts.md, with their names
NAME = re.compile(r"^[a-z][a-z0-9_]*$")


LISTS = ("contains", "rejects", "all")  # expectations that are lists of outputs (each a set of atoms)


def normalized(expect) -> dict:
    """The expectations as given, with a list expectation given as one string (one output) made a list of it."""
    expect = dict(expect) if isinstance(expect, dict) else {}
    for key in LISTS:
        if isinstance(expect.get(key), str):
            expect[key] = [expect[key]]
    return expect


def expectations(expect: dict) -> dict:
    """The expectations of an example as the model gives them, as they go in NAME.expect.yaml (no empty ones)."""
    expect = normalized(expect)
    found = {}
    for key in ("sat", "models", "optimum", "contains", "rejects", "all", "brave", "cautious", "never"):
        value = expect.get(key)
        if value is None or value == [] or (key in ("brave", "cautious", "never") and not str(value).strip()):
            continue
        found[key] = value
    return found


def _signature(atom: str) -> str:
    name, _, rest = atom.partition("(")
    if not rest:
        return f"{name}/0"
    depth, count = 0, 1
    for ch in rest[:-1]:
        depth += ch in "([{"
        depth -= ch in ")]}"
        count += ch == "," and depth == 0
    return f"{name}/{count}"


def problems(examples: list[dict], inputs: list[str] | None = None, outputs: list[str] | None = None) -> list[str]:
    """What is wrong with each example; with the interface, also facts of predicates that are no input, and
    expected atoms of predicates that are no output."""
    problems = []
    for e in examples:
        name = str(e.get("name", ""))
        if not NAME.match(name):
            problems.append(f"example {name or '(no name)'}: the name must be lowercase letters, digits and _")
        e = dict(e, expect=normalized(e.get("expect")))
        where = "its input"
        try:
            asp.parse_atoms(str(e.get("input", "")))
            for key in LISTS:
                for output in e["expect"].get(key) or []:
                    where = f"its expectation {key} ({str(output)[:80]!r})"
                    asp.parse_atoms(str(output))
            for key in ("brave", "cautious", "never"):
                where = f"its expectation {key}"
                asp.parse_atoms(str(e["expect"].get(key) or ""))
        except ValueError as error:
            hint = " (does every fact end with a period?)" if "unexpected EOF" in str(error) else ""
            problems.append(f"example {name}: {where} is not a set of facts: "
                            f"{str(error).removeprefix('not a set of facts: ')}{hint}")
            continue  # the expectations would report the same error
        if inputs is not None:
            wrong = sorted({_signature(a) for a in asp.parse_atoms(str(e.get("input", "")))} - set(inputs))
            if wrong:
                problems.append(f"example {name}: its input has facts of {', '.join(wrong)}, which "
                                f"{'is' if len(wrong) == 1 else 'are'} no input of this node (its inputs: "
                                f"{', '.join(inputs) or 'none'}): leave them out, or the program cannot read them")
        if outputs is not None:
            said = [a for key in LISTS for o in e["expect"].get(key) or []
                    for a in asp.parse_atoms(o)]
            said += [a for key in ("brave", "cautious", "never")
                     for a in asp.parse_atoms(str(e.get("expect", {}).get(key) or ""))]
            if wrong := sorted({_signature(a) for a in said} - set(outputs)):
                problems.append(f"example {name}: its expectations have atoms of {', '.join(wrong)}, which "
                                f"{'is' if len(wrong) == 1 else 'are'} no output of this node (its outputs: "
                                f"{', '.join(outputs) or 'none'})"
                                + ("" if outputs else ": it is a check, so an example expects only whether its input "
                                   "is accepted (sat true) or rejected (sat false)"))
        expect = expectations(e.get("expect", {}))
        if not expect:
            problems.append(f"example {name}: no expectations")
            continue
        try:
            spec = checks.spec_of_data(expect)
        except ValueError as error:
            problems.append(f"example {name}: {error}")
            continue
        problems += [f"example {name}: expectations that contradict each other: {c}" for c in checks.contradictions(spec)]
    return problems


FACTS_ENV = "TIGER_EXAMPLE_FACTS"
FACTS = 15  # input facts at most, in an example the model writes: a small one, whose expectation is read at a glance
OUTPUTS = 4  # answer sets at most that an example the model writes lists (contains, rejects, all) or counts (models)


def facts_limit() -> int:
    value = os.environ.get(FACTS_ENV, "").strip()
    return int(value) if value.isdigit() and int(value) > 0 else FACTS


def too_big(examples: list[dict]) -> list[str]:
    """Why each example the model wrote is too big to be trusted: an input of more than FACTS facts, or more than
    OUTPUTS answer sets listed or counted. A model-written example is the smallest input that shows one basic
    thing: its expectation is then easy to get right (a wrong example costs more than a missing one)."""
    found, limit = [], facts_limit()
    for e in examples:
        name = str(e.get("name", ""))
        try:
            facts = len(asp.parse_atoms(str(e.get("input", ""))))
        except ValueError:
            continue  # problems() says what is wrong with it
        expect = normalized(e.get("expect"))
        listed = max([len(expect.get(k) or []) for k in LISTS] + [0])
        models = expect.get("models") if isinstance(expect.get("models"), int) else 0
        why = []
        if facts > limit:
            why.append(f"{facts} input facts (at most {limit})")
        if listed > OUTPUTS or models > OUTPUTS:
            why.append(f"{max(listed, models)} answer sets (at most {OUTPUTS})")
        if why:
            found.append(f"example {name}: too big to be sure of, {' and '.join(why)}: an example is the smallest "
                         f"input that shows one basic thing (2 or 3 items), its expectation read at a glance")
    return found


BY_HAND = 6  # input facts at most of a subproblem's example that expects every answer set, a count or an optimum
HAND = ("all", "models", "optimum")  # expectations worked out by enumerating or optimizing by hand


def by_hand(examples: list[dict]) -> list[str]:
    """Why each example of a subproblem expects what is worked out by hand on more than BY_HAND facts: every answer
    set (all), how many (models) or the optimum. That is running the problem in one's head, and easily wrong; an
    answer set it must have (contains), one it must not (rejects) or whether there is one (sat) is checked one
    answer at a time."""
    found = []
    for e in examples:
        try:
            facts = len(asp.parse_atoms(str(e.get("input", ""))))
        except ValueError:
            continue  # problems() says what is wrong with it
        expect = expectations(e.get("expect", {}))
        keys = [k for k in HAND if k in expect]
        if keys and facts > BY_HAND:
            found.append(f"example {e.get('name', '')}: it expects {', '.join(keys)} on {facts} input facts: every "
                         f"answer set, their number or the optimum worked out by hand is easily wrong (at most "
                         f"{BY_HAND} facts for that). Say what is checked one answer at a time: contains (an answer "
                         f"set it must have), rejects (one it must not have), sat; or take a smaller input")
    return found


def broken(node: Node) -> set[str]:
    """The examples of node with errors (lint): the only ones an action may write again."""
    return {i.where.split("/", 1)[1].split(".")[0].split(" ")[0] for i in lint.lint(node)
            if i.level == lint.ERROR and i.where.startswith(f"{EXAMPLES}/")}


def kept(node: Node, examples: list[dict]) -> list[str]:
    """Why each example that write does not write (well formed, but its name is taken) stays as it is: one line
    each, with the facts that stay, so that the model knows the example it runs is not the one it gave."""
    folder = node.path / EXAMPLES
    lines = []
    for e in examples:
        name = str(e.get("name", ""))
        file = folder / f"{name}.in.lp"
        if problems([e], node.inputs, node.outputs) or not file.exists():
            continue
        stored = file.read_text().strip()
        if stored == str(e.get("input", "")).strip() and (folder / f"{name}.expect.yaml").read_text() == \
                yaml.safe_dump(expectations(e.get("expect")), sort_keys=False):
            continue
        trusted = "it is the human's" if node.parent is None else "it is taken from the parent's examples"
        why = (trusted if name not in state.model_written(node) else
               "the solution passes it, and an example is not changed to fit a draft")
        shown = stored if len(stored) <= 300 else stored[:300] + " ..."
        lines.append(f"- {name}: not written again ({why}); it stays: {shown}\n  To test other facts, add them "
                     f"under a new name; run an example by its name (run input \"{name}\") to run what is stored.")
    return lines


def write(node: Node, examples: list[dict]) -> int:
    """Writes the examples that are well formed and whose name is new, or names an example that may be written
    again: one with errors, one kept against the solution, or one the model wrote that the solution fails (it
    may be the wrong one). The human's examples are never replaced. Returns how many; the names are logged."""
    folder = node.path / EXAMPLES
    folder.mkdir(exist_ok=True)
    again = broken(node) | disputed_names(node) | set(state.load(node).contested)
    failing = None  # computed only if needed: it runs the examples
    by_model = state.model_written(node)
    names = []
    for e in examples:
        name = str(e.get("name", ""))
        if problems([e], node.inputs, node.outputs):
            continue
        if (folder / f"{name}.in.lp").exists() and name not in again:
            if name not in by_model:
                continue
            if failing is None:
                failing = {o.example for o in checks.check_all(node) if not o.ok} if node.solution else set()
            if name not in failing:
                continue
        (folder / f"{name}.in.lp").write_text(str(e["input"]).strip() + "\n")
        (folder / f"{name}.expect.yaml").write_text(yaml.safe_dump(expectations(e["expect"]), sort_keys=False))
        names.append(name)
    if names and node.parent is None:
        node.log(MODEL_WRITTEN + ", ".join(names))
        state.update(node, lambda s: setattr(s, "model_written", sorted(set(s.model_written) | set(names))))
    if names and set(names) & set(state.load(node).contested):  # written again: decided
        state.update(node, lambda s: setattr(s, "contested", [n for n in s.contested if n not in names]))
    return len(names)


def disputed_names(node: Node) -> set[str]:
    """The examples kept against a solution: a later examples step may still correct them."""
    return set(state.load(node).disputed)


def disputed(node: Node, names: list[str]) -> list[tuple[checks.Outcome, list[str]]]:
    """The new examples (of names) that the solution fails, with the outputs of its answer sets on them (some):
    it passed all the other examples, so either it or the example is wrong."""
    found = []
    for o in checks.check_all(node):
        if o.example in names and not o.ok:
            example = next(e for e in node.examples if e.name == o.example)
            found.append((o, checks.outputs(node, example.input.read_text(), 5)))
    return found


def counterexamples(node: Node) -> list[blame.Finding]:
    """The findings that blame a subproblem with a counterexample it does not have yet."""
    found = []
    for f in context.findings(node):
        if f.counterexample is None:
            continue
        child = Node(node.path / SUB / f.child)
        if not (child.path / EXAMPLES / f"{f.counterexample['name']}.in.lp").exists():
            found.append(f)
    return found


def write_derived(node: Node, code: str) -> list[str]:
    """Writes into node's subproblems the examples taken from node's trusted examples through code (blame.derive, no
    LLM): they count first in the subproblem (state.derived), as the human's do at the root. One derived again with
    other contents (the code changed) replaces it. Returns what was written."""
    lines = []
    for name, found in blame.derive(node, code, state.human(node), (node.solution or "",)).items():
        child = Node(node.path / SUB / name)
        derived = set(state.load(child).derived)
        folder = child.path / EXAMPLES
        folder.mkdir(exist_ok=True)
        written = []
        for e in found:
            file = folder / f"{e['name']}.in.lp"
            if file.exists() and e["name"] not in derived:
                continue  # a name the model took
            text = str(e["input"]).strip() + "\n"
            expect = yaml.safe_dump(expectations(e["expect"]), sort_keys=False)
            same = file.exists() and file.read_text() == text
            if same and (folder / f"{e['name']}.expect.yaml").read_text() == expect:
                continue
            file.write_text(text)
            (folder / f"{e['name']}.expect.yaml").write_text(expect)
            written.append(e["name"])
        if written:
            state.update(child, lambda s: setattr(s, "derived", sorted(set(s.derived) | set(written))))
            child.log(f"## Examples taken from {node.template_name}'s examples (no LLM): {', '.join(written)}")
            lines.append(f"{child.template_name}: {len(written)} examples taken from this node's examples "
                         f"({', '.join(sorted(written))}): they count first there")
    return lines


def write_counterexamples(node: Node) -> list[str]:
    """Writes into each blamed subproblem the example the node needs from it (no LLM): the subproblem then fails
    it, and is fixed first. Returns what was written."""
    lines = []
    for f in counterexamples(node):
        child = Node(node.path / SUB / f.child)
        name = f.counterexample["name"]
        if write(child, [f.counterexample]):
            child.log(f"## Counterexample from {node.template_name}: {name}\n{f.text}")
            node.log(f"## Counterexample for {child.template_name}: {name}\n{f.text}")
            state.update(node, lambda s: s.counterexamples.setdefault(f.child, []).append(name))
            lines.append(f"{child.template_name}: example {name} ({f.example} of this node)")
    return lines


def example_name(name) -> str:
    """A name as examples have them (lowercase letters, digits and _): "Empty-2x2" is empty_2x2."""
    return re.sub(r"_+", "_", re.sub(r"[^a-z0-9_]", "_", str(name).strip().lower())).strip("_") or str(name)


def add(node: Node, given: list[dict]) -> tuple[list[str], list[str]]:
    """Examples of the agent's own (name, input, expect), written into node as tiger's agent writes them (write: the
    human's are never replaced): the names of those written, and a line for each one that is not (too big, not well
    formed, its name taken)."""
    given = [dict(e, name=example_name(e.get("name", ""))) for e in given if isinstance(e, dict)]
    big = too_big(given) + (by_hand(given) if node.parent is not None else [])
    given = [e for e in given if not any(b.startswith(f"example {e['name']}:") for b in big)]
    lines = big + problems(given, node.inputs, node.outputs)
    before = {e.name: (e.input.read_text(), e.expect.read_text() if e.expect else "") for e in node.examples}
    write(node, given)
    lines += [line.removeprefix("- ") for line in kept(node, given)]
    folder = node.path / EXAMPLES
    names = [e["name"] for e in given if (folder / f"{e['name']}.in.lp").exists()
             and before.get(e["name"]) != ((folder / f"{e['name']}.in.lp").read_text(),
                                          (folder / f"{e['name']}.expect.yaml").read_text())]
    return names, lines
