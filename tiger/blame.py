"""Which part of a node fails an example: its own rules, or a subproblem it applies.

A node that applies solved subproblems and still misses an expected answer set is wrong somewhere: in its own
rules (how it maps and connects the subproblems), or in a subproblem whose examples, written by the model, did not
catch a mistake. The models cannot tell which by reading; clingo can, by replacing one application of a subproblem
with a free choice of its outputs (a stub):

    the example's expected output, with application i stubbed:
        no answer set   whatever that application gives, the rest of the program cannot produce it: not this one
        an answer set   the rest of the program works with some output of that application: if the subproblem,
                        on the input the node gives it there, cannot give any such output, the subproblem is wrong
                        (or the node asks it for the wrong thing): a counterexample for it, in its own predicates

With every application stubbed at once and still no answer set, the node's own rules are wrong (on the constants of
the example: the free outputs range over the terms of its input and of its expected output, and the numbers up to
the largest one there).

Only failures that miss an answer set are looked at (sat: true, contains, all): a stub accepts more, so it cannot
tell why a program accepts too much.
"""

import hashlib
import json
from dataclasses import asdict, dataclass

import clingo

from tiger import asp, attempts, checks, templates
from tiger.node import Node

STUB_TIMEOUT = 5.0  # seconds of each clingo call
EXAMPLES = 2  # failing examples looked at
CALLS = 6  # applications looked at, at most
GROUND_CAP = 50_000  # free output atoms of one predicate, at most: beyond, the application is not stubbed
NUMBERS = 200  # the numbers of the domain go up to the largest in the example, at most this
ENUMERATE = 5  # stubbed answer sets looked at, to see what the node needs from the subproblem
FILE = "blame.json"  # in the current attempt's folder: the result, while the solution and its subproblems stay


@dataclass
class Finding:
    example: str
    verdict: str  # "child": a subproblem cannot give what the node needs; "parent": the node's own rules; "open"
    text: str
    child: str = ""  # the subproblem's folder name
    counterexample: dict | None = None  # {"name", "input", "expect"}: in the subproblem's predicates

    def line(self) -> str:
        return f"{self.example}: {self.text}"


@dataclass
class _Call:
    index: int  # among the statements of the solution
    template: str
    child: Node
    mapping: dict[str, str]  # predicate of the subproblem -> predicate of the node


def applications(node: Node, code: str) -> list[_Call]:
    """The applications of node's subproblems in code, in order."""
    by_name = {c.template_name: c for c in node.children}
    found = []
    for i, s in enumerate(templates.statements(code)):
        text = str(s)
        if not text.startswith(templates.APPLY):
            continue
        [(name, pairs)] = templates.calls(text)
        if name in by_name:
            found.append(_Call(i, name, by_name[name], {a: b for a, b in pairs if a and b}))
    return found


def _sigs(signatures: list[str]) -> list[tuple[str, int]]:
    return [asp.signature(s) for s in signatures]


def _terms(atoms: list[str]) -> set[str]:
    found = set()
    for a in atoms:
        symbol = clingo.parse_term(a)
        if symbol.type == clingo.SymbolType.Function:
            found |= {str(t) for t in symbol.arguments}
    return found


def domain(facts: list[str], output: list[str]) -> list[str]:
    """The terms a free output may take: those of the example's input and expected output, and the numbers from 0
    up to the largest one there."""
    terms = _terms(facts) | _terms(output)
    numbers = [int(t) for t in terms if t.lstrip("-").isdigit()]
    if numbers:
        terms |= {str(n) for n in range(0, min(max(numbers), NUMBERS) + 1)}
    return sorted(terms)


def stub(call: _Call, terms: list[str]) -> str | None:
    """Rules that choose the outputs of the application freely; None when there would be too many."""
    rules = [f"__blame_dom({t})." for t in terms]
    for name, arity in _sigs(call.child.outputs):
        here = call.mapping.get(name, name)
        if arity == 0:
            rules.append(f"{{ {here} }}.")
            continue
        if len(terms) ** arity > GROUND_CAP:
            return None
        variables = [f"X{i}" for i in range(arity)]
        rules.append(f"{{ {here}({','.join(variables)}) : {', '.join(f'__blame_dom({v})' for v in variables)} }}.")
    return "\n".join(rules) + "\n"


def _without(code: str, indexes: set[int]) -> str:
    return "\n".join(str(s) for i, s in enumerate(templates.statements(code)) if i not in indexes) + "\n"


def _solve(node: Node, code: str, facts: str, extra: str, models: int = 1, options: tuple = ()) -> asp.Result:
    try:
        program = templates.expand(node, code)
    except ValueError as e:
        return asp.Result("ERROR", [], [str(e)])
    return asp.solve(program + "\n" + facts + "\n" + extra, models, STUB_TIMEOUT, checks.OPTN + options)


def _back(atoms: list[str], call: _Call, signatures: list[str]) -> list[str]:
    """The atoms of the node's predicates that are the subproblem's (signatures) through the mapping, renamed as the
    subproblem names them."""
    found = []
    for name, arity in _sigs(signatures):
        here = call.mapping.get(name, name)
        for a in atoms:
            if asp.predicate(a) == (here, arity):
                found.append(name + a[len(here):])
    return sorted(found)


def _target(example) -> tuple[list[str] | None, bool]:
    """The output the example expects (None: any answer set), and whether the example can be looked at."""
    spec = checks.spec_of(example)
    if spec.contains:
        return spec.contains[0], True
    if spec.all:
        return spec.all[0], True
    return None, spec.sat is True


def _missing(outcome: checks.Outcome) -> bool:
    """A failure that misses an answer set (not one that accepts too much)."""
    text = " ".join([outcome.reason, *outcome.details])
    return any(k in text for k in ("not an answer set", "missing: an expected answer set", "expected an answer set",
                                    "has no answer set", "no answer set:"))


def blame(node: Node) -> list[Finding]:
    """The findings on node's failing examples (none when it applies no solved subproblem, or passes all)."""
    code = node.solution
    if code is None:
        return []
    try:
        calls = applications(node, code)[:CALLS]
    except ValueError:
        return []
    if not calls or any(checks.status(c.child) != "solved" for c in calls):
        return []
    outcomes = checks.check_all(node)
    found = []
    for o in [o for o in outcomes if o.status == checks.FAIL and _missing(o)][:EXAMPLES]:
        example = next(e for e in node.examples if e.name == o.example)
        output, usable = _target(example)
        if not usable:
            continue
        found += _example(node, code, calls, example, output)
    return found


def _example(node: Node, code: str, calls: list[_Call], example, output: list[str] | None) -> list[Finding]:
    facts = example.input.read_text()
    wanted = checks.forcing(output, node.outputs) if output is not None else ""
    terms = domain(asp.parse_atoms(facts), output or [])
    stubs = {c.index: stub(c, terms) for c in calls}
    if any(s is None for s in stubs.values()):
        return [Finding(example.name, "open", "the outputs of a subproblem are too many to try freely")]
    everything = _solve(node, _without(code, set(stubs)), facts, wanted + "".join(stubs.values()))
    if everything.status == "UNSAT":
        return [Finding(example.name, "parent", "even with any output of every subproblem it applies (over the "
                        "constants of the example), this node's own rules cannot give the expected answer set: the "
                        "mistake is in this node's rules (how they map, connect or constrain the subproblems), not in "
                        "a subproblem")]
    if everything.status != "SAT":
        return [Finding(example.name, "open", f"stubbing the subproblems: {everything.status.lower()}")]
    findings = []
    for call in calls:
        findings += _application(node, code, call, stubs[call.index], example.name, facts, wanted)
    if not findings:
        findings.append(Finding(example.name, "open", "no single subproblem is to blame: with any one of them "
                                "stubbed the rest still cannot give it, so several applications are wrong together"))
    return findings


def _application(node: Node, code: str, call: _Call, rules: str, name: str, facts: str, wanted: str) -> list[Finding]:
    child = call.child
    here_in = [f"{call.mapping.get(n, n)}/{a}" for n, a in _sigs(child.inputs)]
    here_out = [f"{call.mapping.get(n, n)}/{a}" for n, a in _sigs(child.outputs)]
    projection = "".join(f"#project {s}.\n" for s in here_in + here_out)
    result = _solve(node, _without(code, {call.index}), facts, wanted + rules + projection, ENUMERATE, ("--project",))
    if result.status != "SAT":
        return []  # stubbing this one is not enough: not this one alone
    shown = f'the application of "{call.template}" (`{child.path.name}`)'
    needed = []
    for m in result.optimal or result.models:
        given = _back(m.atoms, call, child.inputs)
        out = _back(m.atoms, call, child.outputs)
        needed.append((tuple(given), tuple(out)))
    inputs = {g for g, _ in needed}
    if len(inputs) > 1:
        return [Finding(name, "open", f"with {shown} stubbed there is an answer set, but the input the node gives it "
                        f"depends on its output: no counterexample for it", child.path.name)]
    given = list(next(iter(inputs)))
    outs = sorted({o for _, o in needed})
    given_text = checks.facts_text(given) if given else "(no facts)"
    try:
        program = templates.expand(child)
    except ValueError:
        return []
    produces = [list(o) for o in outs
                if asp.solve(program + "\n" + "".join(f"{a}.\n" for a in given) + checks.forcing(list(o), child.outputs),
                             1, STUB_TIMEOUT, checks.OPTN).status == "SAT"]
    if produces:
        return [Finding(name, "open", f"{shown} can give an output this node needs on the input it gets, so it is "
                        f"not to blame by itself (its helpers may clash, or another part is wrong)", child.path.name)]
    actual = checks.outputs(child, "".join(f"{a}.\n" for a in given), 3)
    expect: dict = {}
    if not child.outputs:  # a check: it must accept this input
        expect["sat"] = True
    elif len(outs) == 1:
        expect["contains"] = [" ".join(f"{a}." for a in outs[0])]
    else:  # any of several outputs would do: none of those it gives does
        expect["sat"] = True
        if actual:
            expect["rejects"] = [" ".join(f"{a}." for a in o) for o in actual]
    need_text = ("to accept it" if not child.outputs else "one of: " + "; ".join(
        checks.facts_text(list(o)) for o in outs[:3]) + (" ..." if len(outs) > 3 else ""))
    has_text = "; ".join(checks.facts_text(o) for o in actual) if actual else "no answer set"
    text = (f"{shown} is to blame: on the input this node gives it ({given_text}) it answers {has_text}, but the node "
            f"needs it {need_text}. Either the subproblem is wrong (its examples missed it) or this node asks it "
            f"for the wrong thing")
    counterexample = {"name": f"from_parent_{name}", "input": " ".join(f"{a}." for a in given), "expect": expect}
    return [Finding(name, "child", text, child.path.name, counterexample)]


def _key(node: Node, code: str) -> str:
    digest = hashlib.sha256(code.encode())
    for e in node.examples:
        for f in (e.input, e.expect):
            if f is not None:
                digest.update(f.name.encode() + f.read_bytes())
    try:
        digest.update(templates.expand(node, code).encode())
    except ValueError:
        pass
    return digest.hexdigest()


def blame_cached(node: Node) -> list[Finding]:
    """blame, kept in the current attempt (attempts/NNN/blame.json) while the solution, the examples and the
    subproblems stay."""
    attempt = attempts.current(node)
    if attempt is None or node.solution is None:
        return blame(node)
    key = _key(node, attempt.code)
    file = attempt.path / FILE
    if file.exists():
        saved = json.loads(file.read_text())
        if saved.get("key") == key:
            return [Finding(**f) for f in saved["findings"]]
    found = blame(node)
    file.write_text(json.dumps({"key": key, "findings": [asdict(f) for f in found]}, indent=1))
    return found


DERIVE_EXAMPLES = 3  # examples of the parent looked at, at most (the smallest with an answer set to force)
DERIVED_FACTS = 200  # facts at most of a derived example (its input and expected output)
DERIVED = "parent_"  # the prefix of a derived example's name: parent_<the parent's example>


def _consequences(program: str, mode: str) -> set[str] | None:
    """The atoms true in some (brave) or every (cautious) answer set of program, weak constraints ignored (the answer
    set wanted is forced: which of the stubs' choices is cheaper says nothing); None when there is no answer set or
    the enumeration does not end in time."""
    result = asp.solve(program, 0, STUB_TIMEOUT, ("--opt-mode=ignore", f"--enum-mode={mode}"))
    if result.status != "SAT" or not result.models:
        return None
    return set(result.models[-1].atoms)


def _fixed(call: _Call, brave: set[str], cautious: set[str]) -> dict | None:
    """What the application must give, when its input is the same in every answer set: its whole output when that is
    the same too (contains; sat true for a check), else the output predicates that are (brave: each atom of them is
    in some answer set of the subproblem), else that it has an answer set; None when its input is not fixed."""
    child = call.child

    def of(atoms: set[str], signatures: list[str]) -> list[str]:
        return _back(sorted(atoms), call, signatures)

    if of(brave, child.inputs) != of(cautious, child.inputs):
        return None
    if not child.outputs:
        return {"sat": True}
    fixed = [s for s in child.outputs if of(brave, [s]) == of(cautious, [s])]
    if len(fixed) == len(child.outputs):
        return {"contains": [" ".join(f"{a}." for a in of(cautious, child.outputs))]}
    atoms = of(cautious, fixed)  # none: it must still have an answer set there (in time, on an input that size)
    return {"sat": True, "brave": " ".join(f"{a}." for a in atoms)} if atoms else {"sat": True}


def derive(node: Node, code: str, trusted: set[str], judged_by: tuple[str, ...] = ()) -> dict[str, list[dict]]:
    """Examples for node's subproblems, taken from node's examples of trusted (no LLM): with every application in code
    replaced by a free choice of its outputs (a stub), and the example's expected answer set forced, an application
    whose input is then the same in every answer set gets an example (_fixed: its output when that is the same too;
    else the output predicates that are). They hold when node's own rules (how code maps and connects the
    subproblems) are right, and over the constants of the example (the stubs' domain):
    A judged example (an external checker, no answer set given) is taken with the answer set its judge accepts from
    the first program that passes it, of code and judged_by (the node's earlier program, when code applies parts not
    solved yet). {subproblem's folder name: [{"name", "input", "expect"}]}."""
    try:
        calls = applications(node, code)[:CALLS]
    except ValueError:
        return {}
    found: dict[str, list[dict]] = {}
    if not calls:
        return found
    rest = _without(code, {c.index for c in calls})
    try:
        program = templates.expand(node, rest)
    except ValueError:
        return found
    looked = 0
    for example in sorted((e for e in node.examples if e.name in trusted), key=lambda e: e.input.stat().st_size):
        if looked == DERIVE_EXAMPLES:
            break
        output, usable = _target(example)
        if output is None:
            output = checks.judged_answer(node, example, [code, *judged_by])
        if output is None:
            continue
        looked += 1
        facts = example.input.read_text()
        try:
            terms = domain(asp.parse_atoms(facts), output)
        except ValueError:
            continue
        stubs = [stub(c, terms) for c in calls]
        if any(s is None for s in stubs):
            continue
        shown = {f"{c.mapping.get(n, n)}/{a}" for c in calls for n, a in _sigs(c.child.inputs + c.child.outputs)}
        base = (program + "\n" + facts + "\n" + checks.forcing(output, node.outputs) + "".join(stubs)
                + "".join(f"#show {s}.\n" for s in sorted(shown)))  # consequences are of the atoms shown
        brave, cautious = _consequences(base, "brave"), _consequences(base, "cautious")
        if brave is None or cautious is None:
            continue  # no answer set (this node's rules cannot give it), or not in time
        for call in calls:
            if (expect := _fixed(call, brave, cautious)) is None:
                continue
            given = _back(sorted(cautious), call, call.child.inputs)
            if not given or len(given) + len(_back(sorted(cautious), call, call.child.outputs)) > DERIVED_FACTS:
                continue
            mine = found.setdefault(call.child.path.name, [])
            text = " ".join(f"{a}." for a in given)
            if any(e["input"] == text and e["expect"] == expect for e in mine):
                continue
            name = DERIVED + example.name + (f"_{len(mine) + 1}" if any(
                e["name"].startswith(DERIVED + example.name) for e in mine) else "")
            mine.append({"name": name, "input": text, "expect": expect})
    return found
