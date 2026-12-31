"""Run an encoding of the folder on its instances (the command run, and after every encoding the agent writes).

The encoding is expanded by dumbo-asp (core/templater.py), run by clingo on every instance (EXAMPLE_GROUND,
SOLVE_EXAMPLE seconds), compared with what the instance must give (core/validate.py), and measured: seconds, ground
rules, and ground rules by origin (a library template, the encoding's own rules, the instance), tied to the rules
and lines of the encoding that make them (own_rules). When it is UNSAT but must have an answer set, the run
says without which constraints it has one (unsat_causes), what each lacks and how it comes to be violated (missing, core/blame.py). When it has answer sets, but the
expected output is not one of them, the run says what rejects it (rejection). When it is wrong and an instance has a known
valid output (one of many), the run says whether the encoding admits it, its optimization aside (admission).

The outcome: error (it cannot run: not an attempt), wrong (wrong, too large or too slow somewhere: an attempt), correct."""

import re
import time
from collections import Counter

from clingo import ast

from core.asp import EXAMPLE_GROUND, GROUND_COUNT, HINTS, SOLVE_EXAMPLE, analyze, directive_error, ground_counts, run_limited
from core.blame import Blame, outside
from core.explosion import explosion, without_bounds
from core.shrink import heavy_keys, shrunk
from core.folder import Folder
from core.library import hidden_error, hidden_patterns
from core.templater import OWN, expand, located, own_part
from core.validate import example_errors, expected_constraints, output_asked, output_errors
from core.python_first import encoding_text, reference
from support import progress

INSTANCE = "instance"  # the origin of the facts of an instance
_ATOM = re.compile(r"\b([a-z_][A-Za-z0-9_']*)\(([^()]*(?:\([^()]*\)[^()]*)*)\)")


def run_encoding(folder: Folder, k: int) -> dict:
    """Run encoding k on the instances of the folder; the result, also saved in runs/encoding_k.json."""
    folder.event("run", f"encoding {k}: running on {len(folder.instances())} instances", encoding=k)
    program, error, origins = expand(folder.encoding(k))
    error = hidden_error(folder.encoding(k), hidden_patterns(folder.path)) or directive_error(folder.encoding(k)) or error  # a hidden
    # template, #include, #script or #program do not run
    if error:
        result = {"encoding": k, "status": "error", "error": error, "instances": {}, "by_origin": {}}
    else:
        code = folder.encoding(k)
        rules, own, form = own_rules(code), own_part(code), output_errors(program, output_asked(folder.problem()))
        given = inputs(folder)
        instances = {}
        for name, facts in folder.instances().items():
            progress.step("instance", f"encoding {k} on {name}: running", instance=name, status="running")
            instances[name] = on_instance(program, facts, folder.expected(name), origins, rules, own, form, given)
            progress.step("instance", f"encoding {k} on {name}: {'wrong' if instances[name]['errors'] else 'right'}", instance=name,
                          status="wrong" if instances[name]["errors"] else "right")
        result = {"encoding": k, "status": outcome(instances), "error": first_error(instances), "instances": instances, "optimum": optimum_note(program),
                  "causes": next((i["causes"] for i in instances.values() if i["status"] == "ERROR"), []),
                  "by_origin": dict(sum((Counter(i["by_origin"]) for i in instances.values()), Counter()).most_common())}
        if result["status"] == "wrong" and (known := reference(folder)):  # the outputs the Python program left (core/python_first.py)
            result["conditions"] = encoding_text(program, folder.instances()[known["instance"]], known)
        if HINTS:
            if unsat := first_unsat(instances, folder.instances()):
                progress.step("instance", f"encoding {k} is UNSAT on {unsat}: its constraints removed one at a time", instance=unsat, status="unsat")
                result["unsat"] = {"instance": unsat} | unsat_causes(program, folder.instances()[unsat], origins, rules)
            if rejected := first_rejected(instances, folder.instances()):
                result["rejection"] = {"instance": rejected} | rejection(program, folder.instances()[rejected], folder.expected(rejected), origins, rules)
            if result["status"] == "wrong" and (known := [n for n in instances if folder.possible(n)]):
                result["admission"] = {"instance": known[0]} | admission(program, folder.instances()[known[0]], folder.possible(known[0]), origins, rules,
                                                                         why=not only_slow(instances))
            if stopped := [n for n, i in instances.items() if any("the grounding takes more than" in e for e in i["errors"])]:
                least = min(stopped, key=lambda n: len(folder.instances()[n]))
                result["explosion"] = {"instance": least, "chain": explosion(program, folder.instances()[least], GROUND_COUNT)}
            if only_slow(instances):
                result["shrink"] = shrunk(own, program, heavy_keys(instances, result.get("explosion", {}).get("chain", [])))
    if result["status"] == "error":  # said on the encoding's lines, with the templates it comes from
        result["error"], result["templates"] = located(result["error"], folder.encoding(k))
    folder.save_run(k, result, "" if error else program)
    folder.event("run", f"encoding {k}: {summary(result)}", encoding=k, status=result["status"])
    return result


def inputs(folder: Folder) -> set[str]:
    """The predicates (name/arity) of the input of the problem: those of the facts of any instance of the folder. An instance may have
    none of one (no obstacle): the encoding that reads it there has no wrong name."""
    return set().union(*(analyze(facts).heads for facts in folder.instances().values())) if folder.instances() else set()


def on_instance(program: str, facts: str, expected, origins: dict[str, str], rules: dict | None = None, own: str = "",
                form: list[str] | None = None, given: set[str] | None = None) -> dict:
    """The run on one instance: its outcome and its measurements, with the heaviest own rules, and what in the encoding's
    own rules (own) is never true, doubtful or unsafe (core/causes.py, core/doubtful.py). form: what is wrong in the form of its output
    (core/validate.py output_errors), an error where it has answer sets."""
    optimize = "#minimize" in program or "#maximize" in program or ":~" in program
    result = run_limited(program + "\n" + facts, models=0 if optimize else 3, timeout=SOLVE_EXAMPLE, ground_limit=EXAMPLE_GROUND,
                         own=(own, facts, sorted(given or ())))
    found = {"status": result["status"], "answer": (result["answers"] or [[]])[-1][:60], "ground_s": result.get("times", {}).get("ground"),
             "solve_s": result.get("times", {}).get("solve"), "rules": result.get("rules", 0), "stats": result.get("stats", ""), "causes": result.get("causes", [])}
    if result["error"]:
        return found | {"status": "ERROR", "error": result["error"], "errors": [f"clingo error: {result['error']}"], "match": False, "by_origin": {}}
    counts = ground_counts(program + "\n" + facts, GROUND_COUNT)
    found["by_origin"] = by_origin(counts, origins, facts)
    found["heaviest"] = heaviest_rules(counts, rules or {}) if HINTS else []
    if result["status"] == "UNKNOWN" and any("grounding over" in m for m in result["messages"]):
        reason = found["causes"][0].split("\n")[0].rstrip(":") if found["causes"] else "the program grounds too many atoms"
        return found | {"errors": [f"the grounding takes more than {EXAMPLE_GROUND} s: {reason}"], "match": False}
    errors, report = answer_errors(program, facts, expected, result, form)
    if errors and result["status"] == "UNKNOWN":
        errors.append(f"the solving takes more than {SOLVE_EXAMPLE} s and is stopped")
    return found | {"errors": errors, "match": report["match"] if not errors else False} | ({"rejected": True} if report.get("rejected") else {})


def answer_errors(program: str, facts: str, expected, result: dict, form: list[str] | None = None) -> tuple[list[str], dict]:
    """What is wrong in the answers of a run on an instance, against what it must give (example_errors) and the form of the
    output (form), and the report on the match: the same check for an encoding and for a run of the tool clingo. A program that
    optimizes and proves no answer optimal in time is too slow there, as when the problem is scored."""
    optimize, report = "#minimize" in program or "#maximize" in program or ":~" in program, {"match": None}
    errors = example_errors(program + "\n" + facts, expected, output_of(expected), result, report, optimize)
    if optimize and result["status"] == "SAT" and not result["answers"]:
        errors.append(f"the solving takes more than {int(result.get('times', {}).get('solve', SOLVE_EXAMPLE))} s and is stopped: {UNPROVEN}")
    return ((form or []) + errors if result["status"] == "SAT" else errors), report


UNSAT_SECONDS = 10  # seconds of grounding and of solving of each of those runs
UNSAT_BUDGET = 180  # seconds of all the runs of unsat_causes on an encoding: they are taken from the time of the agent
UNPROVEN = "answers were found, but none is proven the best one, and an answer counts only when it is"
OPTIMIZES = ("this program optimizes (#minimize, #maximize or :~). Keep that only when the problem asks for the least or the most: when any "
             "solution is accepted, take it out, because clingo must also prove that no other solution is better.")
UNSAT_TRACED = 3  # constraints found by unsat_causes whose violation is traced (missing)
SHOWN = 6  # atoms shown of a predicate in the trace of a violation


def optimum_note(program: str) -> str:
    """What the model reads when its program (templates expanded) optimizes; "" when it does not."""
    return OPTIMIZES if re.search(r"#minimi[sz]e|#maximi[sz]e|:~", re.sub(r"%.*", "", program)) else ""


def first_unsat(instances: dict[str, dict], facts: dict[str, str]) -> str | None:
    """The smallest instance on which the program is UNSAT but must have an answer set (None when there is none)."""
    unsat = [n for n, i in instances.items() if i["status"] == "UNSAT" and any("must have an answer set" in e for e in i["errors"])]
    return min(unsat, key=lambda n: len(facts[n])) if unsat else None


def unsat_causes(program: str, facts: str, origins: dict[str, str], rules: dict) -> dict:
    """Why the program is UNSAT on an instance that must have an answer set: every constraint removed one at a time;
    found, those without which it has one, each with its text and line (in the encoding) or its template; when no
    constraint alone does it, the choices whose numbers of atoms (1 { ... } 1), taken away, give it one: choices; when none
    does, every two constraints removed together: pairs, the two without which it has one; of, the constraints."""
    statements, constraints = constraints_of(program)
    end, undecided = time.time() + UNSAT_BUDGET, []  # the runs that were stopped, or not made: they do not say UNSAT

    def sat_without(*out: int) -> bool:
        return sat([s for j, s in enumerate(statements) if j not in out])

    def sat_with(i: int, other) -> bool:
        return sat(statements[:i] + [other] + statements[i + 1:])

    def sat(kept: list) -> bool:
        if time.time() > end:
            undecided.append(None)
            return False
        rest = "\n".join(map(str, kept))
        status = run_limited(rest + "\n" + facts, models=1, timeout=UNSAT_SECONDS, ground_limit=UNSAT_SECONDS)["status"]
        if status not in ("SAT", "UNSAT"):
            undecided.append(status)
        return status == "SAT"

    def said(i: int) -> dict:
        return constraint_said(statements[i], origins, rules)

    found = []
    for i in constraints:
        if sat_without(i):
            found.append(said(i) | (missing(statements, i, facts) if len(found) < UNSAT_TRACED else {}))
    choices = [] if found else [said(i) for i in range(len(statements)) if (free := without_bounds(statements[i])) and sat_with(i, free)]
    pairs = [] if found or choices else [[said(i), said(j)] for n, i in enumerate(constraints) for j in constraints[n + 1:] if sat_without(i, j)]
    return {"found": found, "choices": choices, "pairs": pairs, "of": len(constraints), "undecided": len(undecided)}


def statements_of(code: str) -> list:
    """The statements of some code (none when it does not parse)."""
    found: list = []
    try:
        ast.parse_string(code, found.append)
    except RuntimeError:
        return []
    return found


def constraints_of(program: str) -> tuple[list, list[int]]:
    """The statements of a program, and which of them are constraints (none when it does not parse)."""
    statements = statements_of(program)
    return statements, [i for i, s in enumerate(statements) if s.ast_type == ast.ASTType.Rule and s.head.ast_type == ast.ASTType.Literal
                        and s.head.atom.ast_type == ast.ASTType.BooleanConstant and not s.head.atom.value]


def constraint_said(statement, origins: dict[str, str], rules: dict) -> dict:
    """A constraint: its text, and its line in the encoding or its template."""
    own = {text: line for entries in rules.values() for line, text in entries}
    text = " ".join(str(statement).split())
    template = next((origins[p] for p in sorted(predicates(statement.body)) if origins.get(p, OWN) != OWN), None)
    return {"rule": text, "line": own.get(text)} | ({"template": template} if text not in own and template else {})


NOT_MEANT = (ast.ASTType.ShowSignature, ast.ASTType.ShowTerm, ast.ASTType.Minimize)  # statements that reject no answer set


def first_rejected(instances: dict[str, dict], facts: dict[str, str]) -> str | None:
    """The smallest instance on which the program has answer sets, but not the expected output (None when there is none)."""
    rejected = [n for n, i in instances.items() if i["status"] == "SAT" and i.get("rejected")]
    return min(rejected, key=lambda n: len(facts[n])) if rejected else None


def rejection(program: str, facts: str, expected: str, origins: dict[str, str], rules: dict) -> dict:
    """What keeps the expected output from being an answer set of the program, its output fixed to it: the constraints
    without which it is one (kind "one"); when no one alone is enough, those that reject it on their own ("each"), or
    none ("together"); when it is not one even without constraints ("rules"), its atoms the other rules never derive,
    else those they derive besides it. {} when clingo does not decide it in UNSAT_SECONDS."""
    statements, constraints = constraints_of(program)
    fixed = expected_constraints(output_of(expected), expected)
    others = [str(s) for i, s in enumerate(statements) if i not in constraints and s.ast_type not in NOT_MEANT]

    def accepted(kept: list[int]) -> bool | None:
        code = "\n".join(others + [str(statements[i]) for i in kept] + [facts, fixed])
        status = run_limited(code, models=1, timeout=UNSAT_SECONDS, ground_limit=UNSAT_SECONDS)["status"]
        return {"SAT": True, "UNSAT": False}.get(status)

    without = accepted([])
    if without is None:
        return {}
    if not without:
        return {"kind": "rules"} | not_derived([s for i, s in enumerate(statements) if i not in constraints and s.ast_type not in NOT_MEANT],
                                               facts, expected)
    found = [constraint_said(statements[i], origins, rules) | (missing(statements, i, facts + "\n" + fixed) if n < UNSAT_TRACED else {})
             for n, i in enumerate(i for i in constraints if accepted([j for j in constraints if j != i]))]
    if found:
        return {"kind": "one", "found": found}
    alone = [constraint_said(statements[i], origins, rules) for i in constraints if accepted([i]) is False]
    return {"kind": "each" if alone else "together", "found": alone}


def admission(program: str, facts: str, possible: str, origins: dict[str, str], rules: dict, why: bool) -> dict:
    """Whether a valid output, one of many, is an answer set of the program, its optimization aside: kind "admitted",
    else, when asked why, what rejects it (rejection). {} when clingo does not decide it in UNSAT_SECONDS. A program
    that is only too slow is not asked why: it may leave that output out on purpose, to search less."""
    statements, _ = constraints_of(program)
    code = "\n".join([str(s) for s in statements if s.ast_type not in NOT_MEANT] + [facts, expected_constraints(output_of(possible), possible)])
    status = run_limited(code, models=1, timeout=UNSAT_SECONDS, ground_limit=UNSAT_SECONDS)["status"] if statements else "UNKNOWN"
    if status == "SAT":
        return {"kind": "admitted"}
    return rejection(program, facts, possible, origins, rules) if status == "UNSAT" and why else {}


def not_derived(others: list, facts: str, expected: str) -> dict:
    """Of an expected output that the rules without constraints do not give: its atoms no answer set derives, traced
    (needed); when there is none, the atoms of the output that come with all of its own (besides)."""
    code, output = "\n".join(map(str, others)) + "\n" + facts, output_of(expected)
    wanted = {f"{name}({args})" for name, args in _ATOM.findall(re.sub(r"\s+", "", expected))}
    brave = run_limited(code, models=0, timeout=UNSAT_SECONDS, ground_limit=UNSAT_SECONDS, options=("--enum-mode=brave",))
    derived = set(brave["answers"][-1]) if brave["answers"] else set()
    never = sorted(wanted - derived)
    if never:
        first = {a.split("(")[0]: a for a in reversed(never)}  # one of each predicate: the others have the same trace
        return {"never": never, "of": len(wanted), "complete": brave["status"] == "SAT",
                "needed": [traced(a, derived, others) for a in list(first.values())[:UNSAT_TRACED]]}
    pinned = run_limited(code + "".join(f"\n:- not {a}." for a in sorted(wanted)), models=1, timeout=UNSAT_SECONDS, ground_limit=UNSAT_SECONDS)
    besides = [a for signature in output for a in of_predicate(set(pinned["answers"][0]) - wanted, signature)] if pinned["answers"] else []
    return {"besides": besides}


def missing(statements: list, i: int, facts: str) -> dict:
    """What constraint i lacks, in the program without it: its variables' values in an answer set where its body
    holds, for each negated atom whether some answer set derives it (traced), and how the violation comes about
    (core/blame.py). {} when it cannot be traced."""
    kept = [s for j, s in enumerate(statements) if j != i and s.ast_type not in NOT_MEANT]
    rest = "\n".join(map(str, kept)) + "\n" + facts
    model = run_limited(rest, models=1, timeout=UNSAT_SECONDS, ground_limit=UNSAT_SECONDS)
    if model["status"] != "SAT" or not model["answers"]:
        return {}
    rule, atoms = statements[i], model["answers"][0]
    names = sorted(outside(list(rule.body)))
    head = f"__violated({','.join(names)})" if names else "__violated"
    probe = "\n".join(f"{a}." for a in atoms) + f"\n{head} :- {'; '.join(str(b) for b in rule.body)}.\n#show {head.split('(')[0]}/{len(names)}."
    found = run_limited(probe, models=1, timeout=UNSAT_SECONDS, ground_limit=UNSAT_SECONDS)
    if found["status"] != "SAT" or not found["answers"] or not found["answers"][0]:
        return {}
    values = dict(zip(names, split_arguments(found["answers"][0][0][len("__violated("):-1]) if names else []))
    brave = run_limited(rest, models=0, timeout=UNSAT_SECONDS, ground_limit=UNSAT_SECONDS, options=("--enum-mode=brave",))
    derived = set(brave["answers"][-1]) if brave["answers"] else set(atoms)
    needed = [traced(substituted(str(lit.atom), values), derived, kept) for lit in rule.body
              if lit.ast_type == ast.ASTType.Literal and lit.sign == ast.Sign.Negation and lit.atom.ast_type == ast.ASTType.SymbolicAtom]
    cautious = {"status": ""} if brave["status"] != "SAT" else run_limited(rest, models=0, timeout=UNSAT_SECONDS, ground_limit=UNSAT_SECONDS, options=("--enum-mode=cautious",))
    forced = set(cautious["answers"][-1]) if cautious["status"] == "SAT" and cautious["answers"] else None
    return {"violated": values, "needed": needed[:3], "complete": brave["status"] == "SAT",
            "blame": [plain(line) for line in Blame(kept + statements_of(facts), atoms, forced).lines(rule, values)]}


def of_predicate(atoms: set[str], signature: str) -> list[str]:
    """The atoms of a predicate (name/arity), sorted."""
    name, arity = signature.rsplit("/", 1)
    return sorted(a for a in atoms if a.split("(")[0] == name and (len(split_arguments(a[len(name) + 1:-1])) if "(" in a else 0) == int(arity))


def substituted(text: str, values: dict[str, str]) -> str:
    """An atom with its variables replaced by their values."""
    for name, value in values.items():
        text = re.sub(rf"(?<![\w']){re.escape(name)}(?![\w'])", value, text)
    return text


def traced(atom: str, derived: set[str], statements: list) -> dict:
    """An atom a violated constraint needs: whether it is derived, the atoms of its predicate, the rules defining it
    and what they read."""
    name = atom.split("(")[0].strip()
    arity = len(split_arguments(atom[len(name) + 1:-1])) if "(" in atom else 0
    pattern = re.escape(atom.replace(" ", ""))
    pattern = re.sub(r"(?<=[(,])_(?=[,)])", r"[^,()]+(?:\([^()]*\))?", pattern)
    signature = f"{name}/{arity}"
    same = of_predicate(derived, signature)
    reads: dict[str, list[str]] = {}
    rules = 0
    for s in statements:
        info = analyze(str(s))
        if signature in info.heads:
            rules += 1
            for used in sorted(info.used - {signature}):
                reads[used] = of_predicate(derived, used)
    return {"atom": atom.replace(" ", ""), "derived": any(re.fullmatch(pattern, a) for a in derived), "same": same, "reads": reads,
            "rules": rules}


def unsat_text(unsat: dict) -> str:
    """The constraints that make a program UNSAT, as the agent reads them."""
    def one(c: dict) -> str:
        if c.get("template_line"):
            return f"in the template {c['template']}, line {c['template_line']} of templates/{c['template']}.lp: {c['template_rule'][:200]}"
        return (f"in the template {c['template']}: " if c.get("template") and not c.get("line") else "") + c["rule"][:200]
    head = f"On {unsat['instance']}, its {unsat['of']} constraints removed one at a time"
    still = "no answer set was found" if unsat.get("undecided") else "it is still UNSAT"
    unsure = f" ({unsat['undecided']} of these runs were stopped or not made, for the time they take: they say nothing)" if unsat.get("undecided") else ""
    if unsat["found"]:
        traces = [trace_text(c) for c in unsat["found"] if c.get("violated") is not None]
        return f"{head}: without one of these it has an answer set: " + "; ".join(one(c) for c in unsat["found"]) + \
            ("".join("\n" + t for t in traces) if traces else "")
    if unsat.get("choices"):
        return (f"{head}: without any one of them {still}{unsure}. It has an answer set when one of these choices may take any number of atoms, so its "
                "numbers ask for too many or too few: " + "; ".join(one(c) for c in unsat["choices"]))
    if unsat.get("pairs"):
        return (f"{head}: without any one of them {still}{unsure}. Removed two at a time, it has an answer set without "
                "these two together: " + "; ".join(f"{one(a)} and {one(b)}" for a, b in unsat["pairs"]))
    if unsat.get("undecided"):
        return f"{head}, then two at a time: no answer set was found{unsure}."
    return f"{head}, then two at a time: it is still UNSAT, so no constraint and no two of them make it UNSAT."


def rejection_text(r: dict) -> str:
    """What rejects the expected output, as the agent reads it (rejection)."""
    return rejected_text(f"On {r['instance']}, why the expected output is not an answer set: ", r)


def admission_text(r: dict) -> str:
    """Whether the encoding admits the known valid output, as the agent reads it (admission)."""
    if r["kind"] == "admitted":
        return (f"On {r['instance']}, the known valid output ({r['instance']}.possible) is an answer set of the encoding, its "
                "optimization aside: its rules do not forbid too much there.")
    return rejected_text(
        f"On {r['instance']}, the known valid output ({r['instance']}.possible) is not an answer set of the encoding. It is one of "
        "many: this is no mistake when the encoding leaves it out on purpose (it keeps one of several equivalent outputs, or "
        "only better ones). Why: ", r)


def only_slow(instances: dict[str, dict]) -> bool:
    """Every instance that is not right was stopped by the time limits."""
    return all(i["status"] == "UNKNOWN" or any("is stopped" in e for e in i["errors"]) for i in instances.values() if i["errors"])


def rejected_text(head: str, r: dict) -> str:
    """What rejects an output (rejection), after its head."""
    listed = "; ".join((f"in the template {c['template']}: " if c.get("template") else "") + plain(c["rule"])[:200] for c in r.get("found", []))
    if r["kind"] == "one":
        only = "only this constraint rejects it" if len(r["found"]) == 1 else "without one of these constraints it is one"
        return f"{head}{only}: {listed}" + "".join("\n" + trace_text(c) for c in r["found"] if c.get("violated") is not None)
    if r["kind"] == "each":
        return f"{head}it breaks several constraints; each of these rejects it on its own: {listed}"
    if r["kind"] == "together":
        return f"{head}some constraints reject it only together, none of them on its own."
    head += "no constraint is the cause: even without constraints, the other rules (choices and definitions) do not give it. "
    if r.get("needed"):
        return f"{head}Of its {r['of']} atoms they never derive {some(r['never'])}.\n" + plain("\n".join(need_text(n, r["complete"]) for n in r["needed"]))
    if r.get("besides"):
        return f"{head}With all of its atoms they also derive {some(r['besides'])}."
    return f"{head}Its atoms are never all true together."


def some(found: list[str]) -> str:
    """How many atoms, and the first ones."""
    return "none" if not found else f"{len(found)} atoms: " + ", ".join(found[:SHOWN]) + (", ..." if len(found) > SHOWN else "")


def need_text(n: dict, complete: bool) -> str:
    """An atom that is needed: whether it is derived, and what its rules read (traced)."""
    said = "is derived in some answer set" if n["derived"] else f"is never derived in {'any answer set' if complete else f'the answer sets found in {UNSAT_SECONDS} s'}"
    reads = "No rule of the program defines it: only the instance gives it." if not n.get("rules") else \
        "The rules defining it read " + ("; ".join(f"{sig}: {some(found)}" for sig, found in n["reads"].items()) or "no other predicate") + "."
    return f"- it needs {n['atom']}, which {said}. {n['atom'].split('(')[0]} derives {some(n['same'])}. {reads}"


def trace_text(c: dict) -> str:
    """What a violated constraint lacks, as the agent reads it (missing)."""
    values = ", ".join(f"{k}={v}" for k, v in c["violated"].items())
    lines = [f"Without the constraint {plain(c['rule'])[:160]}, an answer set violates it{f' with {values}' if values else ''}."]
    return plain("\n".join(lines + [need_text(n, c.get("complete")) for n in c.get("needed", [])]))


def output_of(expected) -> list[str]:
    """The output predicates (name/arity) an expected output lists (none for UNSAT, a checker or any answer set)."""
    if not isinstance(expected, str):
        return []
    return sorted({f"{name}/{len(split_arguments(args))}" for name, args in _ATOM.findall(expected)})


def split_arguments(text: str) -> list[str]:
    """The arguments of an atom, split at the commas outside parentheses."""
    parts, depth, start = [], 0, 0
    for i, c in enumerate(text + ","):
        depth += (c == "(") - (c == ")")
        if c == "," and depth == 0:
            parts.append(text[start:i])
            start = i + 1
    return parts


def by_origin(counts: Counter, origins: dict[str, str], facts: str) -> dict[str, int]:
    """The ground rules counted by predicate, summed by origin: the template that defines the predicate (a constraint by
    its first local predicate, else its first predicate), the encoding's own rules, or the instance (its facts)."""
    given = {name for name, _ in _ATOM.findall(facts)} | set(re.findall(r"^\s*([a-z_]\w*)\s*\.", facts, re.M))
    found: Counter = Counter()
    for key, n in counts.items():
        name = key.removeprefix(":-")
        found[origins.get(name, INSTANCE if name in given and not key.startswith(":-") else OWN)] += n
    return dict(found.most_common())


def own_rules(code: str) -> dict[str, list[tuple[int, str]]]:
    """The encoding's own rules (not its template calls) by the key of their ground rules (core/asp.py ground_counts),
    each as (line, text). {} when the code does not parse."""
    found: dict[str, list[tuple[int, str]]] = {}

    def add(statement) -> None:
        if statement.ast_type != ast.ASTType.Rule:
            return
        heads = head_predicates(statement.head)
        if "__apply_template__" in heads:
            return
        keys = heads or {":-" + p for p in predicates(statement.body)}
        for key in keys:
            found.setdefault(key, []).append((statement.location.begin.line, " ".join(str(statement).split())))
    try:
        ast.parse_string(code, add)
    except RuntimeError:
        return {}
    return found


LOCAL_ID = re.compile(r"(_h[0-9a-f]{16}_\d+|_[0-9a-f]{8}_[0-9a-f]{4}_[0-9a-f]{4}_[0-9a-f]{4}_[0-9a-f]{12})+")  # what dumbo-asp adds
# to a local predicate: the id of its application (prefix "auto": h<digest>_<n>; without a prefix: a uuid)


def plain(text: str) -> str:
    """A rule, or a key of the ground counts, without the suffixes dumbo-asp gives the local predicates at each
    expansion: the names the template itself writes (__step)."""
    return LOCAL_ID.sub("", text)


def head_predicates(head) -> set[str]:
    """The predicates a rule's head defines (empty for a constraint)."""
    if head.ast_type == ast.ASTType.Literal:
        return predicates([head]) if head.atom.ast_type == ast.ASTType.SymbolicAtom else set()
    if head.ast_type in (ast.ASTType.Aggregate, ast.ASTType.Disjunction):
        return predicates([e.literal for e in head.elements])
    if head.ast_type == ast.ASTType.HeadAggregate:
        return predicates([e.condition.literal for e in head.elements])
    return set()


def predicates(nodes) -> set[str]:
    """The predicates of the atoms in some AST nodes (a classically negated one with its "-")."""
    found: set[str] = set()

    class Atoms(ast.Transformer):
        def visit_SymbolicAtom(self, atom):
            symbol = atom.symbol
            negated = symbol.ast_type == ast.ASTType.UnaryOperation
            symbol = symbol.argument if negated else symbol
            if symbol.ast_type == ast.ASTType.Function:
                found.add(("-" if negated else "") + symbol.name)
            return atom
    for node in nodes:
        Atoms()(node)
    return found


HEAVIEST = 5  # rules of the encoding shown with their ground rules


def heaviest_rules(counts: Counter, rules: dict[str, list[tuple[int, str]]]) -> list[dict]:
    """The encoding's own rules that make most ground rules: [{"key", "ground", "lines", "rules"}], the heaviest first."""
    return [{"key": key, "ground": n, "lines": [line for line, _ in rules[key]], "rules": [text for _, text in rules[key]]}
            for key, n in counts.most_common() if key in rules][:HEAVIEST]


def heaviest_text(heaviest: list[dict]) -> str:
    """The heaviest rules of an instance, as the agent reads them."""
    def one(h: dict) -> str:
        what = f"constraints on {h['key'][2:]}" if h["key"].startswith(":-") else h["key"]
        return f"{what}, {h['ground']} ground rules:" + "".join(f"\n        {rule[:200]}" for rule in h["rules"][:4])
    return "\n      ".join([""] + [one(h) for h in heaviest])


def right(result: dict | None) -> int:
    """The instances a run got right (-1 when it did not run)."""
    if not result or result.get("status") == "error":
        return -1
    return sum(not i["errors"] for i in result.get("instances", {}).values())


SLOWER_SECONDS, SLOWER_TIMES = 1, 2  # a run is slower than another by at least these seconds and at least this many times


def slower(result: dict, than: dict) -> bool:
    """Whether a run took clearly more seconds of clingo than another (seconds_of_both): a few hundredths on small instances are no
    reason to go back to an older encoding."""
    mine, other = seconds_of_both(result, than)
    return mine - other >= SLOWER_SECONDS and mine >= SLOWER_TIMES * other


def seconds_of_both(result: dict, other: dict) -> tuple[float, float]:
    """The seconds of clingo of two runs, in all, on the instances both got right."""
    def seconds(i: dict) -> float:
        return (i["ground_s"] or 0) + (i["solve_s"] or 0)
    both = [(seconds(i), seconds(other["instances"][n])) for n, i in result["instances"].items()
            if not i["errors"] and n in other["instances"] and not other["instances"][n]["errors"]]
    return sum(a for a, _ in both), sum(b for _, b in both)


def outcome(instances: dict[str, dict]) -> str:
    """error (clingo cannot run it), wrong (an instance with errors), correct."""
    if any(i["status"] == "ERROR" for i in instances.values()):
        return "error"
    return "wrong" if any(i["errors"] for i in instances.values()) else "correct"


def first_error(instances: dict[str, dict]) -> str:
    """clingo's error on the first instance that has one ("" when none)."""
    return next((i["error"] for i in instances.values() if i.get("error")), "")


NUMBERED = r"\bline \d+: | \(applied at line \d+\)"  # the numbers of lines in an error: the model does not see them


def summary(result: dict) -> str:
    """One line on a run: its outcome, the instances right, the first problem."""
    if result["status"] == "error":
        return f"error: {' '.join(re.sub(NUMBERED, '', result['error']).split())[:300]}"
    right = sum(not i["errors"] for i in result["instances"].values())
    first = next((f"{n}: {i['errors'][0]}" for n, i in result["instances"].items() if i["errors"]), "")
    return f"{result['status']}, {right}/{len(result['instances'])} instances right" + (f"; {' '.join(first.split())[:300]}" if first else "")


def report(result: dict, statistics: bool = True) -> str:
    """A run as the agent reads it: per instance the outcome, its errors and, with statistics, its seconds and ground
    rules by origin."""
    if result["status"] == "error":
        return f"The encoding does not run: {re.sub(NUMBERED, '', result['error'])}" + "".join(f"\nwhy: {c}" for c in result.get("causes", []))
    lines = [f"Outcome: {summary(result)}"] + ([f"note: {result['optimum']}"] if result.get("optimum") else []) + ([unsat_text(result["unsat"])] if result.get("unsat") else []) \
        + ([rejection_text(result["rejection"])] if result.get("rejection", {}).get("kind") else []) \
        + ([admission_text(result["admission"])] if result.get("admission", {}).get("kind") else []) + ([result["conditions"]] if result.get("conditions") else [])
    told = set()  # causes already said of an instance before
    for name, i in result["instances"].items():
        origins = ", ".join(f"{o} {n}" for o, n in list(i.get("by_origin", {}).items())[:8])
        lines.append(f"- {name}: {i['status']}" + (f", grounding {i['ground_s']} s, solving {i['solve_s']} s, {i['rules']} ground rules"
                     + (f" (counted by origin: {origins})" if origins else "") if statistics else ""))
        if statistics and i.get("heaviest"):
            lines.append(f"    the encoding's rules with most ground rules: {heaviest_text(i['heaviest'])}")
        lines += [f"    {' '.join(e.split())[:600]}" for e in i["errors"]]
        if i["errors"]:  # what is never true matters when the results are wrong
            lines += ["    " + c.replace("\n", "\n    ") for c in i.get("causes", []) if c not in told]
            told |= set(i.get("causes", []))
    return "\n".join(lines)
