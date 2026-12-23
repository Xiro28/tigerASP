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
