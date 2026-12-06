"""Buttons and Scissors (LPCP 2021, problem 2): the contest's input as facts, and an answer set as the contest's
output."""

import re


def facts(text: str) -> str:
    """size(S), colors(C) and one button(I,J,X) per cell."""
    numbers = iter(text.split())
    size, colors = int(next(numbers)), int(next(numbers))
    buttons = [f"button({r},{c},{next(numbers)})." for r in range(1, size + 1) for c in range(1, size + 1)]
    return f"size({size}).\ncolors({colors}).\n" + " ".join(buttons) + "\n"


def answer(atoms: list[str], given: str) -> str:
    """The number of cuts and their end cells from the cut(K,I1,J1,I2,J2) atoms; the cuts must be numbered 1..N,
    once each."""
    cuts = {}
    for a in atoms:
        if m := re.fullmatch(r"cut\((\d+),(\d+),(\d+),(\d+),(\d+)\)", a):
            k, *ends = m.groups()
            if int(k) in cuts:
                raise ValueError(f"two cuts numbered {k}")
            cuts[int(k)] = " ".join(ends)
    if sorted(cuts) != list(range(1, len(cuts) + 1)):
        raise ValueError(f"the cuts are not numbered 1..{len(cuts)}")
    return "\n".join([str(len(cuts))] + [cuts[k] for k in range(1, len(cuts) + 1)]) + "\n"
