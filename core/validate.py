"""The checks with clingo, no LLM.

read_test: a test of a library template (dumbo-asp's) in the form the library keeps.
example_errors: what is wrong in a run of an encoding on an instance, against what the instance must give.
output_errors: the atoms the problem asks for that an encoding does not show, from the text of the problem.
gives_output: whether a program is given its output, in place of finding it: a test of the rules, not an encoding.
holds_input: whether it holds facts the instance gives: right on that instance alone."""

import re

from clingo import ast

from core.asp import EXAMPLE_GROUND, SOLVE_EXAMPLE, analyze, atoms_of, run_limited, shorten, signature, statements, to_ascii

_ATOM = re.compile(r"\b([a-z_][A-Za-z0-9_']*\([^()]*\))")
WRONG_ATOMS = 40  # atoms shown of an answer set the checker does not accept
PAIR = re.compile(r"\(\s*([\w']+)\s*,\s*([\w']+)\s*\)")  # (template predicate, new name) in an __apply_template__ call


def text_of(value) -> str:
    """A json value as text: a list becomes its lines."""
    return "\n".join(map(str, value)) if isinstance(value, list) else str(value or "")


def read_test(obj: dict) -> dict:
    """A test from json or yaml: case, facts, and what the code must give on its visible (unsat, exactly, contains,
    count, answers; none: an answer set exists). template: the library template it is written on. ValueError when an
    atom or a number cannot be read."""
    test = {"case": str(obj.get("case") or "").strip(), "facts": to_ascii(text_of(obj.get("facts"))).strip()}
    if str(obj.get("unsat")).lower() == "true":
        test["unsat"] = True
    for key in ("exactly", "contains"):
        if obj.get(key):
            test[key] = atoms_of(text_of(obj[key]))
    if isinstance(obj.get("count"), dict) and obj["count"]:
        test["count"] = {str(k).split("/")[0].strip(): int(v) for k, v in obj["count"].items()}
    if isinstance(obj.get("answers"), list):
        test["answers"] = [atoms_of(text_of(a)) for a in obj["answers"]]
    if obj.get("template"):
        test["template"] = str(obj["template"])
    return test


_HEADING = re.compile(r"^#+\s*(.*)$", re.M)
_ASKED = re.compile(r"^\s*(?:[-*]\s+)?(?:Output format:\s*)?`?([a-z]\w*)\(([A-Z]\w*(?:\s*,\s*[A-Z]\w*)*)\)`?(?=\s*:|\s+for\b)", re.M)


def output_asked(problem: str) -> dict[str, str]:
    """The atoms a problem asks for, name/arity -> as its text writes them (assign(R,C,V)): those that open a line of its
    section on the output, or follow "Output format:". {} when the text has no such line."""
    parts = _HEADING.split(problem)  # text, heading, text, heading, text...
    about = [body for title, body in zip(parts[1::2], parts[2::2]) if title.lower().startswith("output")]
    about += [line for line in problem.splitlines() if line.startswith("Output format:")]
    return {f"{m.group(1)}/{m.group(2).count(',') + 1}": f"{m.group(1)}({re.sub(r'\s+', '', m.group(2))})" for text in about for m in _ASKED.finditer(text)}


def shown(program: str) -> set[str]:
    """The predicates (name/arity) a program shows: those of its #show, all it defines when it has none."""
    found, any_show = set(), False
    for s in statements(program)[0]:
        if s.ast_type == ast.ASTType.ShowSignature:
            any_show = True
            found |= {f"{s.name}/{s.arity}"} if s.name else set()
        elif s.ast_type == ast.ASTType.ShowTerm:
            any_show = True
            found |= {signature(s.term)} - {None}
    return found if any_show else analyze(program).heads


def output_errors(program: str, asked: dict[str, str]) -> list[str]:
    """What the problem asks for and a program does not show, with what it shows under the same name."""
    has = shown(program) if asked else set()
    errors = []
    for wanted in [s for s in asked if s not in has]:
        same = sorted(s for s in has if s.split("/")[0] == wanted.split("/")[0])
        errors.append(f"the output does not have the form problem.md asks for: it asks for {asked[wanted]}, that is {wanted}, and the encoding "
                      + (f"shows {', '.join(same)}: another number of arguments is another predicate, and a pair (X,Y) counts as one argument" if same else "does not show it")
                      + f". Show it in that form: #show {asked[wanted]} : ..., with the conditions that give its arguments")
    return errors


_VARIABLE = re.compile(r"(?<![\w'])_*(?:[A-Z]|(?<=_)(?!\w))")


def gives_output(program: str, asked: dict[str, str], expected=None) -> bool:
    """Whether a program writes down atoms of the output, in place of finding them, as to test its rules on a known solution: as
    facts, or each one required by a constraint (:- not reach(c).). One constraint alone may only choose among equal
    solutions: it counts when it requires the whole expected output."""
    facts, required = set(), set()
    for s in statements(program)[0]:
        if s.ast_type != ast.ASTType.Rule or s.head.ast_type != ast.ASTType.Literal or len(s.body) > 1:
            continue
        literal, found = (s.body[0], required) if s.body else (s.head, facts)
        sign = ast.Sign.Negation if s.body else ast.Sign.NoSign
        if s.body and str(s.head) != "#false" or literal.ast_type != ast.ASTType.Literal or literal.sign != sign:
            continue
        if literal.atom.ast_type == ast.ASTType.SymbolicAtom and signature(literal.atom.symbol) in asked and not _VARIABLE.search(str(literal.atom)):
            found.add(re.sub(r"\s+", "", str(literal.atom)))
    whole = {a for a in _ATOM.findall(re.sub(r"\s+", "", expected))} if isinstance(expected, str) else set()
    return bool(facts) or len(required) > 1 or bool(required and whole and whole <= required)


def holds_input(program: str, facts: str) -> bool:
    """Whether a program has facts of a predicate the instance gives, as when an instance is copied into it: on the other
    instances they would mix with theirs."""
    return bool(analyze(program).facts & analyze(facts).facts)


def is_unsat(expected: str) -> bool:
    """The expected result says there is no answer set."""
    return expected.strip().upper().rstrip(".") in ("UNSAT", "UNSATISFIABLE", "NO SOLUTION")


def example_errors(code: str, expected: str, output: list[str], result: dict, report: dict, optimize: bool) -> list[str]:
    """Errors of a run on the example against the expected output (UNSAT, or atoms, or a judge of the answer sets);
    sets report["match"]. Expected atoms are the answer of the instance: the only answer set on the output predicates
    (an instance with many answers comes with a judge), as an expected UNSAT means no answer set."""
    if callable(expected):
        return judged(expected, result, report)
    if is_unsat(expected):
        report["match"] = result["status"] == "UNSAT"
        return [] if report["match"] else [f"the program is {result['status']}, but it must have no answer set"]
    if result["status"] != "SAT":
        return [f"the program is {result['status']}, it must have an answer set"]
    if constraints := expected_constraints(output, expected):
        errors = expected_errors(code + "\n" + constraints, expected, result, report, optimize)
        return errors or (other_answer(code, expected, output, report) if report["match"] else [])
    return []


def other_answer(code: str, expected: str, output: list[str], report: dict) -> list[str]:
    """Errors when the program has an answer set other than the expected output on the output predicates (two answer
    sets asked, projected on the output; with an optimization, optimal ones); sets report["match"]. An expected output
    is the answer of its instance, not one of several: an instance with many answers comes with a judge instead."""
    names = {o.split("/")[0] for o in output}
    found = run_limited(code + "".join(f"\n#show {o}." for o in output), models=2, timeout=SOLVE_EXAMPLE,
                        ground_limit=EXAMPLE_GROUND, project=True)
    answers = {frozenset(a for a in answer if a.split("(")[0] in names) for answer in found["answers"]}
    wanted = frozenset(a for a in _ATOM.findall(re.sub(r"\s+", "", expected)) if a.split("(")[0] in names)
    others = [a for a in answers if a != wanted]
    if found["status"] == "UNKNOWN" or not others:
        return []
    report["match"] = False
    extra, missing = sorted(others[0] - wanted), sorted(wanted - others[0])
    return [f"the expected output is the answer of this instance, but the program has more than one answer set on the "
            f"output: the expected output and another one, which has {' '.join(extra[:12]) or 'nothing more'} and lacks "
            f"{' '.join(missing[:12]) or 'nothing'}: a condition of the problem is missing or too weak"]


def judged(judge, result: dict, report: dict) -> list[str]:
    """Errors of a run judged by a function of an answer set (the contest's checker of a problem with many solutions:
    "" when it accepts the answer set, else why not), with the answer set it does not accept: its atoms of the output
    (judge.shown), or that it has none; sets report["match"]."""
    if result["status"] != "SAT":
        return [f"the program is {result['status']}, it must have an answer set"]
    wrong = next(((answer, said) for answer in result["answers"][-3:] if (said := judge(sorted(answer)))), None)
    report["match"] = wrong is None
    if wrong is None:
        return []
    atoms = sorted(getattr(judge, "shown", list)(wrong[0]), key=lambda a: [int(p) if p.isdigit() else p for p in re.split(r"(\d+)", a)])
    if not atoms:
        return [f"an answer set is not a solution: it is empty, it has no atom of the output. The checker says: {wrong[1]}"]
    return [f"an answer set is not a solution, the checker says: {wrong[1]}", f"that answer set: {shorten([atoms], WRONG_ATOMS)}"]


def expected_errors(code: str, expected: str, result: dict, report: dict, optimize: bool) -> list[str]:
    """Whether the expected output is an answer set, with the same cost when optimizing (sets report["match"]); an
    optimum not proven in time leaves match None, with a note; report["rejected"]: it is not an answer set."""
    forced = run_limited(code, models=0 if optimize else 1, timeout=SOLVE_EXAMPLE, ground_limit=EXAMPLE_GROUND)
    got = " ".join(result["answers"][-1]) if result["answers"] else "-"
    if forced["status"] == "UNKNOWN":  # not decided in time: not a proof that it is not an answer set
        report["match"], report["note"] = None, "the expected output was not checked: clingo did not decide it in time"
        return []
    if forced["status"] != "SAT":
        report["match"], report["rejected"] = False, True
        return [f"the expected output is not an answer set. Expected: {expected} Got: {got}"]
    if optimize and not (forced["costs"] and result["costs"]):
        report["match"], report["note"] = None, "the expected output is an answer set; its cost was not compared: the optimum was not proven in time"
        return []
    report["match"] = not optimize or forced["costs"][-1:] == result["costs"][-1:]
    if report["match"]:
        return []
    return [f"the expected output is an answer set, but its cost {forced['costs'][-1]} is not the program's "
            f"optimum {result['costs'][-1]}. Expected: {expected} Got: {got}"]


def expected_constraints(output: list[str], expected: str) -> str:
    """Constraints keeping only the answer whose output atoms are those of the expected output ("" if it lists none),
    for the output predicates it lists (another shown predicate, as a total, is free)."""
    arities = {s.split("/")[0]: int(s.split("/")[1]) for s in output}
    atoms = sorted({a for a in _ATOM.findall(re.sub(r"\s+", "", expected)) if a.split("(")[0] in arities})
    if not atoms:
        return ""
    given = {a.split("(")[0] for a in atoms}  # an output predicate the expected output does not list is not compared
    lines = [f"__expected_{a}." for a in atoms] + [f":- not {a}." for a in atoms]
    return "\n".join(lines + [only_expected(name, arity) for name, arity in arities.items() if name in given])


def only_expected(name: str, arity: int) -> str:
    """The constraint that rejects an atom of name/arity not in the expected output."""
    variables = ",".join(f"V{i}" for i in range(1, arity + 1))
    return f":- {name}({variables}), not __expected_{name}({variables})."
