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
