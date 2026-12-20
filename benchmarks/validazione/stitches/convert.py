"""Stitches (LPCP 2020, problem 2): the contest's input as facts, and an answer set as the contest's output."""

import re


def facts(text: str) -> str:
    """size(S), stitches(N), col_count(C,H), row_count(R,H) and block(R,C,B)."""
    numbers = iter(int(x) for x in text.split())
    size, n = next(numbers), next(numbers)
    cols = [next(numbers) for _ in range(size)]
    rows = [next(numbers) for _ in range(size)]
    lines = [f"size({size}).", f"stitches({n})."]
    lines.append(" ".join(f"col_count({c},{h})." for c, h in enumerate(cols, 1)))
    lines.append(" ".join(f"row_count({r},{h})." for r, h in enumerate(rows, 1)))
    for r in range(1, size + 1):
        lines.append(" ".join(f"block({r},{c},{next(numbers)})." for c in range(1, size + 1)))
    return "\n".join(lines) + "\n"


def answer(atoms: list[str], given: str) -> str:
    """The horizontal stitches (left cell), then the vertical ones (top cell), each in lexicographical order."""
    found = [(m.group(3), int(m.group(1)), int(m.group(2))) for a in atoms if (m := re.fullmatch(r"stitch\((\d+),(\d+),([hv])\)", a))]
    out = []
    for kind in "hv":
        cells = sorted((r, c) for k, r, c in found if k == kind)
        out += [str(len(cells))] + [f"{r} {c}" for r, c in cells]
    return "\n".join(out) + "\n"
