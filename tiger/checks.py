"""Checking a solution on the examples of its node. The same checks run under pytest (tiger/pytest_plugin.py), in
`tiger check` and in the feedback given to the agent.

An example is examples/NAME.in.lp (input facts) with its expectations in examples/NAME.expect.yaml, any of:

        sat: true | false                    there is an answer set / there is none
        models: 3 | {min: 1, max: 10}        how many answer sets (distinct on the output predicates)
        contains: [facts, ...]               each is the output of an answer set
        rejects: [facts, ...]                none is the output of an answer set
        all: [facts, ...]                    the outputs of the answer sets are exactly these (enumeration)
        optimum: 7 | [7, 2]                  the optimal cost (one value per priority level, highest first)
        brave: facts                         each atom is true in some answer set
        cautious: facts                      each atom is true in every answer set
        never: facts                         each atom is false in every answer set
        judge: "SCRIPT ARG ..."              an external checker accepts each answer set (up to 2): the Python
                                             script (a path from the root of the tree) gets the args, and the atoms
                                             of the output on stdin, one per line; exit code 0 accepts, else what it
                                             prints says why (tiger bench writes one for the contests' checkers)
        timeout: 60                          seconds for each clingo call of this example (default 20)
    where facts is a text of facts, "cycle(1,2). cycle(2,3)." ("" is the empty output).

Outputs are answer sets projected on the output predicates of the node. When the solution optimizes (weak
constraints, #minimize), "answer set" means optimal answer set everywhere: an expected output must be optimal, a
rejected one may be an answer set that is not optimal, models/all/brave/cautious/never count optimal ones only.
"""

import contextvars
import copy
import functools
import hashlib
import json
import os
import threading
from collections import OrderedDict
import re
import time
import shlex
import subprocess
import tempfile
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

import yaml
from clingo import ast

from tiger import asp
from tiger.node import ACCEPTED, Example, Node
from tiger.templates import CALLED, expand, origins

PROGRESS = contextvars.ContextVar("progress", default=None)  # check_all's progress when its caller gives none: a
# session's display, so that what runs after a tool call is shown (set by the session, for its own tool calls)
PASS, FAIL, ERROR, TIMEOUT, SKIP = "pass", "fail", "error", "timeout", "skip"
KEYS = {"sat", "models", "contains", "rejects", "all", "optimum", "brave", "cautious", "never", "judge", "timeout"}
JUDGED = 2  # answer sets a judge looks at
JUDGE_ROOT_ENV = "TIGER_JUDGE_ROOT"  # the folder of the judge's script, when it is not the root's
JUDGE_TIMEOUT = 120
OPTN = ("--opt-mode=optN",)


@dataclass
class Spec:
    """The expectations of an example."""
    sat: bool | None = None
    models: tuple[int, int | None] | None = None  # (min, max); max None: no bound
    contains: list[list[str]] = field(default_factory=list)
    rejects: list[list[str]] = field(default_factory=list)
    all: list[list[str]] | None = None
    optimum: list[int] | None = None
    brave: list[str] = field(default_factory=list)
    cautious: list[str] = field(default_factory=list)
    never: list[str] = field(default_factory=list)
    judge: list[str] | None = None  # the script and its arguments
    timeout: float = asp.TIMEOUT

    @property
    def empty(self) -> bool:
        return self == Spec(timeout=self.timeout)

    @property
    def rejecting(self) -> bool:
        """Some expectation fails a solution that accepts too much."""
        return (self.sat is False or bool(self.rejects) or self.all is not None or self.optimum is not None
                or bool(self.cautious) or bool(self.never) or (self.models is not None and self.models[1] is not None)
                or self.judge is not None)


@dataclass
class Outcome:
    example: str
    status: str
    reason: str = ""  # the first problem, in a line
    details: list[str] = field(default_factory=list)  # every problem, with what was found
    debug: list[str] = field(default_factory=list)  # the debug messages of its answer set (tiger/debug.py)
    seconds: float = 0.0  # how long its check took (every clingo call of it)
    proven: bool = True  # False: the search did not finish, the best answer set found by then was the one judged

    @property
    def ok(self) -> bool:
        return self.status == PASS

    def text(self) -> str:
        from tiger import debug  # debug imports templates, which imports this module
        head = f"{self.example}: {self.status}" + (f" ({self.reason})" if self.reason else "")
        return "\n".join([head] + [f"  {d}" for d in self.details + debug.shown(self.debug, not self.ok)])


def _facts(value, where: str) -> list[str]:
    if not isinstance(value, str):
        raise ValueError(f"{where}: expected a text of facts, got {value!r}")
    return asp.parse_atoms(value)


def _list(value, where: str) -> list[list[str]]:
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        raise ValueError(f"{where}: expected a list of texts of facts")
    return [_facts(v, f"{where}[{i}]") for i, v in enumerate(value)]


def spec_of(example: Example) -> Spec:
    """The expectations of an example, from NAME.expect.yaml; ValueError when it is not well formed."""
    spec = Spec()
    if example.expect is None:
        return spec
    return spec_of_data(yaml.safe_load(example.expect.read_text()) or {}, example.expect.name)


def spec_of_data(data, where: str = "expect") -> Spec:
    """The expectations of a mapping, as NAME.expect.yaml holds them; ValueError when it is not well formed."""
    spec = Spec()
    if not isinstance(data, dict):
        raise ValueError(f"{where}: expected a mapping of expectations")
    unknown = set(data) - KEYS
    if unknown:
        raise ValueError(f"{where}: unknown expectations {sorted(unknown)} (known: {sorted(KEYS)})")
    if "sat" in data:
        if not isinstance(data["sat"], bool):
            raise ValueError(f"{where}: sat must be true or false")
        spec.sat = data["sat"]
    if "models" in data:
        m = data["models"]
        if isinstance(m, int) and not isinstance(m, bool) and m >= 0:
            spec.models = (m, m)
        elif isinstance(m, dict) and set(m) <= {"min", "max"} and all(isinstance(v, int) and v >= 0 for v in m.values()):
            spec.models = (m.get("min", 0), m.get("max"))
        else:
            raise ValueError(f"{where}: models must be a number or {{min: N, max: M}}")
    spec.contains += _list(data.get("contains", []), f"{where}: contains")
    spec.rejects += _list(data.get("rejects", []), f"{where}: rejects")
    if "all" in data:
        spec.all = _list(data["all"], f"{where}: all")
    if "optimum" in data:
        o = data["optimum"]
        o = [o] if isinstance(o, int) else o
        if not isinstance(o, list) or not all(isinstance(v, int) for v in o):
            raise ValueError(f"{where}: optimum must be a number or a list of numbers")
        spec.optimum = o
    for key in ("brave", "cautious", "never"):
        if key in data:
            setattr(spec, key, _facts(data[key], f"{where}: {key}"))
    if "judge" in data:
        if not isinstance(data["judge"], str) or not data["judge"].strip():
            raise ValueError(f"{where}: judge must be a command: a script and its arguments")
        spec.judge = shlex.split(data["judge"])
    if "timeout" in data:
        spec.timeout = float(data["timeout"])
    return spec


def contradictions(spec: Spec) -> list[str]:
    """Expectations of one example that cannot all hold, whatever the solution."""
    found = []
    shown = lambda output: _facts_text(sorted(output))  # noqa: E731
    outputs = [set(o) for o in spec.contains] + [set(o) for o in spec.all or []]
    some = spec.contains or spec.all or spec.brave or spec.cautious or (spec.models and spec.models[0] > 0)
    if spec.sat is False and (some or spec.judge):
        found.append("sat: false, but other expectations need an answer set")
    if spec.sat is True and spec.models == (0, 0):
        found.append("sat: true, but models: 0")
    if spec.all is not None:
        listed = {frozenset(o) for o in spec.all}
        if spec.models is not None and not (spec.models[0] <= len(listed) <= (spec.models[1] or len(listed))):
            found.append(f"all lists {len(listed)} answer sets, but models says {spec.models[0]}"
                         + (f" to {spec.models[1]}" if spec.models[1] != spec.models[0] else ""))
        found += [f"contains {shown(o)}, which is not in all" for o in spec.contains if frozenset(o) not in listed]
        found += [f"rejects {shown(o)}, which is in all" for o in spec.rejects if frozenset(o) in listed]
        found += [f"brave {a}, but no output in all has it" for a in spec.brave
                  if listed and not any(a in o for o in listed)]
    found += [f"contains and rejects the same output {shown(o)}" for o in spec.contains if o in spec.rejects]
    for a in spec.never:
        holders = [o for o in outputs if a in o]
        if holders:
            found.append(f"never {a}, but an expected answer set has it: {shown(holders[0])}")
    for a in spec.cautious:
        lacking = [o for o in outputs if a not in o]
        if lacking:
            found.append(f"cautious {a}, but an expected answer set lacks it: {shown(lacking[0])}")
    return found


def forcing(atoms: list[str], outputs: list[str]) -> str:
    """Constraints that keep only the answer sets whose output atoms are exactly atoms."""
    lines = [f"__expected({a})." for a in atoms] + [f":- not {a}." for a in atoms]
    for sig in outputs:
        name, arity = asp.signature(sig)
        args = ",".join(f"X{i}" for i in range(arity))
        atom = f"{name}({args})" if arity else name
        lines.append(f":- {atom}, not __expected({atom}).")
    return "\n".join(lines) + "\n"


def outputs(node: Node, facts: str, cap: int) -> list[list[str]]:
    """The outputs of up to cap (optimal) answer sets of node's solution on facts; [] when it does not run."""
    try:
        run = _Run(node, expand(node), facts, asp.TIMEOUT)
        found, _ = run.outputs_of_all(cap)
    except Exception:
        return []
    return sorted(sorted(f) for f in found)


def facts_text(atoms: list[str]) -> str:
    return _facts_text(atoms)


def _facts_text(atoms: list[str]) -> str:
    return " ".join(f"{a}." for a in atoms) if atoms else "(empty)"


class _Failed(Exception):
    def __init__(self, status: str, text: str):
        super().__init__(text)
        self.status = status


def _has_weak_constraints(program: str) -> bool:
    """Whether program has a weak constraint, or #minimize or #maximize."""
    found = []
    try:
        ast.parse_string(program, lambda s: found.append(s.ast_type == ast.ASTType.Minimize),
                         logger=lambda code, message: None)
    except RuntimeError:
        return False  # the first solve reports the error
    return any(found)


DIAGNOSE_CONSTRAINTS = 60  # a program with more constraints is not diagnosed
DIAGNOSE_TIMEOUT = 5.0  # seconds for each clingo call of a diagnosis
QUICK_DIAGNOSIS = 5.0  # seconds for the diagnosis of a timeout in a quick check, and for its grounding profile
FORCED_TIMEOUT = 20.0  # seconds, at most, of the solve with the expected output fixed, after a timeout


def _constraints(program: str) -> tuple[list[str], list[str]]:
    """The statements of program that are not integrity constraints, and those that are (as clingo prints them)."""
    rules: list[str] = []
    constraints: list[str] = []

    def take(s) -> None:
        if s.ast_type == ast.ASTType.Program:
            return
        is_constraint = (s.ast_type == ast.ASTType.Rule and s.head.ast_type == ast.ASTType.Literal
                         and s.head.atom.ast_type == ast.ASTType.BooleanConstant and not s.head.atom.value)
        (constraints if is_constraint else rules).append(str(s))

    ast.parse_string(program, take, logger=lambda code, message: None)
    return rules, constraints


AGGREGATE = re.compile(r"#(?:count|sum\+?|min|max)\s*\{([^{}]*)\}")
VARIABLE = re.compile(r"(?<![\w'\"])[A-Z]\w*")


def _pooled(constraints: list[str]) -> list[str]:
    """For constraints that reject an expected answer set: an aggregate with a variable that occurs only in the
    condition of its elements (not in the tuple, not elsewhere in the rule). The aggregate then pools every value of
    that variable: `#count { C : assign(R,C,V) }` counts the columns of V over all rows together, not per row."""
    said = []
    for c in constraints:
        outside = AGGREGATE.sub(" ", c)
        for inner in AGGREGATE.findall(c):
            for element in inner.split(";"):
                tuple_, _, condition = element.partition(":")
                pooled = sorted(set(VARIABLE.findall(condition)) - set(VARIABLE.findall(tuple_))
                                - set(VARIABLE.findall(outside)))
                if pooled:
                    said.append(f"  note: in `{' '.join(c.split())}`, {', '.join(pooled)} occurs only in the "
                                f"condition of the aggregate: it counts over every {', '.join(pooled)} together. To "
                                f"count per {', '.join(pooled)}, bind it outside the aggregate, with an atom that "
                                f"gives its values.")
                    break
    return said


class _OutOfTime(Exception):
    """The time of a quick check ended in the middle of a diagnosis."""


class _Run:
    """The checks of one example: every clingo call on the program with its input."""

    def __init__(self, node: Node, program: str, facts: str, timeout: float, judged: bool = False,
                 solved: bool = True, quick: float | None = None):
        # quick: the seconds for all the clingo calls of this example together, for an answer that must not wait
        self.deadline = None if quick is None else time.monotonic() + quick
        self.outputs = node.outputs
        self.program, self.facts = program, facts
        self.base = program + "\n" + facts + "\n"
        self.details: list[str] = []
        self.diagnosed = False
        self.weak = _has_weak_constraints(program)
        self.timeout = timeout
        self.problems: list[str] = []
        self.unproven = False  # the first solve timed out on an optimization: its best answer set found stands
        self.horizon: int | None = None  # of an incremental program: every check after the first is at its horizon
        self.accepted: list[str] | None = None  # the output of the first answer set the judge accepted
        self.debug: list[str] = []
        if not solved:  # for a diagnosis only (a timeout): no first answer set
            self.first, self.optimizing, self.optimum, self.sample = asp.Result("TIMEOUT"), False, None, None
            return
        self.first = self.solve("", best_found=judged)  # an (optimal) answer set, or none
        self.horizon = self.first.horizon
        self.optimizing = self.first.optimizing
        best = self.first.optimal[0] if self.first.status == "SAT" else None
        self.optimum = best.cost if best and self.optimizing else None
        self.sample = asp.project(best.atoms, self.outputs) if best else None
        from tiger import debug
        self.debug = debug.messages(best.atoms) if best else []

    def left(self, seconds: float) -> float:
        """seconds, or what is left of the example's time when that is less (never under a second)."""
        return seconds if self.deadline is None else min(seconds, max(round(self.deadline - time.monotonic(), 1), 1.0))

    def solve(self, extra: str, models: int = 1, options: tuple[str, ...] = (), best_found: bool = False) -> asp.Result:
        """best_found: a timeout of a program that optimizes gives the best answer set found so far (taken as optimal,
        and said so), for a judge that does not require the optimum."""
        seconds = self.left(self.timeout)
        result = asp.solve(self.base + extra, models, seconds, OPTN + options, horizon=self.horizon)
        if result.status == "ERROR":
            raise _Failed(ERROR, result.error)
        if result.status == "TIMEOUT" and best_found and result.models:
            best = min(result.models, key=lambda m: m.cost)
            self.unproven = True
            self.details.append(f"not proven optimal within {round(seconds, 1):g}s: the best answer set found (cost "
                                f"{best.cost}) is the one judged")
            return asp.Result("SAT", [asp.Model(best.atoms, best.cost, True)], result.messages)
        if result.status == "TIMEOUT":
            raise _Failed(TIMEOUT, result.error)
        return result

    def fail(self, text: str, details: list[str] | None = None) -> None:
        self.problems.append(text)
        self.details += details or []

    def why_not(self, output: list[str] | None) -> list[str]:
        """Why the program has no answer set with output (with none at all, for None): the constraints that reject
        it, or else what the other rules do. What the model would find by running parts of its program."""
        if self.diagnosed:
            return []  # once per example: it costs a solve per constraint
        self.diagnosed = True
        try:
            return self._why_not(output)
        except _OutOfTime:
            return []

    def _try(self, text: str, models: int, seconds: float, *args, **options) -> asp.Result:
        """A solve of a diagnosis. In a quick check, one stopped by the time ends the diagnosis: it tells nothing."""
        result = asp.solve(text, models, self.left(seconds), *args, **options)
        if result.status == "TIMEOUT" and self.deadline is not None:
            raise _OutOfTime
        return result

    def _why_not(self, output: list[str] | None) -> list[str]:
        try:
            rules, constraints = _constraints(self.program)
        except RuntimeError:
            return []
        if not constraints or len(constraints) > DIAGNOSE_CONSTRAINTS:
            return []
        wanted = "" if output is None else forcing(output, self.outputs)
        timeout = min(self.timeout, DIAGNOSE_TIMEOUT)

        def possible(kept: list[str]) -> bool | None:
            text = "\n".join(rules + kept) + "\n" + self.facts + "\n" + wanted
            result = self._try(text, 1, timeout, OPTN, horizon=self.horizon)
            return {"SAT": True, "UNSAT": False}.get(result.status)

        what = "the expected answer set" if output is not None else "an answer set"
        relaxed = self._try("\n".join(rules) + "\n" + self.facts + "\n" + wanted, 1, timeout, OPTN, horizon=self.horizon)
        if relaxed.status == "SAT" and not self.debug:  # the rules alone, on what the example expects: the
            from tiger import debug  # assertions they break (a helper wrong on the expected grid)
            self.debug = [f"{m} (with {what}, without the constraints)"
                          for m in debug.messages(relaxed.optimal[0].atoms)]
        if not possible([]):
            if output is None:
                return ["why: even without any constraint (`:- ...`) there is no answer set: the other rules "
                        "(choices, definitions) are contradictory on this input"]
            return [f"why: even without any constraint (`:- ...`) the other rules (choices, definitions) cannot "
                    f"produce {what}"] + self._forced(rules, output, timeout)
        culprits = [c for i, c in enumerate(constraints) if possible(constraints[:i] + constraints[i + 1:])]
        if culprits:
            return [f"why: {what} is rejected only by "
                    + ("this constraint" if len(culprits) == 1 else "each of these constraints") + " (without it, "
                    + ("it is an answer set" if output is not None else "there is one") + "):"] + \
                   [f"  {c}" for c in culprits] + _pooled(culprits)
        alone = [c for c in constraints if possible([c]) is False]
        if alone:  # several reject it: each of these does on its own (in latin_diagonal, the two counts per row and
            # per column with the row unbound: the model ran the expected grid for 30 calls without seeing which)
            return [f"why: {what} breaks several constraints; each of these rejects it on its own (with the "
                    f"choices and definitions, without the other constraints):"] + [f"  {c}" for c in alone] \
                + _pooled(alone)
        return [f"why: {what} breaks several constraints (removing any one of them is not enough)"]

    def _forced(self, rules: list[str], output: list[str], timeout: float) -> list[str]:
        """Without constraints, what keeps the rules from producing output: atoms never derived, or atoms forced."""
        base = "\n".join(rules) + "\n" + self.facts + "\n"
        brave = self._try(base, 0, timeout, OPTN + ("--enum-mode=brave",), horizon=self.horizon)
        if brave.status != "SAT":
            return []
        derivable = set(brave.optimal[-1].atoms)
        never = [a for a in output if a not in derivable]
        if never:
            return [f"  never derived by any rule: {_facts_text(never)}",
                    "  so the constraints are not the cause: the rules that derive or choose these atoms (and the "
                    "helper predicates in their bodies) never produce them on this input"]
        pinned = self._try(base + "".join(f":- not {a}.\n" for a in output), 1, timeout, OPTN, horizon=self.horizon)
        if pinned.status == "SAT":
            extra = sorted(set(asp.project(pinned.optimal[0].atoms, self.outputs)) - set(output))
            if extra:
                return [f"  with all of its atoms, the rules also derive: {_facts_text(extra[:20])}"
                        + (" ..." if len(extra) > 20 else "")]
        return ["  its atoms cannot all be true together under the rules"]

    def timed_out(self, expected: list[str], source: str) -> list[str]:
        """After a timeout: is the expected answer set (its output atoms fixed by constraints, no enumeration) an
        answer set of the program? Yes: the search space holds it and the rules accept it, finding it is what takes
        the time. No: the constraints that reject it (why_not), so the example would fail with any time."""
        seconds = round(self.left(min(self.timeout, FORCED_TIMEOUT)), 1)
        forced = asp.solve(self.base + forcing(expected, self.outputs), 1, seconds, ("--opt-mode=ignore",))
        if forced.status == "SAT":
            return [f"with its output fixed to {source}, the program has it as an answer set: the rules generate "
                    f"it and the constraints accept it. What takes the time is finding one: help the search (cut "
                    f"choices that another one as good replaces, break symmetries, tighten domains), the meaning of "
                    f"the rules is right"]
        if forced.status == "UNSAT":
            return [f"with its output fixed to {source}, the program has no answer set: it is not an answer set of "
                    f"the program, so with more time this example would still fail"] + self.why_not(expected)
        if forced.status == "TIMEOUT":
            return [f"even with its output fixed to {source}, clingo does not finish within {seconds:g}s: the "
                    f"grounding, or the search of the other atoms, is what costs"]
        return []

    def sample_text(self) -> str:
        if self.sample is None:
            return "there is no answer set at all"
        return "an answer set" + (" (optimal)" if self.optimizing else "") + f" has: {_facts_text(self.sample)}"

    def sat(self, expected: bool) -> None:
        found = self.first.status == "SAT"
        if found != expected:
            if found:
                self.fail("expected no answer set; " + self.sample_text())
            else:
                self.fail("expected an answer set, found none", self.why_not(None))

    def optimum_is(self, expected: list[int]) -> None:
        if self.first.status != "SAT":
            self.fail(f"expected optimum {expected}, but there is no answer set")
        elif not self.optimizing and not self.weak:
            self.fail(f"expected optimum {expected}, but the solution does not optimize")
        elif not self.optimizing:
            # the weak constraints are all gone after grounding, as none applies to this input: the cost is 0,
            # which clingo reports as no cost at all
            if any(expected):
                self.fail(f"expected optimum {expected}, found 0: no weak constraint applies to this input")
        elif self.optimum != expected:
            self.fail(f"expected optimum {expected}, found {self.optimum}")

    def contains(self, output: list[str]) -> None:
        result = self.solve(forcing(output, self.outputs))
        if result.status == "UNSAT":
            missing = sorted(set(output) - set(self.sample or []))
            extra = sorted(set(self.sample or []) - set(output))
            diff = f"; missing: {_facts_text(missing)}; not expected: {_facts_text(extra)}" if self.sample is not None else ""
            hint = ""
            if self.sample is not None and output and not missing and extra:  # a part of an answer set, not a whole
                hint = (". An output is a whole answer set (all its output atoms in one string, \"a(1). b(2).\"), "
                        "not some atoms of it: put them all in one item, or use cautious (atoms in every answer set) "
                        "or brave (in some)")
            self.fail(f"not an answer set: {_facts_text(output)}  [{self.sample_text()}{diff}]{hint}",
                      self.why_not(output))
        elif self.optimizing:
            cost = result.optimal[0].cost
            if cost != self.optimum:
                self.fail(f"an answer set, but not optimal (cost {cost}, optimum {self.optimum}): {_facts_text(output)}")

    def rejects(self, output: list[str]) -> None:
        result = self.solve(forcing(output, self.outputs))
        if result.status == "SAT" and (not self.optimizing or result.optimal[0].cost == self.optimum):
            self.fail(f"an answer set, expected to be rejected: {_facts_text(output)}")

    def outputs_of_all(self, cap: int) -> tuple[set[frozenset[str]], bool]:
        """The distinct outputs of the (optimal) answer sets, up to cap of them; and whether there may be more."""
        if self.first.status != "SAT":
            return set(), False
        if not self.outputs:
            return {frozenset()}, False
        projection = "".join(f"#project {n}/{a}.\n" for n, a in map(asp.signature, self.outputs))
        result = self.solve(projection, cap, ("--project",))
        found = {frozenset(asp.project(m.atoms, self.outputs)) for m in result.optimal}
        return found, len(found) >= cap

    def models(self, low: int, high: int | None) -> None:
        found, more = self.outputs_of_all((high if high is not None else low) + 1)
        n = len(found)
        if n < low or (high is not None and n > high):
            wanted = f"{low}" if low == high else f"between {low} and {high}" if high is not None else f"at least {low}"
            self.fail(f"expected {wanted} answer sets, found {n}{' or more' if more else ''}")

    def all_are(self, expected: list[list[str]]) -> None:
        # one more than expected is enough: if clingo finds it, it is one not expected
        found, _ = self.outputs_of_all(len(expected) + 1)
        wanted = {frozenset(e) for e in expected}
        if not found:
            self.fail(f"the program has no answer set: {len(expected)} expected",
                      self.why_not(sorted(expected[0])) if expected else [])
            return
        more = len(found) > len(expected)
        has = f"{len(found)}{'+' if more else ''}"
        if more:  # the first problem: too many; an expected one may be among those not enumerated
            self.fail(f"too many answer sets: {has}, where {len(expected)} expected (a constraint is missing or too "
                      f"weak); one not expected: {_facts_text(sorted(next(iter(found - wanted))))}")
        for e in [sorted(e) for e in wanted - found]:
            if more and self.solve(forcing(e, self.outputs)).status == "SAT":
                continue  # an answer set too, not among those enumerated
            self.fail(f"missing: an expected answer set the program does not have (it has {has}): {_facts_text(e)}",
                      self.why_not(e))
        for e in [sorted(e) for e in found - wanted][1 if more else 0:]:
            self.fail(f"an answer set not expected: {_facts_text(e)}")

    def to_judge(self) -> list[list[str]]:
        """The outputs a judge looks at: up to JUDGED distinct ones, or the best found when the optimum was not proven."""
        if self.unproven:
            found = {frozenset(asp.project(self.first.models[0].atoms, self.outputs))}
        else:
            try:
                found, _ = self.outputs_of_all(JUDGED)
            except _Failed as e:
                if e.status != TIMEOUT or self.deadline is None:
                    raise
                found = {frozenset(self.sample)}  # the quick check has no time for the others: the first one is judged
        return sorted(sorted(o) for o in found)

    def judged(self, command: list[str], root) -> None:
        """Every (optimal) answer set, up to JUDGED, accepted by the judge: a script under root, with the atoms of the
        output on stdin, one per line. When the optimum was not proven in time, the best answer set found."""
        found = self.to_judge()
        if not found:
            self.fail("the judge needs an answer set: there is none", self.why_not(None))
            return
        for output in found:
            verdict = judge_output(command, root, output)
            if verdict is None:
                self.fail(f"the judge did not finish in {JUDGE_TIMEOUT}s")
                return
            if not verdict[0]:
                self.fail(f"the judge rejects an answer set: {verdict[1]}",
                          [f"the answer set: {_facts_text(output)[:1500]}"])
                return
            if self.accepted is None:
                self.accepted = output

    def consequences(self, mode: str, atoms: list[str]) -> None:
        if self.first.status != "SAT":
            self.fail(f"{mode}: there is no answer set")
            return
        result = self.solve("", 0, (f"--enum-mode={'cautious' if mode == 'cautious' else 'brave'}",))
        final = set(result.optimal[-1].atoms) if result.optimal else set()
        if mode == "brave":
            wrong = [a for a in atoms if a not in final]
            text = "false in every answer set"
        elif mode == "cautious":
            wrong = [a for a in atoms if a not in final]
            text = "false in some answer set"
        else:
            wrong = [a for a in atoms if a in final]
            text = "true in some answer set"
        if wrong:
            self.fail(f"{mode}: {text}: {_facts_text(wrong)}")


def expected_output(node: Node, example: Example, spec) -> tuple[list[str], str] | None:
    """An answer set the example expects (its output atoms), and where it comes from: the first of contains, else of
    all; for a judged example, one the judge accepted before (ACCEPTED). None when there is none."""
    if spec.contains:
        return sorted(spec.contains[0]), "the answer set the example expects (contains)"
    if spec.all:
        return sorted(spec.all[0]), "an answer set the example expects (all)"
    kept = node.path / ACCEPTED / f"{example.name}.lp"
    if spec.judge is not None and kept.exists():
        try:
            return asp.parse_atoms(kept.read_text()), "an answer set the judge accepted for this example before"
        except ValueError:
            return None
    return None


def _keep_accepted(node: Node, example: Example, output: list[str]) -> None:
    """The output the judge accepted for an example of the node (not a holdout instance: never in the node)."""
    if example.input.parent != node.path / "examples":
        return
    folder = node.path / ACCEPTED
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{example.name}.lp").write_text("".join(f"{a}.\n" for a in output))


def _timeout_details(node: Node, example: Example, program: str, facts: str, spec, timeout: float,
                     quick: float | None = None) -> list[str]:
    """After a timeout of an example: whether its expected answer set is one of the program (_Run.timed_out)."""
    if asp.incremental(program):  # its horizon unknown: the expected output cannot be fixed at a step
        return []
    found = expected_output(node, example, spec)
    if found is None:
        return []
    run = _Run(node, program, facts, timeout, solved=False, quick=quick)
    return run.timed_out(*found)


def check(node: Node, example: Example, program: str | None = None, timeout: float | None = None,
          diagnose: bool = True, quick: float | None = None) -> Outcome:
    """Check one example, on the expanded solution of node (or on program, already expanded); diagnose: after a
    timeout, whether its expected answer set is one of the program. quick: the seconds for the whole check, instead of
    a time for each clingo call (a diagnosis has QUICK_DIAGNOSIS more)."""
    try:
        spec = spec_of(example)
        facts = example.input.read_text()
        asp.parse_atoms(facts)
    except ValueError as e:
        return Outcome(example.name, ERROR, f"bad example: {e}")
    if spec.empty:
        return Outcome(example.name, SKIP, "no expectations")
    if program is None:
        if node.solution is None:
            return Outcome(example.name, SKIP, "no solution.lp")
        try:
            program = expand(node)
        except Exception as e:
            return Outcome(example.name, ERROR, f"template expansion: {e}")
    try:
        run = _Run(node, program, facts, timeout or spec.timeout,
                   judged=spec.judge is not None and spec.optimum is None,  # a judge: the optimum not required
                   quick=quick)
        if spec.sat is not None:
            run.sat(spec.sat)
        if spec.optimum is not None:
            run.optimum_is(spec.optimum)
        for output in spec.contains:
            run.contains(output)
        for output in spec.rejects:
            run.rejects(output)
        if spec.models is not None:
            run.models(*spec.models)
        if spec.all is not None:
            run.all_are(spec.all)
        for mode in ("brave", "cautious", "never"):
            if getattr(spec, mode):
                run.consequences(mode, getattr(spec, mode))
        if spec.judge is not None:
            run.judged(spec.judge, node.root.path)
            if run.accepted is not None and not run.problems:
                _keep_accepted(node, example, run.accepted)
    except _Failed as e:
        details = str(e).splitlines()[1:]
        if e.status == TIMEOUT and diagnose:
            details += _timeout_details(node, example, program, facts, spec, timeout or spec.timeout,
                                        None if quick is None else QUICK_DIAGNOSIS)
        return Outcome(example.name, e.status, str(e).splitlines()[0] if str(e) else e.status, details)
    if run.problems:
        return Outcome(example.name, FAIL, run.problems[0], run.problems[1:] + run.details, run.debug)
    return Outcome(example.name, PASS, debug=run.debug, proven=not run.unproven)


def judged_answer(node: Node, example: Example, codes: list[str]) -> list[str] | None:
    """The output of an answer set that the judge of example accepts, from the first of codes (programs of node,
    as written) that passes the example; None when the example has no judge, or none of them passes it. What a
    judged example expects, as a concrete answer set (blame.derive takes the subproblems' examples from it)."""
    try:
        spec = spec_of(example)
    except ValueError:
        return None
    if spec.judge is None:
        return None
    facts = example.input.read_text()
    for code in [c for c in codes if c and c.strip()]:
        try:
            program = expand(node, code)
        except Exception:
            continue
        if not check(node, example, program).ok:
            continue
        try:
            run = _Run(node, program, facts, spec.timeout, judged=spec.optimum is None)
        except _Failed:
            continue
        if run.first.status != "SAT":
            continue
        if run.unproven:
            return sorted(asp.project(run.first.models[0].atoms, node.outputs))
        found, _ = run.outputs_of_all(JUDGED)
        if found:
            return sorted(sorted(found, key=sorted)[0])  # the first judged (Run.judged judges them sorted)
    return None


def expansion_error(code: str) -> str:
    """What a failed expansion is: the program's own syntax (it does not parse, templates aside) or the templates."""
    from tiger import templates  # templates imports this module
    try:
        templates.statements(code)
    except ValueError:
        return "syntax error in the program itself (not in a template)"
    return "template expansion"


REMEMBERED = 64  # the checks kept in the process: the same program on the same examples is not run again
_remembered: OrderedDict[str, list] = OrderedDict()
_remembered_lock = threading.Lock()


def _check_key(node: Node, examples: list[Example], program: str, code: str, timeout, holdout: bool,
               until_failure: bool, quick: float | None = None) -> str:
    """What a check's outcomes depend on: the program as run, the examples (inputs and expectations), the problem
    text (its defaults), the time limit and the largest horizon."""
    digest = hashlib.sha256(repr((str(node.path), timeout, quick, holdout, until_failure, asp.max_steps(),
                                  os.environ.get(JUDGE_ROOT_ENV), _checker_version())).encode())
    root = Path(os.environ.get(JUDGE_ROOT_ENV) or node.root.path)  # a judge changed: its outcomes too
    for judge in [root / "judge.py", *sorted((root / ".judge").glob("*.py"))]:
        if judge.is_file():
            digest.update(judge.name.encode() + judge.read_bytes())
    digest.update(program.encode() + b"\0" + code.encode() + b"\0")
    problem = node.path / "problem.md"
    if problem.exists():
        digest.update(problem.read_bytes())
    for e in examples:
        for f in (e.input, e.expect):
            digest.update(e.name.encode() + b"\0" + (f.read_bytes() if f is not None and f.exists() else b"-"))
    return digest.hexdigest()


def forget_checks() -> None:
    with _remembered_lock:
        _remembered.clear()


HOLDOUT_KEPT = "holdout.json"  # in an attempt's folder: the holdout's outcomes on its code, status and time only
EXAMPLES_KEPT = "checks.json"  # in an attempt's folder: the examples' outcomes on its code, whole


@functools.cache
def _checker_version() -> str:
    """What checks with the same program and examples depend on besides: clingo, dumbo-asp and tiger's own code
    that checks (a check kept on disk by another version is run again)."""
    from importlib.metadata import version
    digest = hashlib.sha256(f"{version('clingo')} {version('dumbo-asp')}".encode())
    here = Path(__file__).parent
    for name in ("checks.py", "asp.py", "templates.py", "testblocks.py", "debug.py", "lint.py"):
        if (here / name).exists():
            digest.update((here / name).read_bytes())
    return digest.hexdigest()[:16]


def _attempt_of(node: Node, code: str):
    from tiger import attempts  # attempts imports this module
    return next((a for a in reversed(attempts.all_of(node)) if attempts.same(a.code, code)), None)


def _kept(node: Node, code: str, key: str, holdout: bool = True) -> list["Outcome"] | None:
    attempt = _attempt_of(node, code)
    file = attempt.path / (HOLDOUT_KEPT if holdout else EXAMPLES_KEPT) if attempt is not None else None
    try:
        data = json.loads(file.read_text()) if file is not None and file.exists() else {}
    except (OSError, ValueError):
        return None
    found = data.get(key)
    if not found:
        return None
    try:
        return [Outcome(**o) for o in found] if not holdout else \
            [Outcome(o["example"], o["status"], seconds=o.get("seconds", 0.0),
                     proven=o.get("proven", True)) for o in found]
    except TypeError:  # kept by a version whose outcomes had other fields
        return None


def _keep(node: Node, code: str, key: str, outcomes: list["Outcome"], holdout: bool = True) -> None:
    """The outcomes, kept with the attempt of code (a run of tiger later reads them): the examples' whole; the
    holdout's status and time only (a failure's details may say what an instance expects, and the holdout is never
    shown to the agent)."""
    attempt = _attempt_of(node, code)
    if attempt is None:
        return
    file = attempt.path / (HOLDOUT_KEPT if holdout else EXAMPLES_KEPT)
    try:
        data = json.loads(file.read_text()) if file.exists() else {}
    except (OSError, ValueError):
        data = {}
    data = {k: v for k, v in data.items() if k == key or len(data) < 8}  # a few keys: the latest kept
    data[key] = [{"example": o.example, "status": o.status, "seconds": round(o.seconds, 3),
                  "proven": o.proven} if holdout else asdict(o)
                 for o in outcomes]
    temporary = file.with_name(f".{file.name}.{os.getpid()}.{threading.get_ident()}")
    temporary.write_text(json.dumps(data))
    os.replace(temporary, file)


_running: dict[str, threading.Event] = {}  # the checks running now, by key: the same one asked waits for it


def holdout_ahead(node: Node, code: str) -> None:
    """The holdout checked on code in the background, now that it passes every example: kept for the end of the
    session and for tiger status, so that they need not wait for it. Nothing of it reaches the agent."""
    if not node.holdout:
        return
    threading.Thread(target=lambda: check_all(node, code=code, holdout=True, progress=lambda *args: None),
                     name="holdout ahead", daemon=True).start()


def check_all(node: Node, timeout: float | None = None, code: str | None = None, holdout: bool = False,
              progress=None, until_failure: bool = False, fresh: bool = False,
              quick: float | None = None) -> list[Outcome]:
    """Every example (with holdout: every holdout instance), on node's solution (or on code, as if it were it).
    progress(event, name): "start" and "done" of each example (done with its outcome as a third argument), and
    "profile" when the grounding of a timed-out example is profiled: for a display that shows what runs.
    until_failure: one example at a time, up to the first that fails (its outcomes only: whether the program passes
    every example, as fast as it can be told). The same check asked again in the process is not run again; one kept
    on disk with an attempt neither (the holdout's even with a timeout: the end of a session and tiger status need
    not wait for it again), except with fresh, when it had a timeout (a score: maybe the machine's load then).
    quick: the seconds for the whole check of each example, for an answer the agent waits for (check)."""
    tell = progress or PROGRESS.get() or (lambda *args: None)
    examples = node.holdout if holdout else node.examples
    code = node.solution if code is None else code
    if code is None:
        return [Outcome(e.name, SKIP, "no solution.lp") for e in examples]
    try:
        program = expand(node, code)
    except Exception as e:
        return [Outcome(e_.name, ERROR, f"{expansion_error(code)}: {e}") for e_ in examples]
    from tiger import debug  # at check time only: an input of a template call with no facts
    program += "\n" + debug.call_checks(node, code)
    key = _check_key(node, examples, program, code, timeout, holdout, until_failure, quick)
    while True:
        with _remembered_lock:
            known = _remembered.get(key)
            if known is not None:
                _remembered.move_to_end(key)
                break
            running = _running.get(key)
            if running is None:
                _running[key] = threading.Event()
                break
        running.wait()  # the same check, running in another thread: its outcomes
    if (known is None and not until_failure and (kept := _kept(node, code, key, holdout)) is not None
            and not (fresh and any(o.status == TIMEOUT for o in kept))):  # fresh: a timeout kept is checked again
        known = kept
        with _remembered_lock:
            _remembered[key] = copy.deepcopy(known)
            _running.pop(key).set()
    if known is not None:
        for o in known:
            tell("start", o.example)
            tell("done", o.example, o)
        return copy.deepcopy(known)
    try:
        outcomes = _check_all(node, examples, program, code, timeout, holdout, tell, until_failure, quick)
    except BaseException:
        with _remembered_lock:
            _running.pop(key).set()
        raise
    if not until_failure and (holdout or not any(o.status == TIMEOUT for o in outcomes)):  # an example's timeout:
        _keep(node, code, key, outcomes, holdout)  # maybe the machine's load, and the agent would read it
    with _remembered_lock:
        _remembered[key] = copy.deepcopy(outcomes)
        while len(_remembered) > REMEMBERED:
            _remembered.popitem(last=False)
        _running.pop(key).set()
    return outcomes


def _check_all(node: Node, examples: list[Example], program: str, code: str, timeout: float | None, holdout: bool,
               tell, until_failure: bool, quick: float | None = None) -> list[Outcome]:
    from tiger import lint  # lint imports this module
    # a recursion lint suspects of growing without bound: its note says why if it times out (no profile, no test
    # blocks then), but it gets its whole time: a walk that cannot go round a cycle ends, and lint cannot tell
    endless = bool(lint.unbounded_recursion(code))
    def one(e: Example) -> Outcome:
        tell("start", e.name)
        began = time.monotonic()
        outcome = check(node, e, program, timeout, diagnose=not holdout, quick=quick)
        outcome.seconds = time.monotonic() - began
        tell("done", e.name, outcome)
        return outcome

    if until_failure:
        outcomes = []
        for e in examples:
            outcomes.append(one(e))
            if not (outcomes[-1].ok or outcomes[-1].status == SKIP):
                return outcomes
        if not endless:
            from tiger import testblocks
            outcomes += testblocks.run_written(node, code, timeout)
        return outcomes
    if len(examples) < 2 or PARALLEL < 2:
        outcomes = [one(e) for e in examples]
    else:
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(min(PARALLEL, len(examples))) as pool:  # each clingo call is a process of its own
            outcomes = list(pool.map(one, examples))
    if not holdout and not endless and (slow := next((o for o in outcomes if o.status == TIMEOUT), None)):
        # where the grounding goes, on the first example that timed out: once per check, for the model
        given = next(e for e in examples if e.name == slow.example)
        tell("profile", slow.example)
        seconds = min(asp.PROFILE_SECONDS, timeout or spec_of(given).timeout or asp.PROFILE_SECONDS,
                      asp.PROFILE_SECONDS if quick is None else QUICK_DIAGNOSIS)
        slow.details += asp.profile(program + "\n" + given.input.read_text() + "\n", seconds, code,
                                    origins(node, code)).lines()
    elif not holdout and not endless:
        _warn_slow(examples, outcomes, program, timeout, tell, code, lambda: origins(node, code))
    if not holdout and not endless:  # the test blocks written in the solution, dumbo-asp's: checks too
        from tiger import testblocks
        outcomes += testblocks.run_written(node, code, timeout or quick)
    return outcomes


SLOW_SHARE = 0.25  # a passing example whose check takes this share of its time limit is a warning
BLOWUP = 50  # ground rules per atom of a head predicate: the rules deriving it join values independent of each other
BLOWUP_RULES = 100_000  # ... when they are this many at least
SLOW = "slow:"  # the start of the warning, a detail of the passing example


def _warn_slow(examples: list[Example], outcomes: list[Outcome], program: str, timeout: float | None, tell,
               code: str = "", where=lambda: {}) -> None:
    """A passing example near its time limit: the instances a program is scored on can be larger, and time out
    there. The slowest such example gets a warning: its grounding profile when some predicate has far more ground
    rules than atoms, else the time alone (the search)."""
    passed = [o for o in outcomes if o.ok and o.seconds > 0]
    slowest = max(passed, key=lambda o: o.seconds, default=None)
    if slowest is None:
        return
    given = next(e for e in examples if e.name == slowest.example)
    limit = timeout or spec_of(given).timeout
    if slowest.seconds < SLOW_SHARE * limit:
        return
    tell("profile", slowest.example)
    found = asp.profile(program + "\n" + given.input.read_text() + "\n", min(asp.PROFILE_SECONDS, limit), code, where())
    took = f"{SLOW} it passes, but its check took {slowest.seconds:.0f}s against a limit of {limit:g}s per clingo call"
    if heavy := found.heavy(BLOWUP, BLOWUP_RULES):
        slowest.details.append(
            f"{took}, and its grounding blows up: {heavy}. The instances the program is scored on can be larger, "
            f"and would time out: rewrite the rules that derive these predicates (a helper on fewer variables, a "
            f"tighter domain, another representation) while the examples keep passing; the skill grounding")
    elif found.ended and found.seconds >= slowest.seconds / 2:  # most of it grounding, with nothing far above
        heads = found.lines()[0].split("; the most: ", 1)[-1].split(". A predicate with", 1)[0]
        slowest.details.append(
            f"{took} ({found.seconds:.1f}s of it grounding): the grounding is slow; the most: {heads}. The instances "
            f"the program is scored on can be larger, and would time out: ground less (tighter domains, fewer "
            f"variables in the rules above, another representation) while the examples keep passing; the skill "
            f"grounding")
    else:
        slowest.details.append(
            f"{took} ({found.seconds:.1f}s of it grounding): the search is slow. The instances the program is scored "
            f"on can be larger, and would time out: prune the search (redundant constraints that cut the guesses "
            f"early, symmetry breaking, tighter bounds) while the examples keep passing; the skills grounding and "
            f"optimization")


# examples checked at once: an edit whose examples all time out waits one timeout, not one per example
PARALLEL = int(os.environ.get("TIGER_PARALLEL") or min(4, os.cpu_count() or 1))


ERROR_LINE = re.compile(r"<(block|string)>:(\d+):")  # where clingo, or dumbo-asp's parser, locates an error


FENCE = re.compile(r"^```[a-z]*\n(.*?)\n```$", re.S)


def clean_code(text: str) -> str:
    """A program as the model gives it: without a Markdown fence around it, ending with a newline."""
    text = text.strip()
    match = FENCE.match(text)
    return (match.group(1) if match else text).strip() + "\n"


def quoted(messages: str, program: str, expanded: str | None = None) -> list[str]:
    """The lines that clingo's messages point at: the model sees the line, not only its number. <string> counts
    the lines of program (the solution as written); <block>, those of expanded (the program clingo ran), if given."""
    found = []
    for where, n in ERROR_LINE.findall(messages):
        lines = (expanded if where == "block" and expanded is not None else program).splitlines()
        if 0 < int(n) <= len(lines) and (line := f"line {n}: {lines[int(n) - 1].strip()}") not in found:
            found.append(line)
    return found[:10]


# Advice for the mistakes the model makes most, given with the error when the line shows one (the system prompt
# says it too, but a rule read once in a long prompt is easily missed)
HINTS = [
    (re.compile(r"\bnot\s*\("), "`not` applies to one atom, never to a parenthesized conjunction: to say that no "
     "case holds, write `#count { X : conditions } = 0` in the body; a negated comparison is the opposite comparison"),
    (re.compile(r"}\s*[-+*]\s*#|}\s*[-+*]\s*\w|\w\s*[-+*]\s*#(sum|count|min|max)"), "an aggregate is no term: no "
     "arithmetic on it (`S = 1 + #sum {...}` is a syntax error). Bind it to a variable, then compute: "
     "`T = #sum { ... }, S = T+1`; or write one aggregate with both element lists, separated by `;`"),
    (re.compile(r"\([^()]*[<>=][^()]*;[^()]*\)"), "a rule body is a conjunction: `(A ; B)` is not a disjunction there; "
     "write one rule per case"),
    (re.compile(r"=<|=>"), "clingo writes `<=` and `>=`: `=<` and `=>` are syntax errors"),
    (re.compile(r"//|\bdiv\b"), "integer division in clingo is `/` (`(R-1)/K`); `//` and `div` are syntax errors; "
     "the remainder is `\\`"),
    (re.compile(r"#(count|sum|min|max)\s*(\[|\{[^}]*\|)"), "an aggregate is `#count { T1,...,Tn : conditions }`, its "
     "elements separated by `;`: no `|`, no square brackets"),
    (re.compile(r"^(?:- )?line \d+: :~(?![^.]*\.\s*\[)"), "a weak constraint is `:~ body. [Weight@Level,Terms]`: "
     "the body ends with a period, then the weight and its level in brackets, then the terms that make each penalty "
     "distinct: `:~ used(X). [1@2,X]` (a higher level counts first)"),
    (re.compile(r"^line \d+: (?!.*:-)[A-Z]\w*\s*=\s*#(count|sum|min|max)\b"), "`N = #count { ... }.` defines nothing: "
     "with no head it is a constraint, with N unsafe. Give the value a predicate, "
     "`total(N) :- N = #count { X : item(X) }.`, and use `total(N)` where it is needed"),
]
UNSAFE_HINT = ("safety: every variable of the rule (in its head, in a negated literal, in a comparison or in "
               "arithmetic) must occur in a positive body literal of the same rule, outside aggregates; a variable that only ranges between "
               "two values is bound by an interval: `X = A..B` (not by `A <= X, X <= B` alone)")


def hints(messages: str, lines: list[str], code: str = "") -> list[str]:
    """The advice that applies to these errors, the lines they point at, and the code."""
    found = [text for pattern, text in HINTS if any(pattern.search(line) for line in lines)]
    if "unsafe variables" in messages:
        found.append(UNSAFE_HINT)
    unended = unended_calls(code)
    if unended:
        found.append("a template call is a statement and ends with a period: `__apply_template__(...).` (an error "
                     "is then reported on the next line); without one: " + ", ".join(f"line {n}" for n in unended))
    return [f"hint: {h}" for h in found]


MESSAGE = re.compile(r"^<(block|string)>:(\d+):(\d+)[\d:-]*: (error|info|warning): (.*)$")
BARE_VARIABLE = re.compile(r"(?:^|:-|,|;)\s*([A-Z]\w*)\s*$")  # a variable alone, as if it were a literal
NOTE = re.compile(r"^<(?:block|string)>:\d+:[\d:-]+: note: '([^']+)' is unsafe")
AGGREGATE_WITHOUT_HEAD = re.compile(r"^\s*([a-z]\w*)\s*\(([^()]*)\)\s*=\s*#(count|sum|min|max)\b")


def judge_output(command: list[str], root, output: list[str]) -> tuple[bool, str] | None:
    """The verdict of an example's judge (command: its script, under root, and arguments) on the output of an answer
    set (its atoms on stdin, one per line): whether it accepts it, and what it said; None when it did not finish."""
    root = Path(os.environ.get(JUDGE_ROOT_ENV) or root)  # bench.agent_copy: out of the agent's reach
    script = (root / command[0]).resolve()
    try:
        done = subprocess.run([sys.executable, "-W", "ignore", str(script), *command[1:]], cwd=root,
                              input="".join(f"{a}\n" for a in output), capture_output=True, text=True,
                              timeout=JUDGE_TIMEOUT)
    except subprocess.TimeoutExpired:
        return None
    return done.returncode == 0, judge_said(done.stdout + done.stderr) or f"exit code {done.returncode}"


def judge_of_facts(node: Node, facts: str, atoms: list[str]) -> tuple[bool, str] | None:
    """The verdict of the problem's judge (the one of node's judged examples) on an answer set of facts of the
    agent's own: whether it accepts the answer set, and what it said; None when no example is judged, or the judge cannot judge facts (it
    exits 2: it has no conversion of them, or they are no input of the problem)."""
    accepted, said = judge_facts(node, facts, atoms)
    return None if accepted is None else (accepted, said)


Failed = _Failed  # what a check raises when clingo did not end or the program does not run: its status and text


def judged_outputs(node: Node, program: str, facts: str, timeout: float) -> list[list[str]]:
    """What the judge would look at when program (expanded) runs on facts, as check does; Failed on a timeout or error."""
    return _Run(node, program, facts, timeout, judged=True).to_judge()


def best_known(node: Node) -> bool:
    """Whether the judge asks for the best answer by the costs it knows of its instances: of another input, it knows
    none."""
    root = Path(os.environ.get(JUDGE_ROOT_ENV) or node.root.path)
    judging = root / ".judge"
    return (judging / "optimum.txt").exists() or any((judging / "instances").glob("*.best"))


def judge_command(node: Node) -> list[str] | None:
    """The judge of the problem: the command of node's first judged example; None when there is none."""
    for example in node.examples:
        try:
            command = spec_of(example).judge
        except ValueError:
            continue
        if command:
            return command
    return None


def judge_facts(node: Node, facts: str, atoms: list[str]) -> tuple[bool | None, str]:
    """judge_of_facts, with the reason when there is no verdict: (None, why)."""
    command = judge_command(node)
    if not command:
        return None, "this problem has no judge"
    try:
        written = asp.parse_atoms(facts)  # one ground fact each: p(1..3) is three, which a judge does not read
    except ValueError as e:
        return None, f"the input is not a set of facts: {e}"
    root = Path(os.environ.get(JUDGE_ROOT_ENV) or node.root.path)
    output = sorted(asp.project(atoms, node.outputs))
    with tempfile.NamedTemporaryFile("w", suffix=".lp") as given:
        given.write("".join(f"{a}.\n" for a in written))
        given.flush()
        try:
            done = subprocess.run([sys.executable, "-W", "ignore", str((root / command[0]).resolve()), "--facts",
                                   given.name], cwd=root, input="".join(f"{a}\n" for a in output),
                                  capture_output=True, text=True, timeout=JUDGE_TIMEOUT)
        except subprocess.TimeoutExpired:
            return None, f"the judge did not finish in {JUDGE_TIMEOUT}s"
        except OSError as e:
            return None, f"the judge did not run: {e}"
    if done.returncode == 2:
        return None, ("the judge cannot judge these facts: " + (judge_said(done.stdout + done.stderr)
                                                                or "are they a whole input of the problem?"))
    return done.returncode == 0, judge_said(done.stdout + done.stderr) or f"exit code {done.returncode}"


def judge_said(text: str, limit: int = 600) -> str:
    """What a judge printed, short: a line printed again and again once, with its count; the beginning and the end
    when it is still long (in fortress, the end alone was kept, and it started in the middle of a word)."""
    lines, counts = [], {}
    for line in (" ".join(raw.split()) for raw in text.splitlines()):
        if line:
            if line not in counts:
                lines.append(line)
            counts[line] = counts.get(line, 0) + 1
    shown = " | ".join(f"{line} (x{counts[line]})" if counts[line] > 1 else line for line in lines)
    if len(shown) <= limit:
        return shown
    return shown[:limit // 2].rsplit(" ", 1)[0] + " ... " + shown[-limit // 2:].split(" ", 1)[-1]


def explain(messages: str, program: str, expanded: str | None = None) -> list[str]:
    """clingo's messages as one item per line of the program: the line, what is wrong with it in plain words, and the
    fix of a known mistake. The infos that change what a rule means (an undefined operation, a variable both inside
    and outside an aggregate) are kept; the others are left out. Lines clingo's messages do not locate (a template
    error, the parser of dumbo-asp) give [] (the caller keeps the messages as they are)."""
    items: dict[str, list[str]] = {}
    current = None
    for raw in messages.splitlines():
        line = raw.strip()
        if m := MESSAGE.match(line):
            where, n, column, kind, text = m.groups()
            lines = (expanded if where == "block" and expanded is not None else program).splitlines()
            whole = lines[int(n) - 1] if 0 < int(n) <= len(lines) else ""
            code = whole.strip()
            key = f"line {n}: {code}" if code else f"line {n}"
            said = items.setdefault(key, [])
            current = None
            if kind == "error" and text.startswith("unsafe variables"):
                current = ("unsafe", said, len(said))
                said.append("")
            elif kind == "error" and text.startswith("syntax error") and whole:
                before = whole[:int(column) - 1]  # where the parser stopped: the mistake is there or just before
                said.append(f"error: {text}, at column {column}: `{' '.join(before.split())[-40:]}` <- here")
                if bare := BARE_VARIABLE.search(before):
                    said.append(f"`{bare.group(1)}` alone is no literal: a variable goes in an atom, a comparison or "
                                f"an aggregate. Remove it, or write the atom that binds it")
            elif kind == "error":
                said.append(f"error: {text}")
            elif text.startswith("operation undefined"):
                current = ("undefined", said, len(said))
                said.append("")
            elif text.startswith("global variable in tuple of aggregate element"):
                current = ("global", said, len(said))
                said.append("")
        elif (n := NOTE.match(line)) and current and current[0] == "unsafe":
            current[1].append(n.group(1))  # a variable, collected below
        elif current and current[0] == "unsafe" and line and not line.startswith("<"):
            if bare := re.search(r";([^;:{}]+):}", line):  # clingo shows an element with no condition as `...:}`
                current[1].append(f"in `{{ ... ; {bare.group(1)} }}` of an aggregate, `;` starts a new element "
                                  f"(Tuple : Condition): `{bare.group(1)}` is a tuple with no condition, whose "
                                  f"variables nothing binds. Repeat the tuple: `{{ X,Y : a(X,Y) ; X,Y : b(X,Y) }}`")
        elif current and current[0] in ("undefined", "global") and line and not line.startswith("<"):
            kind, said, at = current
            if kind == "undefined":
                term = line
                atom = re.search(r"\b([a-z]\w*)\(", term)
                said[at] = (f"`{term}` is undefined (it is no number): the rule never applies"
                            + (f". `{atom.group(1)}(...)` is an atom, never a value: bind its value with a variable "
                               f"in the body (`{atom.group(1)}(...,M), P = M+1`)" if atom else ""))
            else:
                said[at] = (f"{line} is in the tuple of an aggregate element and also outside the aggregate: the "
                            f"aggregate counts only that one value of {line}. Use another variable inside")
            current = None
    found = []
    for key, said in items.items():
        variables = sorted({v for v in said if re.fullmatch(r"#?\w+", v)})
        texts = list(dict.fromkeys(t for t in said if t and not re.fullmatch(r"#?\w+", t)))
        if any(t.startswith("in `{ ... ;") for t in texts):  # the tuple with no condition is the one mistake
            texts = [t for t in texts if "is in the tuple of an aggregate element" not in t]
        if "" in said:  # an unsafe rule
            named = [v for v in variables if not v.startswith("#")]
            code = key.split(": ", 1)[1] if ": " in key else ""
            if AGGREGATE_WITHOUT_HEAD.match(code):
                name, args = AGGREGATE_WITHOUT_HEAD.match(code).group(1, 2)
                texts.insert(0, f"error: `{name}({args}) = #...` defines nothing (an aggregate is no value of an "
                                f"atom): `{name}({args},M) :- <atoms binding {args}>, M = #... .`")
            elif named:
                under_not = [v for v in named if re.search(rf"\bnot\s+[a-z]\w*\([^)]*\b{v}\b", code)]
                texts.insert(0, f"error: unsafe {'variable' if len(named) == 1 else 'variables'} "
                                f"{', '.join(named)}: in no positive atom of the body (outside aggregates)"
                                + (f"; {', '.join(under_not)} only under `not`: when any value will do, write `_` "
                                   f"there (`not p(X,_)`), else bind it with a positive atom" if under_not else ""))
            else:
                texts.insert(0, "error: unsafe: a variable of an aggregate, or an arithmetic term, is bound by "
                                "nothing outside it")
        if texts:
            found.append(f"{key}\n" + "\n".join(f"  {t}" for t in texts))
    return found[:10]


def error_lines(messages: str, program: str, expanded: str | None = None) -> list[str]:
    """What is wrong, for the model: clingo's messages explained line by line (explain), with the advice for the
    mistakes the lines show; when clingo locates nothing, the messages, the lines they point at, and the advice."""
    lines = quoted(messages, program, expanded)
    if explained := explain(messages, program, expanded):
        return explained + [h for h in hints(messages, lines, program) if not h.startswith("hint: safety")]
    return [messages] + lines + hints(messages, lines, program)


def unended_calls(code: str) -> list[int]:
    """The lines of the template calls that do not end with a period (the call is closed on that line)."""
    found, depth, start = [], 0, 0
    for n, line in enumerate(code.splitlines(), 1):
        text = line.split("%")[0].rstrip()
        if depth == 0 and text.lstrip().startswith("__apply_template__("):
            start = n
        if start:
            depth += text.count("(") - text.count(")")
            if depth <= 0:
                if not text.endswith("."):
                    found.append(start)
                start, depth = 0, 0
    return found


def status(node: Node, outcomes: list[Outcome] | None = None) -> str:
    """open (no solution), decomposed (subproblems, and no solution yet or one applying a subproblem that is not
    solved yet), solved, failing, untested (no examples)."""
    if node.solution is None:
        return "decomposed" if node.children else "open"
    waiting = [c for c in node.children if c.template_name in CALLED.findall(node.solution)
               and status(c) != "solved"]
    if waiting:
        return "decomposed"
    outcomes = check_all(node) if outcomes is None else outcomes
    if not [o for o in outcomes if o.status != SKIP]:
        return "untested"
    return "solved" if all(o.ok or o.status == SKIP for o in outcomes) else "failing"
