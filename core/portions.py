"""The rules of an encoding that ground most, when its grounding takes too long on an instance: a portion, those rules
and the ones that read what they define, with its interface (the predicates it reads and those it defines for the rest:
read by the other rules, shown, or in the output an instance must give). GROUND is told it, to change those rules first;
the answer is the whole encoding. Nothing is decomposed: the encoding is always written and corrected whole.

    portions/P1.json    a portion: the encoding it comes from, the instances and the rules that chose it, its
                        lines, its code, what it reads and what it defines"""

import re
from collections import Counter
from dataclasses import asdict, dataclass, field

from clingo import ast

from core.asp import analyze, atoms_of, symbol_of
from support.runner import head_predicates, predicates

GROUNDING = "the grounding takes more than"  # the error of an instance whose grounding was stopped (support/runner.py)
COVER = 0.8  # the heaviest rules taken until they make this share of the ground rules counted
KEYS = 3  # at most this many of them (a predicate's rules, or the constraints on a predicate)
HEAVY = 100_000  # ground rules counted, at least, to take a portion: under it the count (stopped after GROUND_COUNT s)
# has not reached the rules that explode (a component still grounding prints nothing, choice rules are not counted),
# and the rules it names are not what grounds too much (in the runs up to 2026-12-21 such portions counted 3,000-31,000
# ground rules, the right ones 240,000 or more)
SHOW = re.compile(r"#show\s+(-?[a-z_][\w']*)\s*/\s*(\d+)\s*\.")


@dataclass
class Portion:
    """A portion of an encoding: what it is taken from, its lines (first, last) and code, and its interface."""
    id: str
    encoding: int
    instances: list[str]  # the instances whose grounding was stopped
    heaviest: list[dict] = field(default_factory=list)  # the keys chosen: {"key", "ground", "lines", "rules"}
    spans: list[tuple[int, int]] = field(default_factory=list)  # the lines of its statements in the encoding
    code: str = ""
    inputs: list[str] = field(default_factory=list)  # name/arity: what it reads and does not define
    outputs: list[str] = field(default_factory=list)  # name/arity: what it defines for the rest


def timed_out(run: dict | None) -> list[str]:
    """The instances of a run whose grounding was stopped."""
    return [n for n, i in ((run or {}).get("instances") or {}).items() if any(GROUNDING in e for e in i.get("errors", []))]


def portion_of(code: str, run: dict, expected: list[str], n: int) -> Portion | None:
    """Portion P<n> of an encoding whose grounding was stopped: the statements of the heaviest rules on those instances
    (KEYS at most, until they make COVER of the ground rules counted) and those that read what they define (a heavy
    predicate is then inside the portion, and can change: its interface is what the rest reads of it), with its
    interface. expected: the texts an instance must give (their predicates are output). None when the run says no rule
    of the encoding is heavy, or counts fewer than HEAVY ground rules (the rules that explode were not reached)."""
    instances = timed_out(run)
    ground, about = Counter(), {}
    for name in instances:
        for h in run["instances"][name].get("heaviest") or []:
            ground[h["key"]] += h["ground"]
            about[h["key"]] = h
    total, chosen = sum(ground.values()), []
    if total < HEAVY:
        return None
    for key, count in ground.most_common(KEYS):
        if chosen and sum(ground[k] for k in chosen) >= COVER * total:
            break
        chosen.append(key)
    heavy = {k for k in chosen if not k.startswith(":-")}
    spans = [(begin, end) for begin, end, keys, used in statement_spans(code) if keys & set(chosen) or used & heavy]
    if not spans:
        return None
    lines = code.splitlines()
    taken = "\n".join(line for begin, end in spans for line in lines[begin - 1:end])
    portion = Portion(f"P{n}", run["encoding"], instances, [about[k] | {"ground": ground[k]} for k in chosen], spans, taken)
    return interfaced(portion, rest_of(code, spans), expected)


def interfaced(portion: Portion, rest: str, expected: list[str]) -> Portion:
    """The portion with what it reads (used, not defined by it) and what it defines for the rest: read by the other
    rules, shown, or in the output an instance must give."""
    mine, others = analyze(portion.code), analyze(rest)
    wanted = others.used | shown(rest) | {signature_of(a) for text in expected for a in atoms(text)}
    portion.inputs = sorted(mine.used - mine.heads)
    portion.outputs = sorted(mine.heads & wanted)
    return portion


def atoms(text: str) -> list[str]:
    """The atoms of an expected output ([] for one that is not atoms: UNSAT, a checker)."""
    try:
        return atoms_of(text) if isinstance(text, str) else []
    except ValueError:
        return []


def signature_of(atom: str) -> str:
    """name/arity of an atom."""
    symbol = symbol_of(atom)
    return f"{symbol.name}/{len(symbol.arguments)}"


def shown(code: str) -> set[str]:
    """The predicates a code shows with #show name/arity."""
    return {f"{name}/{arity}" for name, arity in SHOW.findall(code)}


def statement_spans(code: str) -> list[tuple[int, int, set[str], set[str]]]:
    """Each rule of the code: its first and last line, the keys of its ground rules (core/asp.py ground_counts: the
    predicates of its head; a constraint ":-" and each predicate of its body) and the predicates of its body."""
    found = []

    def add(statement) -> None:
        if statement.ast_type != ast.ASTType.Rule:
            return
        heads = head_predicates(statement.head)
        if "__apply_template__" in heads:
            return
        keys = heads or {":-" + p for p in predicates(statement.body)}
        found.append((statement.location.begin.line, statement.location.end.line, keys, predicates(statement.body)))
    try:
        ast.parse_string(code, add)
    except RuntimeError:
        return []
    return found


def rest_of(code: str, spans: list[tuple[int, int]]) -> str:
    """The code without the lines of the spans."""
    out = {line for begin, end in spans for line in range(begin, end + 1)}
    return "\n".join(line for i, line in enumerate(code.splitlines(), 1) if i not in out)


def saved(portion: Portion) -> dict:
    """The portion as portions/P<n>.json holds it."""
    return asdict(portion)
