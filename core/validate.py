"""The checks with clingo, no LLM (not the composer's LLM: it only reads their results).

check_subtask: the code of one agent alone. It must parse, define every "visible", not define its "in" (no facts for
it either), use only its "in", its "visible" and its own helper predicates, keep
in the tuple of every #sum element and weak constraint (also #minimize/#maximize) the variables of its
condition (equal tuples count once), and ground without errors or warnings ("in" declared with #defined).

run_test: the tests of a subtask, run on its code once the checks pass: those of its library template (from
dumbo-asp, core/library/tests.yaml), renamed as its writer applied the template, else those of the template designer.

check_program: the composed program on the example. It must ground and be satisfiable (unsatisfiable
when the expected output is UNSAT), and the expected output, when it lists atoms, must be an answer set.
"""

import re

from core.asp import (EXAMPLE_GROUND, GROUND, SOLVE_EXAMPLE, analyze, atoms_of, dropped_variables, ground_counts, names,
                      predicate_of, rename, rename_atom, run_limited, to_ascii)
from core.decomposer import Subtask, text_of

_ATOM = re.compile(r"\b([a-z_][A-Za-z0-9_']*\([^()]*\))")
TEST_MODELS = 50  # answer sets of a test enumerated (with #minimize/#maximize the optimal ones)
PAIR = re.compile(r"\(\s*([\w']+)\s*,\s*([\w']+)\s*\)")  # (template predicate, new name) in an __apply_template__ call


def check_subtask(subtask: Subtask) -> list[str]:
    """Errors of the code of a subtask (empty if it passes)."""
    if not subtask.code.strip():
        return ["there is no code"]
    info = analyze(subtask.code)
    if info.error:
        return [f"the code does not parse: {info.error}"]
    return interface_errors(subtask, info) or tuple_errors(subtask.code) or grounding_errors(subtask)


def tuple_errors(code: str) -> list[str]:
    """#sum elements and weak constraints that drop variables of their condition from the tuple."""
    return [tuple_error(text, tuple_, dropped) for text, tuple_, dropped in dropped_variables(code)]


def tuple_error(text: str, tuple_: list[str], dropped: list[str]) -> str:
    """Why an element that drops variables from its tuple is wrong, and the tuple to write."""
    named = [v for v in dropped if v != "_"]
    error = (f"in {text} the condition has {', '.join(dropped)} outside the tuple ({','.join(tuple_)}): equal tuples "
             f"count once, so two elements that differ only there add their weight once. Write the tuple "
             f"{','.join(tuple_ + named)}")
    return error + (", and name each _ in the condition and add it to the tuple" if "_" in dropped else "")


def interface_errors(subtask: Subtask, info) -> list[str]:
    """Outputs not defined, inputs defined (facts included), predicates read that are not inputs."""
    inputs = set(subtask.inputs)
    errors = [f"you must define {s}" for s in subtask.outputs if s not in info.heads]
    errors += [f"do not define {s}: it is an input of this subtask (its facts are given at solve time)" for s in sorted(info.heads & inputs)]
    return errors + [f"{s} is not in 'in' and not defined here: read only {', '.join(subtask.inputs) or 'nothing'}"
                     for s in sorted(info.used - info.heads - inputs)]


def grounding_errors(subtask: Subtask) -> list[str]:
    """clingo errors and warnings of the code alone, its inputs declared with #defined."""
    result = run_limited(declared(subtask.inputs) + "\n" + subtask.code, models=1)
    if result["error"]:
        return [f"clingo error: {result['error']}"]
    return [f"clingo: {m} (variables start with an uppercase letter, lowercase names are constants)"
            if "operation undefined" in m else f"clingo: {m}" for m in result["messages"]]


def declared(signatures: list[str]) -> str:
    """#defined for each name/arity, so that clingo does not warn when no rule defines it."""
    return "\n".join(f"#defined {s}." for s in signatures)


def read_test(obj: dict) -> dict:
    """A test from its json (template designer) or yaml (core/library/tests.yaml): case, facts, and what the code must give
    on them, on its visible: unsat (no answer set), exactly (in every answer set, the atoms of the predicates written are
    exactly these), contains (atoms every answer set contains), count ({predicate: N} in every answer set), answers
    (all the answer sets, one string of atoms each; with #minimize/#maximize the optimal ones); none of them: an
    answer set must exist. template: the library template on whose predicates it is written. ValueError for an atom
    or a number that cannot be read."""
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


def test_text(test: dict) -> str:
    """A test as the writers and the outputs show it."""
    case = f"{test['case']}: " if test.get("case") else ""
    return f"{case}facts {test['facts'] or '(none)'}; it must have {wanted(test)}"


def sets_text(found) -> str:
    """Answer sets in words: how many, then each one in braces with its atoms ({a b} {c}; {} for an empty one)."""
    found = list(found)
    return f"{len(found)} answer set{'' if len(found) == 1 else 's'}: " + " ".join("{" + " ".join(sorted(a)) + "}" for a in found)


def wanted(test: dict) -> str:
    """What a test requires, in words."""
    if test.get("unsat"):
        return "no answer set"
    parts = [f"in every answer set exactly these atoms of {', '.join(sorted({predicate_of(a) for a in test['exactly']}))}: "
             f"{' '.join(test['exactly'])}"] if test.get("exactly") else []
    parts += [f"every answer set with {' '.join(test['contains'])}"] if test.get("contains") else []
    parts += [f"{n} atoms of {p} in every answer set" for p, n in test.get("count", {}).items()]
    parts += [(f"exactly {sets_text(test['answers'])}" if test["answers"] else "no answer set")] if "answers" in test else []
    return "; ".join(parts) or "an answer set"


def run_test(subtask: Subtask) -> str:
    """The tests of a subtask on its code (those of a library template renamed as the writer applied it,
    runnable_tests): "" when they pass (or there is none), else what failed."""
    return "; ".join(f for t in runnable_tests(subtask)[0] if (f := test_failure(subtask, t)))


def test_failure(subtask: Subtask, test: dict) -> str:
    """What the code gives on a test it fails ("" when it passes): its answer sets on the facts, shown on its out,
    all of them up to TEST_MODELS (with #minimize/#maximize the optimal ones)."""
    shown = "".join(f"\n#show {s}." for s in subtask.outputs) or "\n#show."
    result = run_limited(f"{declared(subtask.inputs)}\n{subtask.code}\n{test['facts']}{shown}", models=TEST_MODELS, timeout=10, project=True)
    if result["error"]:
        return f"clingo error on the test: {result['error']}"
    if result["status"] == "UNKNOWN" and not result["answers"]:
        if any("grounding over" in m for m in result["messages"]):
            return (f"on the test the grounding takes more than {GROUND} s and is stopped: a recursion of your code does not "
                    "end (a value that grows at each step, a negation on what the rule itself defines) or grounds far too much")
        return "on the test the solving takes more than 10 s and is stopped"
    answers = list(dict.fromkeys(tuple(a) for a in result["answers"]))
    why = broken(test, result["status"], [set(a) for a in answers], len(result["answers"]) >= TEST_MODELS)
    if not why:
        return ""
    got = "no answer set" if not answers else sets_text(answers[:5]) + (" ..." if len(answers) > 5 else "")
    return f"the test fails: with the facts {test['facts'] or '(none)'} it must have {wanted(test)}, but {why}; it gives: {got}"


def broken(test: dict, status: str, answers: list[set], more: bool = False) -> str:
    """How the answer sets of a run break a test ("" when they do not). With "answers" the answer sets it gives, all of
    them (more: it gave TEST_MODELS, there may be others), must be exactly the expected ones: no answer set when they
    are []."""
    if "answers" in test:
        expected, got = {frozenset(a) for a in test["answers"]}, {frozenset(a) for a in answers}
        missing, extra = expected - got, got - expected
        shown = lambda found: sets_text(sorted(found, key=sorted)[:5]) + (" ..." if len(found) > 5 else "")
        why = ([f"it lacks {shown(missing)}"] if missing else []) + \
              ([f"it has unexpected {shown(extra)}"] if extra else []) + \
              ([f"it has more than {TEST_MODELS} answer sets"] if more else [])
        if why:
            return "; ".join(why)
    if test.get("unsat"):
        return "" if status == "UNSAT" else "it has an answer set"
    if not answers and "answers" not in test:
        return "it has no answer set"
    for answer in answers:
        if test.get("exactly"):
            shown = {predicate_of(a) for a in test["exactly"]}
            if (got := {a for a in answer if predicate_of(a) in shown}) != set(test["exactly"]):
                return f"an answer set has {' '.join(sorted(got)) or 'none of them'}"
        if missing := set(test.get("contains", [])) - answer:
            return f"an answer set lacks {' '.join(sorted(missing))}"
        for p, n in test.get("count", {}).items():
            if (k := sum(predicate_of(a) == p for a in answer)) != n:
                return f"an answer set has {k} atoms of {p}"
    return ""


def runnable_tests(subtask: Subtask) -> tuple[list[dict], list[str]]:
    """The tests to run on the code of a subtask, and why some are not run: a test of a library template (on the
    template's predicates) is renamed as the writer's __apply_template__ call renames them (on_subtask)."""
    tests, notes = [], []
    for test in subtask.tests:
        found = on_subtask(test, subtask) if test.get("template") else test
        (tests if isinstance(found, dict) else notes).append(found)
    return tests, notes


def on_subtask(test: dict, subtask: Subtask) -> dict | str:
    """A test of a library template on the predicates of the subtask, renamed as the writer's call renames the
    template's, or why it is not run: one of its predicates is not renamed onto an In/Visible (an adapter connects it)."""
    pairs = template_pairs(subtask.applied or subtask.code, test["template"])
    facts = atoms_of(test["facts"])
    given, shown = {predicate_of(a) for a in facts}, {predicate_of(a) for a in expected_atoms(test)} | set(test.get("count", {}))
    mapping = {p: pairs.get(p, p) for p in given | shown}
    wrong = sorted(p for p in given if mapping[p] not in names(subtask.inputs)) + sorted(p for p in shown if mapping[p] not in names(subtask.outputs))
    if wrong:
        return (f'a test of the template "{test["template"]}" is not run: your code does not rename its {", ".join(wrong)} '
                "onto an In or Visible of the subtask (an adapter connects it)")
    return renamed_test({k: v for k, v in test.items() if k != "template"}, mapping)


def renamed_test(test: dict, mapping: dict[str, str]) -> dict:
    """A test with its predicates renamed (old name -> new name), in its facts and in what it expects."""
    on = lambda atoms: [rename_atom(a, mapping) for a in atoms]
    found = test | {"facts": rename(test["facts"], mapping) if test["facts"].strip() else ""}
    found |= {k: on(test[k]) for k in ("exactly", "contains") if k in test}
    found |= {"count": {mapping.get(p, p): n for p, n in test["count"].items()}} if "count" in test else {}
    return found | ({"answers": [on(a) for a in test["answers"]]} if "answers" in test else {})


def expected_atoms(test: dict) -> list[str]:
    """Every atom a test expects."""
    return test.get("exactly", []) + test.get("contains", []) + [a for answer in test.get("answers", []) for a in answer]


def template_pairs(code: str, name: str) -> dict[str, str]:
    """The renaming (template predicate -> name) of the __apply_template__ calls of a template in some code."""
    calls = re.findall(rf'__apply_template__\(\s*"(?:@dumbo/)?{re.escape(name)}"(.*?)\)\s*\.', code, re.S)
    return dict(pair for call in calls for pair in PAIR.findall(call))


def is_unsat(expected: str) -> bool:
    """The expected result says there is no answer set."""
    return expected.strip().upper().rstrip(".") in ("UNSAT", "UNSATISFIABLE", "NO SOLUTION")


def check_program(program: str, facts: str, expected: str, output: list[str]) -> tuple[list[str], dict]:
    """Errors of the composed program on the example, and the report of the run (report["slow"]: clingo's statistics,
    when the solving was stopped after SOLVE_EXAMPLE seconds with errors: the search is too large)."""
    optimize = "#minimize" in program or "#maximize" in program or ":~" in program
    result = run_limited(program + "\n" + facts, models=0 if optimize else 3, timeout=SOLVE_EXAMPLE, ground_limit=EXAMPLE_GROUND)
    report = {"status": result["status"], "answers": result["answers"][-3:], "match": None}
    if result["error"]:
        return [f"clingo error: {result['error']}"], report
    if result["status"] == "UNKNOWN" and result["messages"][:1] == [f"grounding over {EXAMPLE_GROUND} s"]:
        report["grounded"] = ground_counts(program + "\n" + facts)  # which rules ground too much, for their writers
        return [f"on the example the grounding takes more than {EXAMPLE_GROUND} s: the program grounds too many atoms (it does not scale)"], report
    if not facts:
        return [], report
    errors = example_errors(program + "\n" + facts, expected, output, result, report, optimize)
    stopped = result["status"] == "UNKNOWN" or (optimize and result["status"] == "SAT" and not result["answers"])
    if errors and stopped and "no answer" not in result["messages"]:  # the solving was stopped: the search is too large
        report["slow"] = result.get("stats") or "-"  # for the writers of the subtasks that guess (composer too_slow)
        errors.append(f"on the example the solving takes more than {SOLVE_EXAMPLE} s and is stopped"
                      + (f"; clingo's statistics of that run: {result['stats']}" if result.get("stats") else ""))
    return errors, report


def example_errors(code: str, expected: str, output: list[str], result: dict, report: dict, optimize: bool) -> list[str]:
    """Errors of a run on the example against the expected output (UNSAT, or atoms, or a judge of the answer sets);
    sets report["match"]."""
    if callable(expected):
        return judged(expected, result, report)
    if is_unsat(expected):
        report["match"] = result["status"] == "UNSAT"
        return [] if report["match"] else [f"on the example the program is {result['status']}, but it must have no answer set"]
    if result["status"] != "SAT":
        return [f"on the example the program is {result['status']}, it must have an answer set"]
    if constraints := expected_constraints(output, expected):
        return expected_errors(code + "\n" + constraints, expected, result, report, optimize)
    return []


def judged(judge, result: dict, report: dict) -> list[str]:
    """Errors of a run judged by a function of an answer set (the contest's checker of a problem with many solutions:
    "" when it accepts the answer set, else why not); sets report["match"]."""
    if result["status"] != "SAT":
        return [f"on the example the program is {result['status']}, it must have an answer set"]
    complaints = [c for c in (judge(sorted(answer)) for answer in result["answers"][-3:]) if c]
    report["match"] = not complaints
    return [f"on the example an answer set is not a solution, the checker says: {complaints[0]}"] if complaints else []


def expected_errors(code: str, expected: str, result: dict, report: dict, optimize: bool) -> list[str]:
    """Whether the expected output is an answer set (with the same cost when optimizing); sets report["match"].
    When optimizing, the costs are compared only when both runs proved their optimum in time; else the match is
    None (not verified) and report["note"] says so: an optimum not proven in time is not an error of the program."""
    forced = run_limited(code, models=0 if optimize else 1, timeout=SOLVE_EXAMPLE, ground_limit=EXAMPLE_GROUND)
    got = " ".join(result["answers"][-1]) if result["answers"] else "-"
    if forced["status"] == "UNKNOWN":  # not decided in time: not a proof that it is not an answer set
        report["match"], report["note"] = None, "the expected output was not checked: clingo did not decide it in time"
        return []
    if forced["status"] != "SAT":
        report["match"] = False
        return [f"on the example the expected output is not an answer set. Expected: {expected} Got: {got}"]
    if optimize and not (forced["costs"] and result["costs"]):
        report["match"], report["note"] = None, "the expected output is an answer set; its cost was not compared: the optimum was not proven in time"
        return []
    report["match"] = not optimize or forced["costs"][-1:] == result["costs"][-1:]
    if report["match"]:
        return []
    return [f"on the example the expected output is an answer set, but its cost {forced['costs'][-1]} is not the program's "
            f"optimum {result['costs'][-1]}. Expected: {expected} Got: {got}"]


def expected_constraints(output: list[str], expected: str) -> str:
    """Constraints keeping only the answer whose output atoms are those of the expected output ("" if it lists none),
    for the output predicates it lists (another shown predicate, as a total the decomposer added, is free)."""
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
