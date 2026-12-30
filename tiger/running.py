"""A program run on one input, as the run tool does for every agent (tiger's own, the MCP server's, tiger run): its
first answer sets on an example or on facts, or the error with the lines it points at; the constraints that reject
every answer there; the untested constraints that an input tells apart."""

import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from tiger import asp, checks, lint, mistakes, mutants, templates
from tiger import debug as debugging
from tiger.context import reminder
from tiger.node import Node

RUN_MODELS = 3  # answer sets shown by run
RUN_CHARS = 1500  # of each one
RUN_TIMEOUT = 10.0
REJECTING_SECONDS = 30.0  # the search for the constraints that reject every answer, at most
HAS_ANSWER = re.compile(r"\d+\+? answer sets?\b")  # what run_program says when there is one


def predicates(show) -> list[str] | None:
    """The predicates to show, as given (a list, or names in one text, comma- or space-separated); None for all."""
    if isinstance(show, str):
        show = [s for s in re.split(r"[,\s]+", show) if s]
    return show or None


def _folders(node: Node) -> list[Path]:
    return [node.path.resolve()] + ([Path(os.environ["TMPDIR"]).resolve() / "kilo"] if os.environ.get("TMPDIR") else [])


def from_file(node: Node, given: str) -> str:
    """given, or what it names when it is a file of the agent's: the facts in it, or the example's name for the input of
    an example. Files are read in the problem's folder and in the agent's own temporary one ($TMPDIR/kilo, where Kilo
    puts them), nowhere else: ValueError."""
    given = given.strip()
    if not re.fullmatch(r"[^\s()]+", given) or not (given.endswith(".lp") or "/" in given):
        return given  # facts, or the name of an example
    for folder in _folders(node):
        file = (folder / given).resolve()
        if file.is_relative_to(folder) and file.is_file():
            names = {e.input.resolve(): e.name for e in node.examples}
            return names[file] if file in names else file.read_text()
    raise ValueError(f"there is no file {given} in the problem's folder or in your temporary folder: give the path of "
                     "a file there, or the facts")


def run(node: Node, program: str, given: str, show=None, judge: bool = False) -> str:
    """run_program, with what tiger finds in the program (mistakes.notes) as a reminder."""
    try:
        given = from_file(node, given)
    except ValueError as e:
        return f"Nothing run: {e}."
    said = run_program(node, program, given, predicates(show), judge=judge)
    if notes := mistakes.notes(node, program):
        said += "\n" + reminder("\n".join(notes))
    return said


def rejecting(node: Node, code: str, given: str, rules: str = "", seconds: float = REJECTING_SECONDS) -> list[str]:
    """The constraints of code whose removal gives an answer set on given (with rules), up to a few, tried for at
    most seconds in all (one clingo run each)."""
    try:
        statements = templates.statements(code)
    except ValueError:
        return []
    found, start = [], time.monotonic()
    for i, s in enumerate(statements):
        if not mutants.removable(s) or len(found) >= 3:
            continue
        if time.monotonic() - start > seconds:
            break
        rest = "\n".join(str(t) for j, t in enumerate(statements) if j != i)
        if not run_program(node, rest + "\n" + rules, given, None).startswith("No answer set"):
            found.append(f"`{s}`")
    return found


def told_apart(node: Node, untested: list[str], ran: list[str]) -> list[tuple[str, str]]:
    """The untested constraints of the solution that an input of ran tells apart (the solution has no answer set on
    it, without the constraint it has some), each with the latest such input (ran: the latest last)."""
    code = node.solution
    if not untested or not ran or code is None:
        return []
    try:
        statements = templates.statements(code)
    except ValueError:
        return []
    found = []
    for constraint in untested:
        rest = [str(s) for s in statements if str(s) != constraint]
        if len(rest) == len(statements):
            continue
        for given in reversed(ran):
            if (run_program(node, code, given, None).startswith("No answer set")
                    and HAS_ANSWER.match(run_program(node, "\n".join(rest) + "\n", given, None))):
                found.append((constraint, given))
                break
    return found


def _relaxed_debug(expanded: str, facts: str) -> str:
    """With no answer set: the debug messages of the rules without their constraints, on the same input."""
    try:
        rules, constraints = checks._constraints(expanded)
    except RuntimeError:
        return ""
    if not constraints:
        return ""
    result = asp.solve("\n".join(rules) + "\n" + facts + "\n", 1, RUN_TIMEOUT)
    said = debugging.messages(result.models[0].atoms) if result.status == "SAT" and result.models else []
    return ("\nWithout the constraints there is one, and its debug messages say:\n"
            + "\n".join(f"  debug: {d}" for d in said[:debugging.SHOWN])) if said else ""


def is_shown(atom: str, show: list[str] | None) -> bool:
    """Whether run shows atom: one of the predicates asked for (name or name/arity), else any not named __x."""
    if not show:
        return not atom.startswith("__")
    name, _, rest = atom.partition("(")
    arity = _arity(atom) if rest else 0
    return any(s == name or s == f"{name}/{arity}" for s in (str(x).strip() for x in show))


def _arity(atom: str) -> int:
    """The number of arguments of a ground atom as clingo prints it."""
    depth, count = 0, 1
    for ch in atom[atom.index("(") + 1:-1]:
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        elif ch == "," and depth == 0:
            count += 1
    return count


VALID_ONLY = "valid; whether it is the best is not known"  # an optimization, on facts of the agent's own
JUDGE_RUN_TIMEOUT = 60  # seconds, at most, of each clingo call of judge() on facts of the agent's own


OWN = "your facts"


def draft(node: Node, path: str) -> str:
    """The program in a file of the agent's, in the folders from_file reads: ValueError."""
    file = next((f for folder in _folders(node) if (f := (folder / path.strip()).resolve()).is_relative_to(folder)
                 and f.is_file()), None)
    if file is None:
        raise ValueError(f"there is no file {path.strip()} in the problem's folder: give the path of the draft, or leave "
                         "it empty for solution.lp")
    return file.read_text()


def to_judge(node: Node, code: str, given: str) -> tuple[str, list[str]]:
    """The input to judge code on, as from_file gives it, and the names of the verdicts to come; ValueError: what to
    answer when there is nothing to judge."""
    try:
        given = from_file(node, given)
    except ValueError as e:
        raise ValueError(f"Nothing judged: {e}.") from None
    if not code.strip():
        raise ValueError("Nothing to judge: the program is empty.")
    chosen = [e.name for e in node.examples if given in ("", e.name)]
    if chosen:
        return given, chosen
    if not given:
        raise ValueError("There are no examples: give facts.")
    if re.fullmatch(r"[A-Za-z_][\w-]*", given) and given not in node.inputs:
        raise ValueError(f"There is no example {given!r}: the examples are "
                         f"{', '.join(e.name for e in node.examples) or '(none)'}; or give facts.")
    if checks.judge_command(node) is None:
        raise ValueError("This problem has no judge: only its examples have a verdict. Use run to see the answer sets on "
                         "your facts.")
    return given, [OWN]


def judge_each(node: Node, code: str, given: str, tell) -> None:
    """tell(name, verdict and seconds) for each input of to_judge, when it is known: code (its templates not expanded) on
    every example (given empty), on one (its name), or on facts of the agent's own, whose answer sets the problem's judge
    accepts or rejects. No diagnosis: check and run give it."""
    chosen = [e for e in node.examples if given in ("", e.name)]
    if not chosen:
        start = time.monotonic()
        status, said = _judge_facts(node, code, given)
        return tell(OWN, f"{status} in {time.monotonic() - start:.1f}s: {said}")
    try:
        program = checks.expand(node, code)
    except Exception as e:
        for example in chosen:
            tell(example.name, f"{checks.ERROR}: template expansion: {e}")
        return

    def one(example) -> None:
        start = time.monotonic()
        o = checks.check(node, example, program, diagnose=False)
        tell(example.name, f"{o.status} in {time.monotonic() - start:.1f}s" + (f": {o.reason}" if o.reason else ""))
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(one, chosen))


def _judge_facts(node: Node, code: str, facts: str) -> tuple[str, str]:
    try:
        asp.parse_atoms(facts)
    except ValueError as e:
        return "no verdict", f"the input is not a set of facts: {e}"
    try:
        program = checks.expand(node, code)
    except Exception as e:
        return checks.ERROR, f"template expansion: {e}"
    try:
        found = checks.judged_outputs(node, program, facts, JUDGE_RUN_TIMEOUT)
    except checks.Failed as e:
        return e.status, str(e) or e.status
    if not found:
        return "no verdict", ("the program has no answer set on these facts, so there is nothing to judge: right only if "
                              "they have no solution")
    for output in found:
        accepted, said = checks.judge_facts(node, facts, output)
        if accepted is None:
            return "no verdict", said
        if not accepted:
            return checks.FAIL, f"the judge rejects an answer set: {said}"
    accepts = "the judge accepts " + ("the answer set" if len(found) == 1 else f"the {len(found)} answer sets tried")
    return checks.PASS, accepts + (f": {VALID_ONLY}" if checks.best_known(node) else "")


def run_program(node: Node, program: str, given: str, show: list[str] | None = None, judge: bool = False) -> str:
    """The first answer sets of program on an example of node or on facts (the predicates asked for, or all but
    those named __x), or the error, with the lines it points at. judge: program is the solution (no rules added),
    and on facts the problem's judge, when it has one, says whether its answer sets are right."""
    example = next((e for e in node.examples if e.name == given.strip()), None)
    if example is None and re.fullmatch(r"[A-Za-z_][\w-]*", given.strip()) and given.strip() not in node.inputs:
        return (f"There is no example {given.strip()!r}: the examples are "
                f"{', '.join(e.name for e in node.examples) or '(none)'}; or give facts.")
    facts = example.input.read_text() if example else given
    note = ""
    try:
        pasted = {f"{n}/{a}" for n, a in lint.defined_and_used(program)[0]} & set(node.inputs)
    except Exception:
        pasted = set()
    if pasted:
        note = (f"\n(The program defines {', '.join(sorted(pasted))}, input of this node: give an example's name as "
                f"input instead of copying its facts, and keep them out of the program you check.)")
    try:
        expanded = templates.expand(node, program)
    except ValueError as e:
        what = checks.expansion_error(program)
        hint = " (does every rule end with a period?)" if "unexpected EOF" in str(e) else ""
        return (f"It does not run: {what}: {e}{hint}" if what != "template expansion"
                else f"It does not expand: {e}{hint}")
    result = asp.solve(expanded + "\n" + facts + "\n", RUN_MODELS + 1, RUN_TIMEOUT)  # one more: are there more?
    if result.status in ("ERROR", "TIMEOUT"):
        error = f"{result.status.lower()}: {result.error}"
        if result.status == "TIMEOUT" and not lint.unbounded_recursion(program):  # else lint says why already
            error = "\n".join([error, *asp.profile(expanded + "\n" + facts + "\n", RUN_TIMEOUT, program,
                                                    templates.origins(node, program)).lines()])
        if result.status == "ERROR":
            explained = checks.error_lines(result.error, program, expanded + "\n" + facts)  # clingo ran both
            error = ("error:\n" + "\n".join(f"- {e}" if e.startswith("line ") else e for e in explained)
                     if explained[0] != result.error else "\n".join([error, *explained[1:]]))
        return error + note
    if result.status == "UNSAT":
        return (f"No answer set (on {'example ' + example.name if example else 'the facts given'})."
                + _relaxed_debug(expanded, facts) + note)
    shown, seen = [], {}
    for i, m in enumerate(result.models[:RUN_MODELS], 1):
        text = checks.facts_text([a for a in m.atoms if is_shown(a, show)])
        cost = f" (cost {m.cost})" if m.cost else ""
        if text in seen:  # in graeco_latin, two answer sets alike on the predicates shown read as one
            shown.append(f"answer set {i}{cost}: the same as answer set {seen[text]} on the predicates shown (they "
                         f"differ in others)")
            continue
        seen[text] = i
        shown.append(f"answer set {i}{cost}: " + (text if len(text) <= RUN_CHARS else text[:RUN_CHARS] + " ..."))
        if said := debugging.messages(m.atoms):  # shown whatever show says: an assertion of the program broke
            shown += [f"  debug: {d}" for d in said[:debugging.SHOWN]]
    if judge and example is None:  # facts of the agent's own: is the solution right on them?
        for i, m in enumerate(result.models[:checks.JUDGED], 1):
            if (verdict := checks.judge_of_facts(node, facts, m.atoms)) is None:
                break
            accepted, said = verdict
            shown.append(f"the problem's judge accepts answer set {i}" if accepted
                         else f"the problem's judge rejects answer set {i}: {said}")
    count = len(result.models)
    head = (f"{RUN_MODELS + 1}+ answer sets (more than {RUN_MODELS}: the first {RUN_MODELS} shown; check counts "
            f"them on the output predicates)" if count > RUN_MODELS  # in graeco_latin, "3 (the first ones)" was
            # read as exactly 3 for two sessions, against check's "4 or more"
            else f"{count} answer set{'s' if count != 1 else ''} (all of them)" if count > 1
            else "1 answer set")
    return head + ":\n" + "\n".join(shown) + note
