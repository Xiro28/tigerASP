"""Run an encoding of the folder on its instances (the command run, and after every encoding the agent writes).

The encoding is expanded by dumbo-asp (core/templater.py expand: the templates it applies, each rule with its origin),
then run by clingo on every instance of the folder: grounding up to EXAMPLE_GROUND seconds, solving up to
SOLVE_EXAMPLE. What it gives is compared with what the instance must give (core/validate.py, as the composer of v1 did:
UNSAT, the atoms of the solution with the same cost when optimizing, or the checker of the contest), and measured:
seconds of grounding and solving, ground rules, and the ground rules counted by predicate in GROUND_COUNT seconds
(clingo --text), summed by origin (a subtask, a library template, the encoding's own rules, the instance).

The outcome of the run: error (clingo or dumbo-asp cannot run it: it does not count as an attempt), wrong (it runs, but
on some instance it is wrong, too large or too slow: an attempt), correct.
"""

import re
from collections import Counter

from core.asp import EXAMPLE_GROUND, GROUND_COUNT, SOLVE_EXAMPLE, ground_counts, run_limited
from core.folder import Folder
from core.templater import OWN, expand
from core.validate import example_errors

INSTANCE = "instance"  # the origin of the facts of an instance
_ATOM = re.compile(r"\b([a-z_][A-Za-z0-9_']*)\(([^()]*(?:\([^()]*\)[^()]*)*)\)")


def run_encoding(folder: Folder, k: int) -> dict:
    """Run encoding k on the instances of the folder; the result, also saved in runs/encoding_k.json."""
    folder.event("run", f"encoding {k}: running on {len(folder.instances())} instances", encoding=k)
    program, error, origins = expand(folder.encoding(k), folder.templates())
    if error:
        result = {"encoding": k, "status": "error", "error": error, "instances": {}, "by_origin": {}}
    else:
        instances = {name: on_instance(program, facts, folder.expected(name), origins) for name, facts in folder.instances().items()}
        result = {"encoding": k, "status": outcome(instances), "error": first_error(instances), "instances": instances,
                  "by_origin": dict(sum((Counter(i["by_origin"]) for i in instances.values()), Counter()).most_common())}
    folder.save_run(k, result)
    folder.event("run", f"encoding {k}: {summary(result)}", encoding=k, status=result["status"])
    return result


def on_instance(program: str, facts: str, expected, origins: dict[str, str]) -> dict:
    """The run of the program on one instance: its outcome against what it must give, and its measurements."""
    optimize = "#minimize" in program or "#maximize" in program or ":~" in program
    result = run_limited(program + "\n" + facts, models=0 if optimize else 3, timeout=SOLVE_EXAMPLE, ground_limit=EXAMPLE_GROUND)
    found = {"status": result["status"], "answer": (result["answers"] or [[]])[-1][:60], "ground_s": result.get("times", {}).get("ground"),
             "solve_s": result.get("times", {}).get("solve"), "rules": result.get("rules", 0), "stats": result.get("stats", "")}
    if result["error"]:
        return found | {"status": "ERROR", "error": result["error"], "errors": [f"clingo error: {result['error']}"], "match": False, "by_origin": {}}
    found["by_origin"] = by_origin(ground_counts(program + "\n" + facts, GROUND_COUNT), origins, facts)
    if result["status"] == "UNKNOWN" and any("grounding over" in m for m in result["messages"]):
        return found | {"errors": [f"the grounding takes more than {EXAMPLE_GROUND} s: the program grounds too many atoms"], "match": False}
    report = {"match": None}
    errors = example_errors(program + "\n" + facts, expected, output_of(expected), result, report, optimize)
    if errors and (result["status"] == "UNKNOWN" or (optimize and result["status"] == "SAT" and not result["answers"])):
        errors.append(f"the solving takes more than {SOLVE_EXAMPLE} s and is stopped")
    return found | {"errors": errors, "match": report["match"] if not errors else False}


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


def outcome(instances: dict[str, dict]) -> str:
    """error (clingo cannot run it), wrong (an instance with errors), correct."""
    if any(i["status"] == "ERROR" for i in instances.values()):
        return "error"
    return "wrong" if any(i["errors"] for i in instances.values()) else "correct"


def first_error(instances: dict[str, dict]) -> str:
    """clingo's error on the first instance that has one ("" when none)."""
    return next((i["error"] for i in instances.values() if i.get("error")), "")


def summary(result: dict) -> str:
    """One line on a run: its outcome, the instances right, the first problem."""
    if result["status"] == "error":
        return f"error: {' '.join(result['error'].split())[:300]}"
    right = sum(not i["errors"] for i in result["instances"].values())
    first = next((f"{n}: {i['errors'][0]}" for n, i in result["instances"].items() if i["errors"]), "")
    return f"{result['status']}, {right}/{len(result['instances'])} instances right" + (f"; {' '.join(first.split())[:300]}" if first else "")


def report(result: dict) -> str:
    """A run as the agent reads it: per instance the outcome, its errors, seconds and ground rules by origin."""
    if result["status"] == "error":
        return f"The encoding does not run: {result['error']}"
    lines = [f"Outcome: {summary(result)}"]
    for name, i in result["instances"].items():
        origins = ", ".join(f"{o} {n}" for o, n in list(i.get("by_origin", {}).items())[:8])
        lines.append(f"- {name}: {i['status']}, grounding {i['ground_s']} s, solving {i['solve_s']} s, {i['rules']} ground rules"
                     + (f" (counted by origin: {origins})" if origins else ""))
        lines += [f"    {' '.join(e.split())[:600]}" for e in i["errors"]]
    return "\n".join(lines)
