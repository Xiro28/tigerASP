"""Run an encoding of the folder on its instances (the command run, and after every encoding the agent writes).

The encoding is expanded by dumbo-asp (core/templater.py expand: the templates it applies, each rule with its origin),
then run by clingo on every instance of the folder: grounding up to EXAMPLE_GROUND seconds, solving up to
SOLVE_EXAMPLE. What it gives is compared with what the instance must give (core/validate.py, as the composer of v1 did:
UNSAT, the atoms of the solution with the same cost when optimizing, or the checker of the contest), and measured:
seconds of grounding and solving, ground rules, and the ground rules counted by predicate in GROUND_COUNT seconds
(clingo --text), summed by origin (a subtask, a library template, the encoding's own rules, the instance), and for the
encoding's own rules tied to the rules that make them, with their line, through the AST (own_rules): also without a
decomposition the agent sees which of its rules make the grounding. The rules of the templates of the folder (tiger/S1)
are tied the same way to their line in the template (template_rules): a run too large, or UNSAT, points to the rules of
a template to fix, not only to the template.

When the program is UNSAT on an instance that must have an answer set, its constraints are removed one at a time
(unsat_causes) on the smallest such instance: the run says without which ones it has an answer set, with their line.
Such a constraint is often only where the failure shows (the goal: every bulb on), so for the first ones the run also
says what it lacks (missing): its variables' values in an answer set of the program without it, each atom its negated
literals need there, whether any answer set derives it, what its predicate derives, and what the rules defining it
read. On 2026-12-10 (v3p) robeep's final encodings were UNSAT for "every bulb on"; the cause, col(C) :- grid_size(_,C).
defining only the last column, so the robot never moved, was never found in 5 DEBUG steps.

The outcome of the run: error (clingo or dumbo-asp cannot run it: it does not count as an attempt), wrong (it runs, but
on some instance it is wrong, too large or too slow: an attempt), correct.
"""

import re
from collections import Counter

from clingo import ast

from core.asp import EXAMPLE_GROUND, GROUND_COUNT, SOLVE_EXAMPLE, analyze, ground_counts, rename, run_limited, variables
from core.folder import Folder
from core.templater import CALL, OWN, expand, located, unwrapped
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
        rules, inside = own_rules(folder.encoding(k)), template_rules(folder.encoding(k), folder.templates())
        instances = {name: on_instance(program, facts, folder.expected(name), origins, rules, inside) for name, facts in folder.instances().items()}
        result = {"encoding": k, "status": outcome(instances), "error": first_error(instances), "instances": instances,
                  "by_origin": dict(sum((Counter(i["by_origin"]) for i in instances.values()), Counter()).most_common())}
        if unsat := first_unsat(instances, folder.instances()):
            result["unsat"] = {"instance": unsat} | unsat_causes(program, folder.instances()[unsat], origins, rules, inside)
    if result["status"] == "error":  # said on the encoding's lines, with the templates it comes from
        result["error"], result["templates"] = located(result["error"], folder.encoding(k), folder.templates())
    folder.save_run(k, result, "" if error else program)
    folder.event("run", f"encoding {k}: {summary(result)}", encoding=k, status=result["status"])
    return result


def on_instance(program: str, facts: str, expected, origins: dict[str, str], rules: dict | None = None, inside: list | None = None) -> dict:
    """The run of the program on one instance: its outcome against what it must give, and its measurements. rules: the
    encoding's own rules by the predicate of their ground rules (own_rules), for the heaviest of them; inside: the rules
    of the templates (template_rules), for the heaviest of them."""
    optimize = "#minimize" in program or "#maximize" in program or ":~" in program
    result = run_limited(program + "\n" + facts, models=0 if optimize else 3, timeout=SOLVE_EXAMPLE, ground_limit=EXAMPLE_GROUND)
    found = {"status": result["status"], "answer": (result["answers"] or [[]])[-1][:60], "ground_s": result.get("times", {}).get("ground"),
             "solve_s": result.get("times", {}).get("solve"), "rules": result.get("rules", 0), "stats": result.get("stats", "")}
    if result["error"]:
        return found | {"status": "ERROR", "error": result["error"], "errors": [f"clingo error: {result['error']}"], "match": False, "by_origin": {}}
    counts = ground_counts(program + "\n" + facts, GROUND_COUNT)
    found["by_origin"] = by_origin(counts, origins, facts)
    found["heaviest"] = heaviest_rules(counts, rules or {})
    found["heaviest_inside"] = heaviest_inside(counts, inside or [])
    if result["status"] == "UNKNOWN" and any("grounding over" in m for m in result["messages"]):
        return found | {"errors": [f"the grounding takes more than {EXAMPLE_GROUND} s: the program grounds too many atoms"], "match": False}
    report = {"match": None}
    errors = example_errors(program + "\n" + facts, expected, output_of(expected), result, report, optimize)
    if errors and (result["status"] == "UNKNOWN" or (optimize and result["status"] == "SAT" and not result["answers"])):
        errors.append(f"the solving takes more than {SOLVE_EXAMPLE} s and is stopped")
    return found | {"errors": errors, "match": report["match"] if not errors else False}


UNSAT_CONSTRAINTS = 30  # constraints removed one at a time, at most, to find why a program is UNSAT (unsat_causes)
UNSAT_SECONDS = 10  # seconds of grounding and of solving of each of those runs
UNSAT_TRACED = 3  # constraints found by unsat_causes whose violation is traced (missing)
SHOWN = 6  # atoms shown of a predicate in the trace of a violation


def first_unsat(instances: dict[str, dict], facts: dict[str, str]) -> str | None:
    """The smallest instance on which the program is UNSAT but must have an answer set (None when there is none)."""
    unsat = [n for n, i in instances.items() if i["status"] == "UNSAT" and any("must have an answer set" in e for e in i["errors"])]
    return min(unsat, key=lambda n: len(facts[n])) if unsat else None


def unsat_causes(program: str, facts: str, origins: dict[str, str], rules: dict, inside: list | None = None) -> dict:
    """Why the program is UNSAT on an instance that must have an answer set: its constraints (rules with an empty head,
    from the AST of the program with its templates expanded) removed one at a time, the program run again without each;
    found: those without which it has an answer set, each with its text, its line in the encoding when it is one of the
    encoding's own rules (rules: own_rules), else the template it comes from, with its line there when found (inside:
    template_rules); tried: the constraints removed, of: all."""
    statements: list = []
    try:
        ast.parse_string(program, statements.append)
    except RuntimeError:
        return {"found": [], "tried": 0, "of": 0}
    constraints = [i for i, s in enumerate(statements) if s.ast_type == ast.ASTType.Rule and s.head.ast_type == ast.ASTType.Literal
                   and s.head.atom.ast_type == ast.ASTType.BooleanConstant and not s.head.atom.value]
    own = {text: line for entries in rules.values() for line, text in entries}
    applied = {e["applied"]: e for e in inside or []}
    found = []
    for i in constraints[:UNSAT_CONSTRAINTS]:
        rest = "\n".join(str(s) for j, s in enumerate(statements) if j != i)
        if run_limited(rest + "\n" + facts, models=1, timeout=UNSAT_SECONDS, ground_limit=UNSAT_SECONDS)["status"] == "SAT":
            text = " ".join(str(statements[i]).split())
            template = next((origins[p] for p in sorted(predicates(statements[i].body)) if origins.get(p, OWN) != OWN), None)
            at = applied.get(plain(text))
            where = {"template": at["template"], "template_line": at["line"], "template_rule": at["rule"]} if at and text not in own \
                else {"template": template} if text not in own and template else {}
            found.append({"rule": text, "line": own.get(text)} | where | (missing(statements, i, facts) if len(found) < UNSAT_TRACED else {}))
    return {"found": found, "tried": min(len(constraints), UNSAT_CONSTRAINTS), "of": len(constraints)}


def missing(statements: list, i: int, facts: str) -> dict:
    """What constraint i lacks, in the program without it (no #show, no optimization: every atom seen): violated, the
    values of its variables in one answer set where its body holds; needed, for each of its negated atoms there: the
    atom ("_" for an anonymous argument), whether some answer set derives it (brave consequences, complete when they
    were all found in UNSAT_SECONDS), the atoms of its predicate derived, and the predicates the rules defining it read,
    with their atoms derived. {} when it cannot be traced."""
    skip = (ast.ASTType.ShowSignature, ast.ASTType.ShowTerm, ast.ASTType.Minimize)
    kept = [s for j, s in enumerate(statements) if j != i and s.ast_type not in skip]
    rest = "\n".join(map(str, kept)) + "\n" + facts
    model = run_limited(rest, models=1, timeout=UNSAT_SECONDS, ground_limit=UNSAT_SECONDS)
    if model["status"] != "SAT" or not model["answers"]:
        return {}
    rule, atoms = statements[i], model["answers"][0]
    names = sorted(v for v in variables(rule.body) if not v.startswith("_"))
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
    return {"violated": values, "needed": needed[:3], "complete": brave["status"] == "SAT"}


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
    """An atom a violated constraint needs: whether it is derived (an anonymous argument matches any), the atoms of its
    predicate derived, the rules defining it (0: only the instance gives it) and the predicates they read with their atoms
    derived."""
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
        where = f"line {c['line']}" if c.get("line") else f"in the template {c['template']}" if c.get("template") else "the encoding"
        return f"{where}: {c['rule'][:200]}"
    head = f"On {unsat['instance']}, its constraints removed one at a time ({unsat['tried']} of {unsat['of']})"
    if not unsat["found"]:
        return f"{head}: without any one of them it is still UNSAT, so no constraint alone makes it UNSAT."
    traces = [trace_text(c) for c in unsat["found"] if c.get("violated") is not None]
    return f"{head}: without one of these it has an answer set: " + "; ".join(one(c) for c in unsat["found"]) + \
        ("".join("\n" + t for t in traces) if traces else "")


def trace_text(c: dict) -> str:
    """What a violated constraint lacks, as the agent reads it (missing)."""
    def atoms(found: list[str]) -> str:
        return "none" if not found else f"{len(found)} atoms: " + ", ".join(found[:SHOWN]) + (", ..." if len(found) > SHOWN else "")
    values = ", ".join(f"{k}={v}" for k, v in c["violated"].items()) or "no variables"
    lines = [f"Without the constraint {plain(c['rule'])[:160]}, an answer set violates it with {values}."]
    scope = "any answer set" if c.get("complete") else f"the answer sets found in {UNSAT_SECONDS} s"
    for n in c.get("needed", []):
        said = "is derived in some answer set" if n["derived"] else f"is never derived in {scope}"
        name = n["atom"].split("(")[0]
        reads = "No rule of the program defines it: only the instance gives it." if not n.get("rules") else \
            "The rules defining it read " + ("; ".join(f"{sig}: {atoms(found)}" for sig, found in n["reads"].items()) or "no other predicate") + "."
        lines.append(f"- it needs {n['atom']}, which {said}. {name} derives {atoms(n['same'])}. {reads}")
    return plain("\n".join(lines))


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
    """The encoding's own rules (not its __apply_template__ calls), from its AST, by the key its ground rules are counted
    with (core/asp.py ground_counts): the predicates of the head, ":-p" for a constraint on each predicate p of its body.
    Each rule as (line in the file, text). {} when the code does not parse."""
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


UUID = re.compile(r"(_[0-9a-f]{8}_[0-9a-f]{4}_[0-9a-f]{4}_[0-9a-f]{4}_[0-9a-f]{12})+")  # what dumbo-asp adds to a local predicate
PAIRS = re.compile(r"\(\s*([\w']+)\s*,\s*([a-z][\w']*)\s*\)")  # the renamings of a call: (template's predicate, new name)


def plain(text: str) -> str:
    """A rule, or a key of the ground counts, without the suffixes dumbo-asp gives the local predicates at each
    expansion: the names the template itself writes (__step)."""
    return UUID.sub("", text)


def template_rules(code: str, templates: dict[str, str]) -> list[dict]:
    """The rules of the folder's templates the encoding applies (tiger/S1), read from the template itself, as cat shows
    it: [{"template": S1, "line": its line there, "rule": the rule as the template writes it, "keys": the keys its ground
    rules are counted with (as own_rules), in the names of the run, "applied": the rule with the call's renamings}].
    The run's names are the call's renamings of the template's in and visible predicates; a local predicate keeps the
    template's name (the run's counts and rules are read with plain). A call of a library template inside the template
    stands for the predicates it renames."""
    found = []
    for m in CALL.finditer(code):
        name, call = m.group(1), m.group(0)
        rules = parsed(unwrapped(templates.get(name, ""))) if name.startswith("tiger/") else None
        if not rules:
            continue
        renamed = dict(PAIRS.findall(call[call.index(","):])) if "," in call else {}
        for r in rules:
            heads = head_predicates(r.head)
            if "__apply_template__" in heads:  # the predicates its renamings name
                heads = {new for _, new in PAIRS.findall(str(r.head))}
            keys = {renamed.get(h, h) for h in heads} or {":-" + renamed.get(b, b) for b in predicates(r.body)}
            text = " ".join(str(r).split())
            found.append({"template": name.removeprefix("tiger/"), "line": r.location.begin.line, "rule": text, "keys": keys,
                          "applied": " ".join(rename(text, renamed).split()) if renamed and "__apply_template__" not in text else text})
    return found


def parsed(code: str) -> list | None:
    """The rules of some code (None when it does not parse)."""
    found: list = []
    try:
        ast.parse_string(code, found.append, logger=lambda *_: None)
    except RuntimeError:
        return None
    return [s for s in found if s.ast_type == ast.ASTType.Rule]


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


def heaviest_inside(counts: Counter, inside: list[dict]) -> list[dict]:
    """The rules of the templates that make most ground rules: [{"template", "line", "rule", "ground"}], the heaviest
    first (a rule's ground rules: those counted with its keys)."""
    merged: Counter = Counter()
    for key, n in counts.items():
        merged[plain(key)] += n
    counts = merged
    by_rule: dict[tuple, int] = {}
    for e in inside:
        by_rule[(e["template"], e["line"], e["rule"])] = max(by_rule.get((e["template"], e["line"], e["rule"]), 0),
                                                              sum(counts.get(key, 0) for key in e["keys"]))
    ranked = sorted(((n, t, line, rule) for (t, line, rule), n in by_rule.items() if n), key=lambda x: -x[0])[:HEAVIEST]
    return [{"template": t, "line": line, "rule": rule, "ground": n} for n, t, line, rule in ranked]


def inside_text(heaviest: list[dict]) -> str:
    """The heaviest rules of the templates of an instance, as the agent reads them."""
    return "; ".join(f"{h['template']} line {h['line']} of templates/{h['template']}.lp ({h['rule'][:90]}): {h['ground']}" for h in heaviest)


def heaviest_text(heaviest: list[dict]) -> str:
    """The heaviest rules of an instance, as the agent reads them."""
    def one(h: dict) -> str:
        what = f"constraints on {h['key'][2:]}" if h["key"].startswith(":-") else h["key"]
        lines = ", ".join(str(line) for line in h["lines"][:4])
        return f"{what} (line{'s' if len(h['lines']) > 1 else ''} {lines}: {h['rules'][0][:90]}): {h['ground']}"
    return "; ".join(one(h) for h in heaviest)


def right(result: dict | None) -> int:
    """The instances a run got right (-1 when it did not run)."""
    if not result or result.get("status") == "error":
        return -1
    return sum(not i["errors"] for i in result.get("instances", {}).values())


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
    lines = [f"Outcome: {summary(result)}"] + ([unsat_text(result["unsat"])] if result.get("unsat") else [])
    for name, i in result["instances"].items():
        origins = ", ".join(f"{o} {n}" for o, n in list(i.get("by_origin", {}).items())[:8])
        lines.append(f"- {name}: {i['status']}, grounding {i['ground_s']} s, solving {i['solve_s']} s, {i['rules']} ground rules"
                     + (f" (counted by origin: {origins})" if origins else ""))
        if i.get("heaviest"):
            lines.append(f"    the encoding's rules with most ground rules: {heaviest_text(i['heaviest'])}")
        if i.get("heaviest_inside"):
            lines.append(f"    the templates' rules with most ground rules: {inside_text(i['heaviest_inside'])}")
        lines += [f"    {' '.join(e.split())[:600]}" for e in i["errors"]]
    return "\n".join(lines)
