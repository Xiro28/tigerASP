"""Remote Lights (LPCP 2023, problem 5): the contest's input as facts, and an answer set as the contest's output."""

import re


def facts(text: str) -> str:
    """room(R,C) for the rooms of the level, lit(R,C) for those initially turned on, remote(R,C) for those with a remote
    controller."""
    values = [int(x) for x in text.split()]
    out = []
    for k, v in enumerate(values):
        r, c = divmod(k, 5)
        if v:
            out.append(f"room({r + 1},{c + 1}).")
        if v in (1, 3):
            out.append(f"lit({r + 1},{c + 1}).")
        if v in (3, 4):
            out.append(f"remote({r + 1},{c + 1}).")
    return " ".join(out) + "\n"


def answer(atoms: list[str], given: str) -> str:
    """One line "R C R' C'" per move(K,R,C,R',C'), in the order of K."""
    moves = {}
    for a in atoms:
        if m := re.fullmatch(r"move\((\d+),(\d+),(\d+),(\d+),(\d+)\)", a):
            k, *cells = map(int, m.groups())
            if k in moves:
                raise ValueError(f"two moves numbered {k}")
            moves[k] = cells
    if sorted(moves) != list(range(1, len(moves) + 1)):
        raise ValueError(f"the moves are not numbered 1..{len(moves)}")
    return "".join(" ".join(map(str, moves[k])) + "\n" for k in range(1, len(moves) + 1))
