"""Professors vs. Students: the Campus Conundrum (LPCP 2025, problem 2): the contest's input as facts, and an answer
set as the contest's output."""

import re


def facts(text: str) -> str:
    """campus(Nr,Nc), professor(R,C), student(R,C), black(R,C), white(R,C), outpost(R,C,V) and admin(R,C,V)."""
    lines = [list(map(int, line.split())) for line in text.strip().splitlines()]
    rows, cols, *counts = lines[0]
    out, k = [f"campus({rows},{cols})."], 1
    for name, n in zip(("professor", "student", "black", "white", "outpost", "admin"), counts):
        out.append(" ".join(f"{name}({','.join(map(str, line))})." for line in lines[k:k + n]))
        k += n
    return "\n".join(line for line in out if line) + "\n"


def input_text(facts: str) -> str:
    """The contest's input of facts (as facts() writes them): the inverse of facts()."""
    rows, cols = _one(facts, "campus", 2)
    _within("the number of rows", rows, 1)
    _within("the number of columns", cols, 1)
    kinds = (("professor", 2), ("student", 2), ("black", 2), ("white", 2), ("outpost", 3), ("admin", 3))
    groups = [_atoms(facts, name, n) for name, n in kinds]
    for (name, _), group in zip(kinds, groups):
        more = name in ("black", "white")  # on the points, one more than the cells each way
        _cells(group, name, rows + more, cols + more)
    lines = [(rows, cols, *map(len, groups))] + [line for group in groups for line in group]
    return "\n".join(" ".join(map(str, line)) for line in lines) + "\n"


def answer(atoms: list[str], given: str) -> str:
    """The number of fence segments, then one line "R C R' C'" per fence(R,C,R',C') atom."""
    segments = []
    for a in atoms:  # the statement: R2 = R and C2 = C+1, or R2 = R+1 and C2 = C; nothing else
        if not (m := re.fullmatch(r"fence\((\d+),(\d+),(\d+),(\d+)\)", a)):
            raise ValueError(f"not a fence(R,C,R2,C2) atom of numbers: {a}")
        r, c, r2, c2 = map(int, m.groups())
        if (r2, c2) not in ((r, c + 1), (r + 1, c)):
            raise ValueError(f"{a}: a segment goes from (R,C) to (R,C+1) or to (R+1,C)")
        segments.append((r, c, r2, c2))
    segments.sort()
    return "\n".join([str(len(segments))] + [" ".join(map(str, s)) for s in segments]) + "\n"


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


def _cells(found: list[tuple[int, ...]], name: str, rows: int, cols: int) -> dict[tuple[int, int], int]:
    """The value of each cell (its first two arguments) of the atoms found: in the grid, one value each."""
    cells = {}
    for r, c, *v in found:
        if not (1 <= r <= rows and 1 <= c <= cols):
            raise ValueError(f"{name}: the cell ({r},{c}) is outside the grid")
        if (r, c) in cells:
            raise ValueError(f"{name}: two values for the cell ({r},{c})")
        cells[r, c] = v[0] if v else 1
    return cells
