"""Aquarium (LPCP 2020, problem 1): the contest's input as facts, and an answer set as the contest's output."""

import re


def facts(text: str) -> str:
    """size(S), col_count(C,N), row_count(R,N) and block(R,C,B)."""
    numbers = iter(int(x) for x in text.split())
    size = next(numbers)
    cols = [next(numbers) for _ in range(size)]
    rows = [next(numbers) for _ in range(size)]
    lines = [f"size({size})."]
    lines.append(" ".join(f"col_count({c},{n})." for c, n in enumerate(cols, 1)))
    lines.append(" ".join(f"row_count({r},{n})." for r, n in enumerate(rows, 1)))
    for r in range(1, size + 1):
        lines.append(" ".join(f"block({r},{c},{next(numbers)})." for c in range(1, size + 1)))
    return "\n".join(lines) + "\n"


def answer(atoms: list[str], given: str) -> str:
    """S lines of S chars: '*' for a cell with water(R,C), '.' otherwise."""
    size = int(given.split()[0])
    water = {tuple(map(int, m.groups())) for a in atoms if (m := re.fullmatch(r"water\((\d+),(\d+)\)", a))}
    return "".join("".join("*" if (r, c) in water else "." for c in range(1, size + 1)) + "\n" for r in range(1, size + 1))
