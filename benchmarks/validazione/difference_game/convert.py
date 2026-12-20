"""Difference Game (LPCP 2023, problem 4): the contest's input as facts, and an answer set as the contest's output."""

import re


def facts(text: str) -> str:
    """number(I,V): the I-th initial integer is V."""
    return " ".join(f"number({i},{v})." for i, v in enumerate(text.split(), 1)) + "\n"


def answer(atoms: list[str], given: str) -> str:
    """One line per step(K,A,B), in the order of K: the integers left after replacing A and B with |A-B|."""
    steps = {}
    for a in atoms:
        if m := re.fullmatch(r"step\((\d+),(\d+),(\d+)\)", a):
            k, x, y = map(int, m.groups())
            if k in steps:
                raise ValueError(f"two steps numbered {k}")
            steps[k] = (x, y)
    if sorted(steps) != list(range(1, len(steps) + 1)):
        raise ValueError(f"the steps are not numbered 1..{len(steps)}")
    numbers, lines = [int(x) for x in given.split()], []
    for k in range(1, len(steps) + 1):
        x, y = steps[k]
        for v in (x, y):
            if v not in numbers:
                raise ValueError(f"step {k} uses {v}, which is not among the integers left")
            numbers.remove(v)
        numbers.append(abs(x - y))
        lines.append(" ".join(map(str, numbers)))
    return "\n".join(lines) + "\n"
