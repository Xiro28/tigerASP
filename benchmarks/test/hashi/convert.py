"""Hashi (LPCP 2022, problem 3): the contest's input as facts, and an answer set as the contest's output."""

import re


def facts(text: str) -> str:
    """grid_size(R,C) and one island(R,C,B) per island."""
    numbers = iter(text.split())
    rows, cols = int(next(numbers)), int(next(numbers))
    islands = [f"island({r},{c},{b})." for r in range(1, rows + 1) for c in range(1, cols + 1) if (b := int(next(numbers)))]
    return f"grid_size({rows},{cols}).\n" + " ".join(islands) + "\n"


def answer(atoms: list[str], given: str) -> str:
    """The number of bridges and one line per bridge from the bridge(R1,C1,R2,C2,N) atoms: N lines for the pair, with
    the 0-based coordinates of the contest's output; N below 1 is a mistake."""
    bridges = []
    for a in atoms:
        m = re.fullmatch(r"bridge\((\d+),(\d+),(\d+),(\d+),(-?\d+)\)", a)
        if not m:
            raise ValueError(f"not a bridge between two cells: {a}")
        r1, c1, r2, c2, n = map(int, m.groups())
        if n < 1:
            raise ValueError(f"{n} bridges in {a}")
        bridges += [f"{r1 - 1} {c1 - 1} {r2 - 1} {c2 - 1}"] * n
    return "\n".join([str(len(bridges))] + sorted(bridges)) + "\n"
