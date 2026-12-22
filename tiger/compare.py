"""Differential testing: the node's program against an independent encoding of its text, on many small inputs that a
generator makes, with no LLM.

The model writes, apart from the program, an encoding of the text said as directly as it can (brute force is fine)
and a generator: an ASP program whose answer sets are inputs of the node (choice rules over the input predicates,
within small bounds). Both are kept in the node's folder:

    oracle/encoding.lp     the independent encoding (it may apply templates, as the program does)
    oracle/generator.lp    the inputs: its answer sets, projected on the input predicates

tiger draws up to INSTANCES inputs from the generator (the smallest first, in clingo's own order, then a few answer
sets for each of several random seeds), runs both
programs on each, and compares their answer sets projected on the output predicates (with weak constraints, the
optimal ones and their cost; for a check, whether there is one). Each input where they differ is a case for the
model to decide by the text: the program or the encoding is wrong there. In three runs of nono, the check of a
line accepted a line with clues and nothing filled: no example had that input, and a generator of small lines
makes it among its first.
"""

from dataclasses import dataclass, field

from tiger import asp, checks, state, templates
from tiger.node import ORACLE, Node

FOLDER = ORACLE
ENCODING = "encoding.lp"
GENERATOR = "generator.lp"
INSTANCES = 30  # inputs compared, at most
SMALLEST = 10  # inputs in clingo's own order first: the smallest (no facts, one fact), where the edge cases are
SEEDS = 10  # random seeds the generator is solved with then
PER_SEED = 3  # answer sets of the generator taken for each seed
CAP = 20  # answer sets of each program compared on an input
TIMEOUT = 5.0  # seconds for each clingo call
SHOWN = 3  # disagreements reported
ACCEPTED = 3  # answer sets of the program the encoding must accept, where any answer is (judged, not enumerated)
COMMON = 6  # facts every compared input had, said at most (in crazy_frog, every generated input had size(4): a draft
# that switched to another method above 4 was never compared there)
FEW = 5  # inputs generated, fewer than this: the comparison says that it is little evidence


@dataclass
class Difference:
    facts: list[str]
    program: str  # what the program gives there, said in a line
    encoding: str  # what the encoding gives there

    def text(self) -> str:
        return (f"- on `{checks.facts_text(self.facts)}`\n  the program: {self.program}\n"
                f"  the encoding: {self.encoding}")


@dataclass
class Comparison:
    inputs: int = 0  # inputs compared
    skipped: int = 0  # inputs where either program timed out
    differences: list[Difference] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)  # what kept the comparison from being made
    contested: dict[str, str] = field(default_factory=dict)  # the model's examples the program passes and the
    # encoding fails: example -> why the encoding fails it
    common: list[str] = field(default_factory=list)  # the facts every compared input had

    @property
    def agree(self) -> bool:
        return not self.problems and not self.differences and not self.contested and self.inputs > 0

    def text(self) -> str:
        if self.problems:
            return "Not compared:\n" + "\n".join(f"- {p}" for p in self.problems)
        return self._generated() + self._contested()

    def _contested(self) -> str:
        if not self.contested:
            return ""
        return ("\nThe encoding fails examples you wrote that the program passes: the program may fit a wrong "
                "example. Decide each by the text: the example wrong, correct it (add_examples, same name: it may "
                "be written again now) and fix the program; the encoding wrong, fix it.\n"
                + "\n".join(f"- {name}, the encoding on it: {why}" for name, why in self.contested.items()))

    def _generated(self) -> str:
        head = (f"{self.inputs} inputs generated" + (f" ({self.skipped} skipped: a timeout)" if self.skipped else ""))
        if not self.differences:
            return f"{head}: the program and the encoding agree on all of them." + (
                f" That is little evidence: the generator makes fewer than {FEW} inputs. Let it choose among small "
                f"sizes and facts (`1 {{ size(2..4) }} 1.`, `{{ edge(X,Y) : node(X), node(Y) }}.`) and compare "
                f"again: the generator makes the inputs, no example is needed for this."
                if self.inputs < FEW else self._narrow())
        shown = self.differences[:SHOWN]
        return (f"{head}: they differ on {len(self.differences)}" + (f" (the first {len(shown)})" if
                                                                        len(self.differences) > len(shown) else "")
                + ":\n" + "\n".join(d.text() for d in shown))


    def _narrow(self) -> str:
        """The facts every compared input had: the program was compared on no input without them."""
        if not self.common:
            return ""
        said = checks.facts_text(self.common[:COMMON]) + (f" (and {len(self.common) - COMMON} more)"
                                                          if len(self.common) > COMMON else "")
        return (f" Every input had `{said}`: the program was compared on no other. Where it works differently on "
                f"other inputs (a larger size, another value), let the generator make them too and compare again.")


def saved(node: Node) -> tuple[str, str] | None:
    """The node's encoding and generator, when both are kept."""
    folder = node.path / FOLDER
    if (folder / ENCODING).is_file() and (folder / GENERATOR).is_file():
        return (folder / ENCODING).read_text(), (folder / GENERATOR).read_text()
    return None


def save(node: Node, encoding: str, generator: str) -> None:
    folder = node.path / FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    (folder / ENCODING).write_text(encoding.rstrip() + "\n")
    (folder / GENERATOR).write_text(generator.rstrip() + "\n")


def generate(node: Node, generator: str) -> tuple[list[list[str]], list[str]]:
    """Up to INSTANCES distinct inputs from generator (its answer sets projected on the input predicates), and the
    problems that keep it from giving any."""
    inputs = [asp.signature(s) for s in node.inputs]
    if not inputs:
        return [], ["the node has no input: there is nothing to generate"]
    shown = "".join(f"#project {n}/{a}.\n" for n, a in inputs)
    found, seen = [], set()
    for seed in range(0, SEEDS + 1):
        options = ("--project", "--sign-def=neg") if seed == 0 else ("--project", "--sign-def=rnd", f"--seed={seed}")
        result = asp.solve(generator + "\n" + shown, SMALLEST if seed == 0 else PER_SEED, TIMEOUT, options)
        if result.status == "ERROR":
            return [], [f"the generator does not run: {result.error}"]
        if result.status == "UNSAT":
            return [], ["the generator has no answer set: it makes no input"]
        for model in result.models:
            facts = asp.project(model.atoms, node.inputs)
            key = tuple(facts)
            if key not in seen:
                seen.add(key)
                found.append(facts)
        if len(found) >= INSTANCES:
            break
    if found and not any(found):
        return [], ["the generator's answer sets have no atom of the input predicates "
                    f"({', '.join(node.inputs)}): it must choose facts of them"]
    return found[:INSTANCES], []


def _answers(node: Node, program: str, facts: list[str]) -> tuple[str, frozenset, list[int] | None, bool] | None:
    """What program gives on facts: (status, the distinct outputs up to CAP, the optimum, whether there may be
    more); None on a timeout."""
    try:
        run = checks._Run(node, program, " ".join(f"{a}." for a in facts), TIMEOUT)
        if run.first.status != "SAT":
            return "UNSAT", frozenset(), None, False
        found, more = run.outputs_of_all(CAP)
        return "SAT", frozenset(found), run.optimum, more
    except checks._Failed as failed:
        if failed.status == checks.TIMEOUT:
            return None
        raise ValueError(str(failed)) from None


def _said(node: Node, answer: tuple) -> str:
    status, found, optimum, more = answer
    if status == "UNSAT":
        return "no answer set"
    if not node.outputs:
        return "an answer set (accepted)"
    shown = sorted(sorted(f) for f in found)[:2]
    many = f"{len(found)}{'+' if more else ''} answer sets"
    cost = f" (optimum {optimum})" if optimum else ""
    return f"{many}{cost}, e.g. " + "; ".join(checks.facts_text(f) for f in shown)


def any_answer(node: Node) -> bool:
    """Whether the node accepts any answer set that is right: its examples (some) say what an answer must be (contains,
    judge, sat), none which ones there are (all, models, brave, cautious, never). Then a program that finds some
    answers and an encoding that finds others agree, as long as each answer of the program is one of the encoding's
    (crazy_frog: a fixed route against every route, 20 inputs said to differ where both were right)."""
    specs = []
    for example in node.examples:
        try:
            specs.append(checks.spec_of(example))
        except ValueError:
            continue
    return bool(specs) and not any(s.all is not None or s.models is not None or s.brave or s.cautious or s.never
                                   for s in specs)


def _refused(node: Node, oracle: str, facts: list[str], answer: tuple) -> frozenset | None:
    """An answer of the program (up to ACCEPTED of them) that the encoding has no answer set with, or none."""
    run = checks._Run(node, oracle, " ".join(f"{a}." for a in facts), TIMEOUT, solved=False)
    for output in sorted(sorted(o) for o in answer[1])[:ACCEPTED]:
        result = run.solve(checks.forcing(output, node.outputs))
        if result.status == "UNSAT" or (answer[2] and result.optimal and result.optimal[0].cost != answer[2]):
            return frozenset(output)
    return None


def _differ(a: tuple, b: tuple) -> bool:
    if a[0] != b[0]:
        return True
    if a[0] == "UNSAT":
        return False
    if a[2] != b[2]:  # optima
        return True
    if a[3] or b[3]:  # capped: only what one found and the other did not, where the other found all
        return bool((a[1] - b[1]) and not b[3]) or bool((b[1] - a[1]) and not a[3])
    return a[1] != b[1]


def compare(node: Node, code: str, encoding: str, generator: str) -> Comparison:
    """code (the node's program) and encoding on the inputs of generator."""
    result = Comparison()
    try:
        program = templates.expand(node, code)
    except ValueError as e:
        result.problems.append(f"the program does not expand: {e}")
    try:
        oracle = templates.expand(node, encoding)
    except ValueError as e:
        result.problems.append(f"the encoding does not expand: {e}")
    if result.problems:
        return result
    inputs, result.problems = generate(node, generator)
    compared, anyone = [], any_answer(node)
    for facts in inputs:
        try:
            mine, theirs = _answers(node, program, facts), _answers(node, oracle, facts)
        except ValueError as e:
            result.problems.append(f"on `{checks.facts_text(facts)}`, a program does not run: {e}")
            return result
        if mine is None or theirs is None:
            result.skipped += 1
            continue
        result.inputs += 1
        compared.append(set(facts))
        if not _differ(mine, theirs):
            continue
        if anyone and mine[0] == theirs[0] == "SAT" and mine[2] == theirs[2]:  # both found some, as good
            try:
                refused = _refused(node, oracle, facts, mine)
            except checks._Failed:  # a timeout or an error of the encoding: not decided
                result.skipped, result.inputs = result.skipped + 1, result.inputs - 1
                continue
            if refused is None:
                continue
            result.differences.append(Difference(facts, f"an answer set the encoding has none like: "
                                                        f"{checks.facts_text(sorted(refused))}",
                                                 _said(node, theirs)))
            continue
        result.differences.append(Difference(facts, _said(node, mine), _said(node, theirs)))
    if len(compared) >= FEW:
        result.common = sorted(set.intersection(*compared))
    # the smallest inputs first: the easiest to decide by the text
    result.differences.sort(key=lambda d: (len(d.facts), d.facts))
    result.contested = contested(node, code, encoding)
    if result.contested:
        state.update(node, lambda s: setattr(s, "contested", sorted(set(s.contested) | set(result.contested))))
    return result


def contested(node: Node, code: str, encoding: str) -> dict[str, str]:
    """The examples the model wrote that code passes and the encoding fails (not by a timeout): the program may have
    been made to fit a wrong example, which then cannot be told by running the program. {example: why it fails}."""
    mine = state.model_written(node)
    if not mine:
        return {}
    passed = {o.example for o in checks.check_all(node, code=code) if o.ok and o.example in mine}
    if not passed:
        return {}
    found = {}
    for o in checks.check_all(node, code=encoding):
        if o.example in passed and o.status == checks.FAIL:
            found[o.example] = " ".join([o.reason, *o.details[:1]]).strip()[:300] or "fails it"
    return found
