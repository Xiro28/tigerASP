"""Strawberry vs Vanilla (LPCP 2026, problem 2): the contest's input as facts, and an answer set as the contest's output."""

import re


def facts(text: str) -> str:
    """grid_size(R,C) and one clue(R,C,V) per cell with a clue."""
    numbers = iter(text.split())
    rows, cols = int(next(numbers)), int(next(numbers))
    clues = [f"clue({r},{c},{v})." for r in range(1, rows + 1) for c in range(1, cols + 1) if (v := int(next(numbers)))]
    return f"grid_size({rows},{cols}).\n" + " ".join(clues) + "\n"


def answer(atoms: list[str], given: str) -> str:
    """The grid of flavors (1 strawberry, 0 vanilla) from the flavor(R,C,F) atoms; a cell without one is a mistake."""
    rows, cols = map(int, given.split()[:2])
    flavor = {(int(r), int(c)): f for a in atoms if (m := re.fullmatch(r"flavor\((\d+),(\d+),(\w+)\)", a)) for r, c, f in [m.groups()]}
    return "\n".join(" ".join(flavor[(r, c)] for c in range(1, cols + 1)) for r in range(1, rows + 1)) + "\n"
