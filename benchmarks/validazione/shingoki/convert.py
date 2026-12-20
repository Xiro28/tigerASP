"""Shingoki (LPCP 2020, problem 5): the contest's input as facts, and an answer set as the contest's output. The contest's
coordinates start from 0, the facts' from 1."""

import re


def facts(text: str) -> str:
    """size(N) (N = S+1 rows and columns), white(R,C,V) and black(R,C,V)."""
    lines = [list(map(int, line.split())) for line in text.strip().splitlines()]
    largest, w, b = lines[0]
    out = [f"size({largest + 1})."]
    out.append(" ".join(f"white({r + 1},{c + 1},{v})." for r, c, v in lines[1:1 + w]))
    out.append(" ".join(f"black({r + 1},{c + 1},{v})." for r, c, v in lines[1 + w:1 + w + b]))
    return "\n".join(out) + "\n"


def answer(atoms: list[str], given: str) -> str:
    """The horizontal connections (left cell), then the vertical ones (top cell), 0-based, in lexicographical order."""
    found = [(m.group(3), int(m.group(1)) - 1, int(m.group(2)) - 1) for a in atoms if (m := re.fullmatch(r"link\((\d+),(\d+),([hv])\)", a))]
    out = []
    for kind in "hv":
        cells = sorted((r, c) for k, r, c in found if k == kind)
        out += [str(len(cells))] + [f"{r} {c}" for r, c in cells]
    return "\n".join(out) + "\n"
