"""Fortress (LPCP 2022, problem 1): the contest's input as facts, and an answer set as the contest's output."""

import re


def facts(text: str) -> str:
    """grid_size(R,C) and one poi(R,C,D) per point-of-interest."""
    numbers = iter(text.split())
    rows, cols = int(next(numbers)), int(next(numbers))
    pois = [f"poi({r},{c},{d})." for r in range(1, rows + 1) for c in range(1, cols + 1) if (d := int(next(numbers)))]
    return f"grid_size({rows},{cols}).\n" + " ".join(pois) + "\n"


def answer(atoms: list[str], given: str) -> str:
    """The number of walls and their cells from the wall(R,C) atoms; an atom with other arguments is a mistake."""
    walls = []
    for a in atoms:
        m = re.fullmatch(r"wall\((\d+),(\d+)\)", a)
        if not m:
            raise ValueError(f"not a wall of a cell: {a}")
        walls.append(f"{m[1]} {m[2]}")
    return "\n".join([str(len(walls))] + sorted(walls)) + "\n"
