"""Professors vs. Students: the Campus Conundrum (LPCP 2025, problem 2): the contest's input as facts, and an answer
set as the contest's output."""

import re


def facts(text: str) -> str:
    """campus(Nr,Nc), professor(R,C), student(R,C), black(R,C), white(R,C), outpost(R,C,V) and admin(R,C,V)."""
    lines = [list(map(int, line.split())) for line in text.strip().splitlines()]
    rows, cols, *counts = lines[0]
    out, k = [f"campus({rows},{cols})."], 1
    for name, n in zip(("professor", "student", "black", "white", "outpost", "admin"), counts):
        out.append(" ".join(f"{name}({','.join(map(str, line))})." for line in lines[k:k + n]))
        k += n
    return "\n".join(line for line in out if line) + "\n"


def answer(atoms: list[str], given: str) -> str:
    """The number of fence segments, then one line "R C R' C'" per fence(R,C,R',C') atom."""
    segments = []
    for a in atoms:  # the statement: R2 = R and C2 = C+1, or R2 = R+1 and C2 = C; nothing else
        if not (m := re.fullmatch(r"fence\((\d+),(\d+),(\d+),(\d+)\)", a)):
            raise ValueError(f"not a fence(R,C,R2,C2) atom of numbers: {a}")
        r, c, r2, c2 = map(int, m.groups())
        if (r2, c2) not in ((r, c + 1), (r + 1, c)):
            raise ValueError(f"{a}: a segment goes from (R,C) to (R,C+1) or to (R+1,C)")
        segments.append((r, c, r2, c2))
    segments.sort()
    return "\n".join([str(len(segments))] + [" ".join(map(str, s)) for s in segments]) + "\n"
