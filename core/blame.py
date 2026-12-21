"""The requirement of the plan that a wrong encoding gets wrong. The encoding has one block for each requirement of the
spec (core/spec.py), opened by the line % R<n>. The evidence comes only from what the framework runs, never from
examples the model makes up:
    unsat     an instance must have an answer set and the encoding has none: the constraints without which it has one
              (support/runner.py, unsat_causes) are in the blocks to blame;
    expected  an instance whose output is known (atoms in its .expected file) and that the encoding gets wrong: with that
              output forced, the constraints without which it has an answer set;
    named     neither (a checker judges the answers, or the encoding also accepts the output it must give), and DEBUG
              wrote the encoding to fix a requirement it names: that requirement, still wrong;
    changed   none of these: the blocks the step that wrote the encoding changed, when it changed few of them.
A requirement suspected in two failed attempts in a row (the second after a fix in the shared history) is decomposed:
it is written again alone (DECOMPOSE), the rest of the encoding as it is."""

import re

from core.asp import analyze
from core.templater import expand
from support.runner import output_of, own_rules, unsat_causes

MARK = re.compile(r"^\s*%\s*(R\d+(?:\.\d+)*)(?![\w.])")  # the line that opens the block of a requirement
FEW = 0.5  # the blocks a step changed are evidence when they are at most this share of the blocks


def blocks(code: str) -> dict[str, tuple[int, int]]:
    """The blocks of an encoding: requirement -> (first line, last line), 1-based; the lines before the first mark are
    in no block."""
    lines, found, current = code.splitlines(), {}, None
    for n, line in enumerate(lines, 1):
        if m := MARK.match(line):
            if current:
                found[current] = (found[current][0], n - 1)
            current = m.group(1)
            found[current] = (n, len(lines))
    return found


def block_text(code: str, requirement: str) -> str:
    """The lines of a block ("" when the encoding has none for the requirement)."""
    span = blocks(code).get(requirement)
    return "\n".join(code.splitlines()[span[0] - 1:span[1]]).strip() if span else ""


def block_of(code: str, line: int | None) -> str | None:
    """The requirement whose block holds a line (None when none does)."""
    return next((r for r, (a, b) in blocks(code).items() if line and a <= line <= b), None)


def rules_of(text: str) -> str:
    """The rules of a block without its comments and spacing, to compare two versions."""
    return " ".join(line.split("%", 1)[0].strip() for line in text.splitlines() if line.split("%", 1)[0].strip())


def changed(old: str, new: str) -> list[str]:
    """The requirements whose block differs between two encodings, in the order of the new one."""
    ids = list(blocks(new)) + [r for r in blocks(old) if r not in blocks(new)]
    return [r for r in ids if rules_of(block_text(old, r)) != rules_of(block_text(new, r))]


def replaced(code: str, requirement: str, rules: str) -> str:
    """The encoding with the block of a requirement made of new rules (its mark line kept); added at the end when it
    has no block."""
    lines, span = code.splitlines(), blocks(code).get(requirement)
    new = [line for line in rules.strip().splitlines() if not MARK.match(line)]
    if not span:
        return "\n".join(lines + [f"% {requirement}"] + new) + "\n"
    return "\n".join(lines[:span[0]] + new + [""] + lines[span[1]:]).rstrip() + "\n"


def interface(code: str, requirement: str) -> tuple[list[str], list[str]]:
    """What a block reads (used and not defined in it) and what it defines (name/arity, helpers __ left out)."""
    info = analyze(block_text(code, requirement))
    heads = {s for s in info.heads if not s.startswith("__")}
    return sorted(info.used - info.heads), sorted(heads)


def forced(expected: str, only: set[str] | None = None) -> str:
    """Rules that force an output: every atom of it, and no other atom of its predicates (only those of only, name/arity,
    when given)."""
    atoms = re.findall(r"[a-z_][A-Za-z0-9_']*(?:\((?:[^()]|\([^()]*\))*\))?", expected)
    lines = [f"__expected({a})." for a in atoms if a != "UNSAT"]
    for signature in output_of(expected):
        if only is not None and signature not in only:
            continue
        name, arity = signature.rsplit("/", 1)
        args = ",".join(f"X{i}" for i in range(int(arity)))
        atom = f"{name}({args})" if int(arity) else name
        lines += [f":- {atom}, not __expected({atom}).", f":- __expected({atom}), not {atom}."]
    return "\n".join(lines)


def suspects(code: str, run: dict, before: str | None, instances: dict[str, str], expected: dict, named: str | None = None) -> dict:
    """The requirements a wrong run points to, how, and what says it: {"requirements", "how", "evidence"}; no
    requirements when nothing does. before: the encoding the step that wrote this one started from (None: a new one);
    named: the requirement DEBUG wrote it to fix."""
    found = run.get("unsat", {}).get("found", [])
    if found:
        return from_constraints(code, found, "unsat", run["unsat"]["instance"])
    wrong = [n for n, i in run.get("instances", {}).items() if i.get("errors") and isinstance(expected.get(n), str)
             and output_of(expected[n]) and not any("takes more than" in e for e in i["errors"])]
    if wrong:
        name = min(wrong, key=lambda n: len(instances[n]))
        program, error, origins = expand(code)
        if not error:
            causes = unsat_causes(program + "\n" + forced(expected[name]), instances[name], origins, own_rules(code))
            found = [c for c in causes["found"] if "__expected" not in c["rule"]]
            if found:
                return from_constraints(code, found, "expected", name)
    if named and named in blocks(code):
        return {"requirements": [named], "how": "named", "evidence": []}
    if before is not None:
        moved = changed(before, code)
        if moved and len(moved) <= max(1, FEW * len(blocks(code))):
            return {"requirements": moved, "how": "changed", "evidence": []}
    return {"requirements": [], "how": "", "evidence": []}


def from_constraints(code: str, found: list[dict], how: str, instance: str) -> dict:
    """The blocks of the constraints found, with what each one does on the instance."""
    requirements, evidence = [], []
    for c in found:
        requirement = block_of(code, c.get("line"))
        if requirement:
            requirements.append(requirement)
            evidence.append(f"{requirement}: its constraint {c['rule']} (line {c['line']}) " +
                            ("rejects every answer set" if how == "unsat" else "rejects the output the instance must give") +
                            f" on instance {instance}; without it there is one")
    return {"requirements": list(dict.fromkeys(requirements)), "how": how, "evidence": evidence}

