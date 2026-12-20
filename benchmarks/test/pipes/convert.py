"""Pipes (LPCP 2021, problem 3): the contest's input as facts, and an answer set as the contest's output."""

import re


def facts(text: str) -> str:
    """size(S) and one pipe(I,J,P) per cell, P the two-digit code of the pipe (type and orientation)."""
    numbers = iter(text.split())
    size = int(next(numbers))
    pipes = [f"pipe({r},{c},{next(numbers)})." for r in range(1, size + 1) for c in range(1, size + 1)]
    return f"size({size}).\n" + " ".join(pipes) + "\n"


def answer(atoms: list[str], given: str) -> str:
    """The rotations from the rotate(I,J,K) atoms, one per cell: cell (I,J) is listed K times, row by row; a cell
    without an atom, or with two, is a mistake."""
    size = int(given.split()[0])
    turns = {}
    for a in atoms:
        if m := re.fullmatch(r"rotate\((\d+),(\d+),(\d+)\)", a):
            i, j, k = map(int, m.groups())
            if (i, j) in turns:
                raise ValueError(f"two rotations of the pipe in ({i},{j})")
            turns[(i, j)] = k
    rotations = [f"{i} {j}" for i in range(1, size + 1) for j in range(1, size + 1) for _ in range(turns[(i, j)])]
    return "\n".join([str(len(rotations))] + rotations) + "\n"
