"""Leaper Tours on Toroidal Boards (LPCP 2025, problem 3): the contest's input as facts, and an answer set as the
contest's output."""

import re


def facts(text: str) -> str:
    """board(N,M) and leaper(P,Q)."""
    n, m, p, q = (int(x) for x in text.split())
    return f"board({n},{m}).\nleaper({p},{q}).\n"


def input_text(facts: str) -> str:
    """The contest's input of facts (as facts() writes them): the inverse of facts()."""
    (n, m), (p, q) = _one(facts, "board", 2), _one(facts, "leaper", 2)
    _within("the number of rows", n, 1)
    _within("the number of columns", m, 1)
    _within("P", p, 0, q)
    return f"{n} {m}\n{p} {q}\n"


def answer(atoms: list[str], given: str) -> str:
    """One line "A B C D" per move(A,B,C,D)."""
    lines = [" ".join(m.groups()) for a in atoms if (m := re.fullmatch(r"move\((\d+),(\d+),(\d+),(\d+)\)", a))]
    return "\n".join(sorted(lines)) + "\n"


def _atoms(facts: str, name: str, arity: int) -> list[tuple[int, ...]]:
    """The arguments, integers, of every name/arity atom of facts, in their order; ValueError for a repeated atom."""
    found = [tuple(a.strip() for a in f.split(",")) for f in re.findall(rf"(?<!\w){name}\(([^()]*)\)", facts)]
    if any(len(f) != arity or not all(re.fullmatch(r"-?\d+", a) for a in f) for f in found):
        raise ValueError(f"{name} takes {arity} integers")
    if len(set(found)) != len(found):
        raise ValueError(f"a {name}/{arity} fact is given twice")
    return [tuple(map(int, f)) for f in found]


def _one(facts: str, name: str, arity: int) -> tuple[int, ...]:
    found = _atoms(facts, name, arity)
    if len(found) != 1:
        raise ValueError(f"exactly one {name}/{arity} fact is needed, there are {len(found)}")
    return found[0]


def _within(what: str, value: int, low: int, high: int | None = None) -> None:
    if value < low or high is not None and value > high:
        raise ValueError(f"{what} is {value}: it must be {f'at least {low}' if high is None else f'from {low} to {high}'}")
