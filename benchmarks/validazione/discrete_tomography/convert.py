"""Discrete Tomography (LPCP 2025, problem 1): the contest's input as facts, and an answer set as the contest's output."""

import re


def facts(text: str) -> str:
    """slice(R,C), row_sum(I,S) and col_sum(J,S)."""
    numbers = iter(int(x) for x in text.split())
    rows, cols = next(numbers), next(numbers)
    out = [f"slice({rows},{cols})."]
    out.append(" ".join(f"row_sum({i},{next(numbers)})." for i in range(1, rows + 1)))
    out.append(" ".join(f"col_sum({j},{next(numbers)})." for j in range(1, cols + 1)))
    return "\n".join(out) + "\n"


def input_text(facts: str) -> str:
    """The contest's input of facts (as facts() writes them): the inverse of facts()."""
    rows, cols = _one(facts, "slice", 2)
    _within("the number of rows", rows, 1)
    _within("the number of columns", cols, 1)
    sums = [[s for s, in _numbered(facts, name, 2, n)] for name, n in (("row_sum", rows), ("col_sum", cols))]
    for s in sums[0] + sums[1]:
        _within("a sum", s, 0)
    return "\n".join(" ".join(map(str, line)) for line in [(rows, cols), *sums]) + "\n"


def answer(atoms: list[str], given: str) -> str:
    """R lines of C integers: V for density(I,J,V), 0 for a cell without atom."""
    rows, cols = (int(x) for x in given.split()[:2])
    cells = {}
    for a in atoms:  # the statement: cells of the slice, V > 0 (a cell of density zero has no atom), nothing else
        if not (m := re.fullmatch(r"density\((\d+),(\d+),(-?\d+)\)", a)):
            raise ValueError(f"not a density(I,J,V) atom of numbers: {a}")
        i, j, v = map(int, m.groups())
        if not (1 <= i <= rows and 1 <= j <= cols) or v <= 0:
            raise ValueError(f"{a}: the cell must be in the slice and V > 0")
        if (i, j) in cells:
            raise ValueError(f"two densities for cell ({i},{j})")
        cells[i, j] = v
    return "".join(" ".join(str(cells.get((i, j), 0)) for j in range(1, cols + 1)) + "\n" for i in range(1, rows + 1))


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


def _numbered(facts: str, name: str, arity: int, count: int | None = None) -> list[tuple[int, ...]]:
    """The arguments after the first of the name/arity atoms, whose first argument numbers them 1..count, once each."""
    found = sorted(_atoms(facts, name, arity))
    if [f[0] for f in found] != list(range(1, (len(found) if count is None else count) + 1)):
        raise ValueError(f"the first arguments of {name}/{arity} must be 1..{count or 'N'}, once each")
    return [f[1:] for f in found]


def _within(what: str, value: int, low: int, high: int | None = None) -> None:
    if value < low or high is not None and value > high:
        raise ValueError(f"{what} is {value}: it must be {f'at least {low}' if high is None else f'from {low} to {high}'}")
