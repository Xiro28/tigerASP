"""Tapa (LPCP 2020, problem 3): the contest's input as facts, and an answer set as the contest's output."""

import re


def facts(text: str) -> str:
    """size(S) and clue(R,C,K,V): the K-th number of the clue cell (R,C) is V."""
    lines = [line.split() for line in text.strip().splitlines()]
    size = int(lines[0][0])
    out = [f"size({size})."]
    for line in lines[1:]:
        r, c, n, *values = map(int, line)
        assert len(values) == n
        out.append(" ".join(f"clue({r},{c},{k},{v})." for k, v in enumerate(values, 1)))
    return "\n".join(out) + "\n"


def answer(atoms: list[str], given: str) -> str:
    """S lines of S chars: '*' for a cell with black(R,C), '.' otherwise."""
    size = int(given.split()[0])
    black = {tuple(map(int, m.groups())) for a in atoms if (m := re.fullmatch(r"black\((\d+),(\d+)\)", a))}
    return "".join("".join("*" if (r, c) in black else "." for c in range(1, size + 1)) + "\n" for r in range(1, size + 1))
