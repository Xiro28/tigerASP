"""The encoding as blocks of rules in JSON (branch ast). The model never answers ASP text: it answers the rules of a
requirement of its plan, one JSON object for each rule, with its type and its parts, the literals written as ASP:
    {"type": "constraint", "body": ["assign(T,H)", "assign(U,H)", "given_by(T,P)", "given_by(U,P)", "T < U"]}
From the blocks the framework writes
    asp      the encoding clingo runs: one block for each requirement, in the order of the plan, opened by the line
             % R<n>: <text> (core/blame.py reads these lines);
    cnl      the same rules in a controlled natural language, from the meaning of each predicate in the spec;
and checks them, without the LLM:
    issues   each rule alone: the fields of its type, its syntax and safety (clingo grounds it alone), the arity of its
             predicates; the block: it reads only the inputs and what the blocks before it define, it defines what the
             spec says it defines and nothing another block defines;
    check    on the instances: the blocks so far must ground in time and, when an instance has an answer set, keep one,
             with the output the instance must give forced on the output predicates they already define.
A block that fails its check is the requirement at fault: it is fixed in its conversation, then split into smaller
requirements (SPLIT, in the agent)."""

import re
from typing import Literal

import clingo
from pydantic import BaseModel, ConfigDict, Field

from core.asp import EXAMPLE_GROUND, analyze, run_limited
from core.blame import block_of, forced
from core.templater import expand
from core.validate import is_unsat
from support.runner import own_rules, split_arguments, unsat_causes

CHECK_SOLVE = 30  # seconds of solving of the check of a block on an instance
TYPES = ("rule", "constraint", "weak", "show", "template")
CHOICE = re.compile(r"^(?P<lower>[^{}]*?)\s*\{(?P<elements>.*)\}\s*(?P<upper>[^{}]*)$", re.S)  # a head that chooses
SIGNATURE = re.compile(r"^-?[a-z_][A-Za-z0-9_']*/\d+$")
ATOM = re.compile(r"^(?P<not>(?:not\s+)*)(?P<name>-?[a-z_][A-Za-z0-9_']*)(?:\((?P<args>.*)\))?$", re.S)
UNSAFE = ("Every variable of a rule must occur in a positive atom of its body: an atom without not, outside a "
          "comparison and an aggregate. In a head that chooses, the variables of an element occur in its condition "
          "(after :) or in the body of the rule, which says for which cases the choice is made.")
NUMBER = ("Int", "Number", "Integer")  # the kinds of argument read as their term alone


class Rename(BaseModel):
    """A predicate of a template, and yours in its place."""
    template: str = Field(description="a predicate of the template")
    yours: str = Field(description="your predicate in its place")


class Rule(BaseModel):
    """One rule of a block. Its fields come in the order a rule is read, and head and body are always written (empty
    when not needed): the grammar of the server writes the fields in the order of the schema, so a field left out can
    no longer be written after the ones that follow it (on 2026-12-21 a choice with its bounds in fields of their own
    lost its body four times)."""
    model_config = ConfigDict(json_schema_extra={"required": ["type", "head", "body"]})
    type: Literal["rule", "constraint", "weak", "show", "template"] = Field(
        description="rule: the head holds when the body holds (a fact: no body), or the head chooses (a choice, with its "
                    "bounds, as ASP writes it) for each case of the body; constraint: the body is forbidden; weak: each "
                    "case of the body costs weight at level priority, once per terms; show: the predicate of the head is "
                    "shown; template: the library template named in the head is applied with renames")
    head: str = Field("", description="rule: one atom (busy(P,H)), or a choice with its bounds (1 { assign(T,H) : "
                                      "hour(H) } 1); show: name/arity (assign/2); template: its name (@lib/...); "
                                      "constraint and weak: empty")
    body: list[str] = Field(default_factory=list, description="the literals of the body, each one as ASP: an atom, not "
                                                              "and an atom, a comparison (T < U), an aggregate "
                                                              "(N = #count{ T : assign(T,H) }); empty for a fact")
    weight: str = Field("", description="weak: the cost of one case (a number, or a variable of the body)")
    priority: str = Field("", description="weak: its level (empty: 0)")
    terms: list[str] = Field(default_factory=list, description="weak: the terms that make two cases distinct costs "
                                                                "(the variables of the body that tell them apart)")
    renames: list[Rename] = Field(default_factory=list, description="template: each predicate of the template, with yours")


class Block(BaseModel):
    """The rules of one requirement."""
    id: str = Field(description="the requirement of your plan (R1, R2, ...); a new id adds a requirement")
    text: str = Field("", description="a new requirement only: what it asks, in plain words")
    rules: list[Rule] = Field(description="all its rules: they take the place of the block")


# ---------------------------------------------------------------- ASP


def clean(text: str) -> str:
    """A part of a rule as written, without spacing and a final full stop."""
    return " ".join(str(text).split()).rstrip(".").strip()


def rule_asp(rule: Rule) -> str:
    """A rule as clingo reads it."""
    body = ", ".join(b for b in map(clean, rule.body) if b)
    tail, head = (f" :- {body}" if body else ""), clean(rule.head)
    if rule.type == "rule":
        return f"{head}{tail}."
    if rule.type == "constraint":
        return f":- {body}."
    if rule.type == "weak":
        terms = "".join(f", {t}" for t in map(clean, rule.terms) if t)
        return f":~ {body}. [{clean(rule.weight) or 1}@{clean(rule.priority) or 0}{terms}]"
    if rule.type == "show":
        return f"#show {head}."
    renames = "".join(f", ({clean(r.template)}, {clean(r.yours)})" for r in rule.renames)
    return f'__apply_template__("{head.strip(chr(34))}"{renames}).'


def block_asp(id: str, text: str, rules: list[Rule]) -> str:
    """A block: its mark line, then its rules."""
    return "\n".join([f"% {id}: {' '.join(text.split())}"] + [rule_asp(r) for r in rules])


def program_asp(blocks: list[tuple[str, str, list[Rule]]]) -> str:
    """The encoding: its blocks (id, text, rules), in order."""
    return "\n\n".join(block_asp(*b) for b in blocks) + "\n"


# ---------------------------------------------------------------- the controlled natural language


def reading(atom: str, predicates: dict) -> str:
    """An atom in words: the meaning of its predicate (predicates: name -> (kinds of the arguments, meaning)) with
    each kind it names replaced by the argument (the Talk ... the Person -> the talk T ... the person P); the atom
    itself when its predicate has no meaning that names the kinds."""
    m = ATOM.match(clean(atom))
    if not m:
        return clean(atom)
    name, args = m.group("name"), split_arguments(m.group("args")) if m.group("args") else []
    kinds, meaning = predicates.get(name, ([], ""))
    said, start = meaning.strip().rstrip("."), 0
    if not said or len(kinds) != len(args):
        return clean(atom)
    for kind, term in zip(kinds, args):
        found = re.compile(rf"\b(?:(?:the|a|an) )?{re.escape(kind)}\b").search(said, start)
        if not found:
            return f"{clean(atom)} ({said})"
        article = found.group(0)[:-len(kind)]
        value = (f"some {kind.lower()}" if term == "_" else article + (term if kind in NUMBER else f"{kind.lower()} {term}"))
        said = said[:found.start()] + value + said[found.end():]
        start = found.start() + len(value)
    return said


def literal_cnl(literal: str, predicates: dict) -> str:
    """A literal in words: an atom by its meaning, not by "it is not true that"; a comparison or an aggregate as it is."""
    m = ATOM.match(clean(literal))
    if not m:
        return clean(literal)
    atom = clean(literal)[len(m.group("not")):]
    return ("it is not true that " if m.group("not").split().count("not") % 2 else "") + reading(atom, predicates)


def element_cnl(element: str, predicates: dict) -> str:
    """An element of a choice in words: its atom, and its condition."""
    atom, _, condition = clean(element).partition(":")
    conditions = [literal_cnl(c, predicates) for c in split_arguments(condition)] if condition.strip() else []
    return literal_cnl(atom, predicates) + (f", for each case where {' and '.join(conditions)}" if conditions else "")


def rule_cnl(rule: Rule, predicates: dict) -> str:
    """A rule in words."""
    body = " and ".join(literal_cnl(b, predicates) for b in rule.body if clean(b))
    if rule.type == "rule" and (choice := CHOICE.match(clean(rule.head))):
        lower, upper = clean(choice.group("lower")), clean(choice.group("upper"))
        bound = (f"exactly {lower}" if lower and lower == upper else f"between {lower} and {upper}" if lower and upper
                 else f"at least {lower}" if lower else f"at most {upper}" if upper else "any number")
        elements = "; ".join(element_cnl(e, predicates) for e in clean(choice.group("elements")).split(";") if e.strip())
        return (f"For each case where {body}, choose" if body else "Choose") + f" {bound} of: {elements}."
    if rule.type == "rule":
        head = " or ".join(literal_cnl(h, predicates) for h in clean(rule.head).split(";"))
        return f"{head}, when {body}." if body else f"{head}, always."
    if rule.type == "constraint":
        return f"It is forbidden that {body}."
    if rule.type == "weak":
        terms = ", ".join(map(clean, rule.terms))
        return (f"Each case where {body} costs {clean(rule.weight) or 1} at level {clean(rule.priority) or 0}" +
                (f", once for each {terms}" if terms else "") + ".")
    if rule.type == "show":
        return f"The answer shows {clean(rule.head)}."
    renames = ", ".join(f"its {clean(r.template)} being {clean(r.yours)}" for r in rule.renames)
    return f"The library template {clean(rule.head)} applies" + (f", {renames}" if renames else "") + "."


def block_cnl(id: str, text: str, rules: list[Rule], predicates: dict) -> str:
    """A block in words: its requirement, then each rule."""
    return "\n".join([f"{id}: {' '.join(text.split())}"] + [f"  {n}. {rule_cnl(r, predicates)}" for n, r in enumerate(rules, 1)])


def program_cnl(blocks: list[tuple[str, str, list[Rule]]], predicates: dict) -> str:
    """The encoding in words, block by block."""
    return "\n".join(block_cnl(*b, predicates) for b in blocks)


def meanings(spec) -> dict:
    """The predicates of a spec as the language reads them: name -> (kinds of the arguments, meaning)."""
    return {p.name: (list(p.arguments), p.meaning) for p in spec.predicates}


# ---------------------------------------------------------------- the checks without the LLM


def shape_issues(rule: Rule, library: set[str]) -> list[str]:
    """What a rule lacks, or has wrong, for its type."""
    found, head, body = [], clean(rule.head), [b for b in map(clean, rule.body) if b]
    if any(":-" in b for b in body + [head]):
        found.append("a part holds \":-\": write the head in \"head\" and each literal of the body in \"body\"")
    if rule.type == "rule" and not head:
        found.append("a rule needs its head")
    if rule.type in ("constraint", "weak"):
        if not body:
            found.append(f"a {rule.type} needs its body")
        if head:
            found.append(f"a {rule.type} has no head: put its atoms in the body, or make it a rule")
    if rule.type == "weak" and not clean(rule.weight):
        found.append("a weak needs its weight")
    if rule.type == "show" and not SIGNATURE.match(head):
        found.append(f"a show names one predicate as name/arity (assign/2), not {head or 'nothing'}")
    if rule.type == "template":
        if head.strip('"').lower() not in library:
            found.append(f"there is no template {head or '(no name)'} in the library (search_templates gives their names)")
        if not rule.renames:
            found.append("a template needs its renames: each predicate it reads or defines, with yours")
    return found


def clingo_error(code: str) -> str:
    """Why clingo cannot ground some code alone, without facts ("" when it can): its syntax and safety."""
    messages = []
    control = clingo.Control(["--warn=none"], logger=lambda _, m: messages.append(m.strip()))
    try:
        control.add("base", [], code)
        control.ground([("base", [])])
    except RuntimeError as e:
        text = "\n".join(messages) or str(e)
        return re.sub(r"<block>:\d+:\d+(-\d+)?: ", "", text)
    return ""


def defined(rules: list[Rule]) -> set[str]:
    """The predicates some rules define (name/arity), the helpers of templates (__) left out."""
    return {s for r in rules for s in predicates_of(r)[0] if not s.startswith("__")}


def predicates_of(rule: Rule) -> tuple[set[str], set[str]]:
    """What a rule defines and what it reads (name/arity), a template's after its expansion."""
    code = rule_asp(rule)
    if rule.type == "template":
        code = expand(code)[0]
    info = analyze(code)
    return info.heads, info.used


def issues(id: str, rules: list[Rule], spec, before: dict[str, str], library: set[str]) -> list[str]:
    """What is wrong in the block of requirement id, each said so that it can be fixed; [] when nothing is. spec: the
    plan; before: what the blocks before it define (name/arity -> requirement); library: the names of the templates
    (lowercase)."""
    if not rules:
        return ["the block has no rules"]
    found, heads, used = [], set(), set()
    declared = {p.name: p for p in spec.predicates}
    inputs = {f"{p.name}/{len(p.arguments)}" for p in spec.predicates if p.role == "input"}
    for n, rule in enumerate(rules, 1):
        where = f"rule {n} ({rule.type}, {rule_asp(rule)})"
        shape = shape_issues(rule, library)
        found += [f"{where}: {s}" for s in shape]
        if shape:
            continue
        code = rule_asp(rule)
        if rule.type == "template":
            code, error, _ = expand(code)
            error = error or clingo_error(code)
        else:
            error = clingo_error(code)
        if error:  # its predicates still count: what it defines is not read as missing
            found.append(f"{where}: clingo says: {error}" + (f"\n  {UNSAFE}" if "unsafe" in error else ""))
        made, read = predicates_of(rule)
        heads |= {s for s in made if not s.startswith("__")}
        used |= {s for s in read if not s.startswith("__")}
        for s in sorted(made | read):
            name, arity = s.rsplit("/", 1)
            if name in declared and len(declared[name].arguments) != int(arity):
                found.append(f"{where}: {name} has {len(declared[name].arguments)} arguments in the spec "
                             f"({', '.join(declared[name].arguments)}), here {arity}")
    found += [f"{s} is a name of the framework (__): give it a name of your own" for s in sorted(heads) if s.startswith("__")]
    for s in sorted(heads):
        name = s.rsplit("/", 1)[0]
        if s in inputs:
            found.append(f"it defines {s}, an input: the instances give it")
        elif s in before:
            found.append(f"it defines {s}, which {before[s]} already defines: a predicate is defined by one block only")
        elif name in declared and id not in declared[name].defined_by:
            by = ", ".join(declared[name].defined_by) or "no requirement"
            found.append(f"it defines {s}, which the spec says {by} defines: give a helper of this block a name of its own")
    for s in sorted(used - heads - inputs - set(before)):
        name = s.rsplit("/", 1)[0]
        if name in declared and declared[name].role != "input":
            found.append(f"it reads {s}, which no block before it defines (the spec says {', '.join(declared[name].defined_by) or 'nobody'} "
                         "defines it): a block reads only the inputs and what the blocks before it define")
        elif name not in declared:
            found.append(f"it reads {s}, which no block before it defines and the plan does not declare")
    must = [f"{p.name}/{len(p.arguments)}" for p in spec.predicates if id in p.defined_by]
    found += [f"the spec says it defines {s}: no rule of it does" for s in must if s not in heads]
    return found


# ---------------------------------------------------------------- the check on the instances


def check(code: str, instances: dict[str, str], expected: dict, outputs: set[str]) -> dict:
    """The blocks so far (code, with their marks) on the instances, smallest first, without the optimization: each
    must ground within EXAMPLE_GROUND seconds and solve within CHECK_SOLVE; an instance with an answer set (its
    expected output is atoms, or any answer set) must keep one, with the output it must give forced on the predicates
    of outputs (name/arity: those the blocks already define). {"ok", "instances", "evidence", "requirements"}: what
    went wrong, and the blocks of the constraints without which there is an answer set."""
    program, error, origins = expand(code)
    if error:
        return {"ok": False, "instances": {}, "evidence": [f"the blocks do not expand: {error}"], "requirements": []}
    rules, found, evidence, blamed = own_rules(code), {}, [], []
    for name, facts in sorted(instances.items(), key=lambda item: len(item[1])):
        wanted = expected.get(name)
        must = isinstance(wanted, str) and not is_unsat(wanted)
        forcing = forced(wanted, outputs) if must and wanted.strip() else ""
        result = run_limited(program + "\n" + forcing + "\n" + facts, models=1, timeout=CHECK_SOLVE, ground_limit=EXAMPLE_GROUND,
                             options=("--opt-mode=ignore",))
        times = result.get("times", {})
        entry = {"status": result["status"], "ground_s": times.get("ground"), "solve_s": times.get("solve"),
                 "rules": result.get("rules", 0), "forced": sorted(outputs) if forcing else []}
        problem, judged = "", True
        if result["error"]:
            problem = f"clingo error: {result['error']}"
        elif result["status"] == "UNKNOWN" and any("grounding over" in m for m in result["messages"]):
            problem = f"the grounding takes more than {EXAMPLE_GROUND} s: the blocks ground too many atoms"
        elif result["status"] == "UNKNOWN":  # it grounds in time: the search is hard, not the block wrong (2026-12-21, ball_sort:
            # the right goal constraint split twice, still over the time)
            problem, judged = f"the solving takes more than {CHECK_SOLVE} s: not judged here, the run of the whole encoding judges it", False
        elif must and result["status"] == "UNSAT":
            causes = [c for c in unsat_causes(program + "\n" + forcing, facts, origins, rules)["found"] if "__expected" not in c["rule"]]
            said = "there is no answer set" + (f" with the output the instance must give ({', '.join(sorted(outputs))})" if forcing else
                                                ", but the instance has one")
            if causes:
                for c in causes:
                    requirement = block_of(code, c.get("line"))
                    blamed += [requirement] if requirement else []
                said += "; without these constraints there is one: " + "; ".join(
                    f"{c['rule']} (line {c['line']}{', ' + block_of(code, c.get('line')) if block_of(code, c.get('line')) else ''})" for c in causes)
            elif forcing:
                said += ("; no constraint explains it: the rules that define the output derive atoms the instance must "
                         "not give, or miss some it must give")
            problem = said
        found[name] = entry | {"problem": problem, "judged": judged}
        if problem and judged:
            evidence.append(f"instance {name}: {problem}")
    return {"ok": not evidence, "instances": found, "evidence": evidence, "requirements": list(dict.fromkeys(blamed))}


def excused(checked: dict, before: dict) -> dict:
    """A check of the blocks up to a new one, judged only where the blocks before it pass (before: their check): where
    they already fail, the new block is not judged. Why: on 2026-12-21, on tile_them_all, one wrong block made every
    block after it fail, and right ones were split, show blocks too."""
    failing = {name for name, i in before.get("instances", {}).items() if i.get("problem") and i.get("judged", True)}
    found, evidence = {}, []
    for name, i in checked.get("instances", {}).items():
        if name in failing and i.get("problem") and i.get("judged", True):
            i = i | {"judged": False, "problem": f"{i['problem']} (the blocks before it already fail here: not judged)"}
        found[name] = i
        if i.get("problem") and i.get("judged", True):
            evidence.append(f"instance {name}: {i['problem']}")
    return checked | {"ok": not evidence, "instances": found, "evidence": evidence, "excused": sorted(n for n in failing if n in found)}


def check_text(checked: dict) -> str:
    """A check as the model reads it: per instance its outcome, seconds and ground rules, and what went wrong."""
    lines = []
    for name, i in checked.get("instances", {}).items():
        forced_on = f", output forced on {', '.join(i['forced'])}" if i.get("forced") else ""
        lines.append(f"- {name}: {i['status']}{forced_on}; grounding {i.get('ground_s')} s, solving {i.get('solve_s')} s, "
                     f"{i.get('rules', 0)} ground rules" + (f"\n  {i['problem']}" if i.get("problem") else ""))
    return "\n".join(lines or [f"- {e}" for e in checked.get("evidence", [])])
