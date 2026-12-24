"""Where a grounding that was stopped comes from, without the LLM: from the predicate with most ground rules, back through
the largest predicate each rule joins, to the first one that is small or that the instance gives, with the atoms counted at
each step. The rule that grounds most is often not the one to change: it only reads a predicate that is already too large."""

import re
import subprocess
import sys
import threading
from collections import Counter
from math import prod

from clingo import ast

from core.causes import T, listed, reads, short
from core.heavy import body_of

STEPS = 5  # predicates of the chain
SMALL = 1000  # atoms: a predicate with fewer is not followed
ENOUGH = 100_000  # ground rules counted, at least: under it clingo was held inside one rule, and the counts say nothing
SHARE = 0.4  # of the ground rules, at least, that the first predicate makes
NAME = re.compile(r"-?_*[a-z][\w']*")
LOCAL = re.compile(r"(?<![\w'])_*[a-z][\w']*(?=\()")


def explosion(program: str, facts: str, seconds: float) -> list[dict]:
    """The chain of a program on an instance, the heaviest predicate first: {"what", "rules": its ground rules, "atoms", "rule", "joins":
    [(predicate/arity, atoms)]}. [] when too few ground rules were written to tell."""
    from core.asp import statements  # here: core.asp imports core.causes
    code = [s for s in statements(program)[0] if s.ast_type != T.Program]
    free = "\n".join(str(without_bounds(s) or s) for s in code)  # clingo writes a choice with bounds only when all the rest is ground
    rules, atoms = counted(free + "\n" + facts, seconds)
    total = sum(rules.values())
    if total < ENOUGH or rules.most_common(1)[0][1] < SHARE * total:
        return []
    by: dict[str, list] = {}
    for s in code:
        if s.ast_type == T.Rule:
            for name in heads(s) or [":-" + sig[0] for sig, _ in reads(s.body).atoms[:1]]:
                by.setdefault(name, []).append(s)
    given = {name for s in statements(facts)[0] if s.ast_type == T.Rule for name in heads(s)}
    chain, name = [], rules.most_common(1)[0][0]
    while name and name in by and name not in given and len(chain) < STEPS:
        def size(statement) -> int:
            return prod(max(1, atoms[n]) for n, _ in joined(statement))
        rule = max(by[name], key=size)
        joins = [(listed([sig]), atoms[sig[0]]) for sig in joined(rule)]
        chain.append({"what": name, "rules": rules[name], "atoms": atoms[name], "rule": short(rule), "joins": joins})
        seen = {step["what"] for step in chain}
        name = max((sig[0] for sig in joined(rule) if sig[0] not in seen and atoms[sig[0]] >= SMALL), key=lambda n: atoms[n], default="")
    return chain


def heads(statement) -> list[str]:
    """The predicates a rule defines."""
    head = statement.head
    nodes = [e.literal for e in head.elements] if head.ast_type in (T.Aggregate, T.Disjunction) else \
        [e.condition.literal for e in head.elements] if head.ast_type == T.HeadAggregate else [head]
    return list(dict.fromkeys(sig[0] for sig, _ in reads(nodes).atoms))


def joined(statement) -> list[tuple[str, int]]:
    """The positive atoms whose atoms a rule joins, as (name, arity), as many times as it has them."""
    literals = [lit for lit in body_of(statement) if lit.ast_type == T.Literal and lit.sign == ast.Sign.NoSign and lit.atom.ast_type == T.SymbolicAtom]
    return [sig for sig, _ in reads(literals).atoms]


def counted(code: str, seconds: float) -> tuple[Counter, Counter]:
    """The ground rules and the different atoms clingo writes in some seconds, by predicate; a constraint counts for the first
    predicate it reads."""
    process = subprocess.Popen([sys.executable, "-m", "clingo", "--text", "--warn=none", "-"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                               stderr=subprocess.DEVNULL, text=True)
    stop = threading.Timer(seconds, process.kill)
    stop.start()
    try:
        process.stdin.write(code)
        process.stdin.close()
    except BrokenPipeError:
        pass
    rules, atoms = Counter(), {}
    for line in process.stdout:
        if not line.endswith("\n"):  # cut where clingo was stopped
            break
        head, _, body = line.rstrip(".\n").partition(":-")
        found = [m.group() for text in head_atoms(head.strip()) if (m := NAME.match(text)) and (atoms.setdefault(m.group(), set()).add(hash(text)) or True)]
        if found:
            rules[found[0]] += 1
        elif first := LOCAL.search(body):
            rules[":-" + first.group()] += 1
    process.wait()
    stop.cancel()
    return rules, Counter({name: len(found) for name, found in atoms.items()})


def head_atoms(head: str) -> list[str]:
    """The atoms of a ground head as clingo writes it: a, or {a;b}, or a;b. A delayed aggregate has none."""
    return [] if head.startswith("#") else [part.split(":")[0] for part in head.strip("{}").split(";") if part]


def without_bounds(statement):
    """A choice rule without the numbers of atoms it has to take; None for a rule that has none."""
    if statement.ast_type != T.Rule or statement.head.ast_type != T.Aggregate or not (statement.head.left_guard or statement.head.right_guard):
        return None
    return statement.update(head=statement.head.update(left_guard=None, right_guard=None))


def explosion_text(chain: list[dict]) -> str:
    """The chain as GROUND reads it."""
    lines = []
    for n, s in enumerate(chain, 1):
        what = f"the constraints on {s['what'][2:]}" if s["what"].startswith(":-") else f"{s['what']}, {s['atoms']:,} atoms"
        lines.append(f"{n}. {what}, {s['rules']:,} ground rules. The rule that joins most: {s['rule']}\n   It joins "
                     + (" with ".join(f"{name} ({f'{k:,} atoms' if k else 'not reached yet'})" for name, k in s["joins"]) or "no atom: its variables are ranges"))
    return "\n".join(lines)


def explosion_line(chain: list[dict]) -> str:
    """The chain on one line, as the history keeps it."""
    last = max(chain[-1]["joins"], key=lambda j: j[1], default=None)
    return " <- ".join([f"{s['what']} ({s['rules']:,} ground rules)" for s in chain] + ([f"{last[0]} ({last[1]:,} atoms)"] if last and last[1] >= SMALL and last[0].split("/")[0] != chain[-1]["what"] else []))
