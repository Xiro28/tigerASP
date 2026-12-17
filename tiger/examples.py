"""The examples the model writes: their form (tiger/arguments.py: name, input, expect), checks on it, how they are
written into a node (the human's are never replaced), and the examples a node kept against its solution."""

import re

import yaml

from tiger import asp, blame, checks, context, lint, state
from tiger.node import EXAMPLES, SUB, Node

MODEL_WRITTEN = "## Examples written by the model: "  # an entry of attempts.md, with their names
NAME = re.compile(r"^[a-z][a-z0-9_]*$")


def expectations(expect: dict) -> dict:
    """The expectations of an example as the model gives them, as they go in NAME.expect.yaml (no empty ones)."""
    found = {}
    for key in ("sat", "models", "optimum", "contains", "rejects", "all", "brave", "cautious", "never"):
        value = expect.get(key)
        if value is None or value == [] or (key in ("brave", "cautious", "never") and not str(value).strip()):
            continue
        found[key] = value
    return found


def problems(examples: list[dict]) -> list[str]:
    problems = []
    for e in examples:
        name = str(e.get("name", ""))
        if not NAME.match(name):
            problems.append(f"example {name or '(no name)'}: the name must be lowercase letters, digits and _")
        try:
            asp.parse_atoms(str(e.get("input", "")))
            for key in ("contains", "rejects", "all"):
                for output in e.get("expect", {}).get(key) or []:
                    asp.parse_atoms(output)
            for key in ("brave", "cautious", "never"):
                asp.parse_atoms(str(e.get("expect", {}).get(key) or ""))
        except ValueError as error:
            problems.append(f"example {name}: {error}")
            continue  # the expectations would report the same error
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


def broken(node: Node) -> set[str]:
    """The examples of node with errors (lint): the only ones an action may write again."""
    return {i.where.split("/", 1)[1].split(".")[0].split(" ")[0] for i in lint.lint(node)
            if i.level == lint.ERROR and i.where.startswith(f"{EXAMPLES}/")}


def write(node: Node, examples: list[dict]) -> int:
    """Writes the examples that are well formed and whose name is new, or names an example that may be written
    again: one with errors, one kept against the solution, or one the model wrote that the solution fails (it
    may be the wrong one). The human's examples are never replaced. Returns how many; the names are logged."""
    folder = node.path / EXAMPLES
    folder.mkdir(exist_ok=True)
    again = broken(node) | disputed_names(node)
    failing = None  # computed only if needed: it runs the examples
    by_model = state.model_written(node)
    names = []
    for e in examples:
        name = str(e.get("name", ""))
        if problems([e]):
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
