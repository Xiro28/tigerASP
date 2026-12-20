"""Leaper Tours on Toroidal Boards (LPCP 2025, problem 3): the contest's input as facts, and an answer set as the
contest's output."""

import re


def facts(text: str) -> str:
    """board(N,M) and leaper(P,Q)."""
    n, m, p, q = (int(x) for x in text.split())
    return f"board({n},{m}).\nleaper({p},{q}).\n"


def answer(atoms: list[str], given: str) -> str:
    """One line "A B C D" per move(A,B,C,D)."""
    lines = [" ".join(m.groups()) for a in atoms if (m := re.fullmatch(r"move\((\d+),(\d+),(\d+),(\d+)\)", a))]
    return "\n".join(sorted(lines)) + "\n"
