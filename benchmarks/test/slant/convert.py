"""Slant (LPCP 2022, problem 5): the contest's input as facts, and an answer set as the contest's output."""

import re

SLASH = {"b": "\\", "f": "/"}


def facts(text: str) -> str:
    """size(S) and one island(R,C,B) per point that is an island (B >= 0; -1 is an empty point)."""
    numbers = iter(text.split())
    size = int(next(numbers))
    islands = [f"island({r},{c},{b})." for r in range(1, size + 2) for c in range(1, size + 2) if (b := int(next(numbers))) >= 0]
    return f"size({size}).\n" + " ".join(islands) + "\n"


def answer(atoms: list[str], given: str) -> str:
    """The S lines of \\ and / from the bridge(R,C,X) atoms, X b (\\) or f (/); a cell without an atom, with two, or
    with another X is a mistake."""
    size = int(given.split()[0])
    cells = {}
    for a in atoms:
        m = re.fullmatch(r"bridge\((\d+),(\d+),(\w+)\)", a)
        if not m:
            raise ValueError(f"not a bridge on a cell: {a}")
        r, c = int(m[1]), int(m[2])
        if (r, c) in cells:
            raise ValueError(f"two bridges on cell ({r},{c})")
        cells[(r, c)] = SLASH[m[3]]
    return "\n".join("".join(cells[(r, c)] for c in range(1, size + 1)) for r in range(1, size + 1)) + "\n"
