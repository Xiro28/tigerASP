"""Street Builder (LPCP 2023, problem 3): the contest's input as facts, and an answer set as the contest's output."""

import re


def facts(text: str) -> str:
    """size(S), entry_row(A), exit_col(B), col_count(C,N), row_count(R,N) and given(R,C,T) for every existing part."""
    numbers = iter(int(x) for x in text.split())
    size, a, b = next(numbers), next(numbers), next(numbers)
    cols = [next(numbers) for _ in range(size)]
    rows = [next(numbers) for _ in range(size)]
    lines = [f"size({size}). entry_row({a}). exit_col({b})."]
    lines.append(" ".join(f"col_count({c},{n})." for c, n in enumerate(cols, 1)))
    lines.append(" ".join(f"row_count({r},{n})." for r, n in enumerate(rows, 1)))
    for r in range(1, size + 1):
        row = [next(numbers) for _ in range(size)]
        lines.append(" ".join(f"given({r},{c},{t})." for c, t in enumerate(row, 1) if t))
    return "\n".join(line for line in lines if line) + "\n"


def input_text(facts: str) -> str:
    """The contest's input of facts (as facts() writes them): the inverse of facts()."""
    (size,), (a,), (b,) = (_one(facts, name, 1) for name in ("size", "entry_row", "exit_col"))
    _within("the size", size, 1)
    _within("the entry row", a, 1, size)
    _within("the exit column", b, 1, size)
    counts = [[n for n, in _numbered(facts, name, 2, size)] for name in ("col_count", "row_count")]
    for n in counts[0] + counts[1]:
        _within("a count", n, 0, size)
    cells = _cells(_atoms(facts, "given", 3), "given", size, size)
    for t in cells.values():
        _within("a type", t, 1, 6)
    grid = [[cells.get((r, c), 0) for c in range(1, size + 1)] for r in range(1, size + 1)]
    return "\n".join(" ".join(map(str, line)) for line in [(size, a, b), *counts, *grid]) + "\n"


def answer(atoms: list[str], given: str) -> str:
    """S lines of S integers: the type T of road(R,C,T), 0 for a cell without road."""
    size = int(given.split()[0])
    cells = {}
    for a in atoms:  # the statement: cells of the grid, types 1..6, nothing else
        if not (m := re.fullmatch(r"road\((\d+),(\d+),(\d+)\)", a)):
            raise ValueError(f"not a road(R,C,T) atom of numbers: {a}")
        r, c, t = map(int, m.groups())
        if not (1 <= r <= size and 1 <= c <= size) or not 1 <= t <= 6:
            raise ValueError(f"{a}: the cell must be in the grid and T in 1..6")
        if (r, c) in cells:
            raise ValueError(f"two road parts in cell ({r},{c})")
        cells[r, c] = t
    return "".join(" ".join(str(cells.get((r, c), 0)) for c in range(1, size + 1)) + "\n" for r in range(1, size + 1))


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
