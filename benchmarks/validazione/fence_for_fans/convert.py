"""Fence for Fans (LPCP 2024, problem 4, simple version): the contest's instances are already facts; their comments
(the official optimal solutions and profits) are dropped. An answer set becomes one line "X1 Y1 X2 Y2" per fence atom."""

import re


def facts(text: str) -> str:
    """The instance without its comment lines."""
    return "\n".join(line for line in text.splitlines() if line.strip() and not line.startswith("%")) + "\n"


def answer(atoms: list[str], given: str) -> str:
    """One line per fence(X1,Y1,X2,Y2) atom."""
    lines = [" ".join(m.groups()) for a in atoms if (m := re.fullmatch(r"fence\((-?\d+),(-?\d+),(-?\d+),(-?\d+)\)", a))]
    return "\n".join(sorted(lines)) + "\n"
