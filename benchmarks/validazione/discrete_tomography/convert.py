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
