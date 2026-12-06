"""Crazy Frog (LPCP 2021, problem 1): the contest's input as facts, and an answer set as the contest's output."""

import re


def facts(text: str) -> str:
    """size(S), start(I,J) and one obstacle(I,J) per cell with an obstacle."""
    numbers = iter(text.split())
    size, i, j = int(next(numbers)), int(next(numbers)), int(next(numbers))
    obstacles = [f"obstacle({r},{c})." for r in range(1, size + 1) for c in range(1, size + 1) if int(next(numbers))]
    return f"size({size}).\nstart({i},{j}).\n" + " ".join(obstacles) + "\n"


def answer(atoms: list[str], given: str) -> str:
    """The number of jumps and their landing cells from the jump(K,I,J) atoms; the jumps must be numbered 1..N, once
    each."""
    jumps = {}
    for a in atoms:
        if m := re.fullmatch(r"jump\((\d+),(\d+),(\d+)\)", a):
            k, i, j = m.groups()
            if int(k) in jumps:
                raise ValueError(f"two jumps numbered {k}")
            jumps[int(k)] = f"{i} {j}"
    if sorted(jumps) != list(range(1, len(jumps) + 1)):
        raise ValueError(f"the jumps are not numbered 1..{len(jumps)}")
    return "\n".join([str(len(jumps))] + [jumps[k] for k in range(1, len(jumps) + 1)]) + "\n"
