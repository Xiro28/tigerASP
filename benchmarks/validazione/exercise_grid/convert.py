"""Exercise Grid (LPCP 2023, problem 1): the contest's input as facts, and an answer set as the contest's output."""

import re


def facts(text: str) -> str:
    """size(S) and given(I,J,V) for every cell already filled in (V is 0 or 1)."""
    numbers = iter(int(x) for x in text.split())
    size = next(numbers)
    lines = [f"size({size})."]
    for i in range(1, size + 1):
        row = [next(numbers) for _ in range(size)]
        lines.append(" ".join(f"given({i},{j},{v})." for j, v in enumerate(row, 1) if v != 2))
    return "\n".join(line for line in lines if line) + "\n"


def input_text(facts: str) -> str:
    """The contest's input of facts (as facts() writes them): the inverse of facts()."""
    size, = _one(facts, "size", 1)
    _within("the size", size, 2)
    if size % 2:
        raise ValueError(f"the size is {size}: it must be even")
    cells = _cells(_atoms(facts, "given", 3), "given", size, size)
    for v in cells.values():
        _within("a given value", v, 0, 1)
    rows = [" ".join(str(cells.get((i, j), 2)) for j in range(1, size + 1)) for i in range(1, size + 1)]
    return "\n".join([str(size), *rows]) + "\n"


def answer(atoms: list[str], given: str) -> str:
    """S lines of S integers from the assign(I,J,V) atoms, one for every cell."""
    size = int(given.split()[0])
    cells = {}
    for a in atoms:  # the statement: one atom per cell of the grid, V 0 or 1, nothing else
        if not (m := re.fullmatch(r"assign\((\d+),(\d+),(\d+)\)", a)):
            raise ValueError(f"not an assign(I,J,V) atom of numbers: {a}")
        i, j, v = map(int, m.groups())
        if not (1 <= i <= size and 1 <= j <= size) or v not in (0, 1):
            raise ValueError(f"{a}: the cell must be in the grid and V 0 or 1")
        if (i, j) in cells:
            raise ValueError(f"two values for cell ({i},{j})")
        cells[i, j] = v
    missing = [(i, j) for i in range(1, size + 1) for j in range(1, size + 1) if (i, j) not in cells]
    if missing:
        raise ValueError(f"no value for cell {missing[0]}")
    return "".join(" ".join(str(cells[i, j]) for j in range(1, size + 1)) + "\n" for i in range(1, size + 1))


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
