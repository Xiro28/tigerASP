"""RoBeep! (LPCP 2022, problem 4): the contest's input as facts, and an answer set as the contest's output."""

import re


def facts(text: str) -> str:
    """grid_size(R,C), one height(R,C,H) per cell that is not a hole, start(R,C,D), main_size(M), sub_size(S) and one
    bulb(R,C) per light bulb; the contest's 0-based coordinates become 1-based."""
    numbers = iter(text.split())
    rows, cols, r0, c0, d0, main, sub, bulbs = (int(next(numbers)) for _ in range(8))
    heights = [f"height({r},{c},{h})." for r in range(1, rows + 1) for c in range(1, cols + 1) if (h := int(next(numbers))) >= 0]
    targets = [f"bulb({int(next(numbers)) + 1},{int(next(numbers)) + 1})." for _ in range(bulbs)]
    return (f"grid_size({rows},{cols}).\n" + " ".join(heights) + f"\nstart({r0 + 1},{c0 + 1},{d0}).\n"
            f"main_size({main}).\nsub_size({sub}).\n" + " ".join(targets) + "\n")


def answer(atoms: list[str], given: str) -> str:
    """The main procedure and the subroutine, one line each ended by " .", from the main(I,X) and sub(I,X) atoms; each
    procedure must have exactly one action for each of its M (or S) instructions."""
    size = dict(zip(("main", "sub"), map(int, given.split()[5:7])))
    procedures = {"main": {}, "sub": {}}
    for a in atoms:
        m = re.fullmatch(r"(main|sub)\((\d+),(\w+)\)", a)
        if not m:
            raise ValueError(f"not an instruction of a procedure: {a}")
        if int(m[2]) in procedures[m[1]]:
            raise ValueError(f"two actions for instruction {m[2]} of {m[1]}")
        procedures[m[1]][int(m[2])] = m[3]
    lines = []
    for name, steps in procedures.items():
        if sorted(steps) != list(range(1, size[name] + 1)):
            raise ValueError(f"the instructions of {name} are not numbered 1..{size[name]}")
        lines.append(" ".join([steps[i] for i in range(1, size[name] + 1)] + ["."]))
    return "\n".join(lines) + "\n"
