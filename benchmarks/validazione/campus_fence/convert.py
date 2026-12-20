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
    segments = sorted(tuple(map(int, m.groups())) for a in atoms if (m := re.fullmatch(r"fence\((\d+),(\d+),(\d+),(\d+)\)", a)))
    return "\n".join([str(len(segments))] + [" ".join(map(str, s)) for s in segments]) + "\n"
