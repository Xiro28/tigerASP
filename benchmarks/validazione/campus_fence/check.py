#!/usr/bin/env python3
"""Checker for Professors vs. Students: the Campus Conundrum. Usage: check.py INSTANCE OUTPUT (the contest's formats).
Prints OK when the fence is one loop on the grid points that satisfies every rule; else what is wrong."""
import sys

DIRECTIONS = {"u": (-1, 0), "d": (1, 0), "l": (0, -1), "r": (0, 1)}


def check(given: str, output: str) -> list[str]:
    lines = [list(map(int, line.split())) for line in given.strip().splitlines()]
    rows, cols, *counts = lines[0]
    groups, k = {}, 1
    for name, n in zip(("professor", "student", "black", "white", "outpost", "admin"), counts):
        groups[name], k = lines[k:k + n], k + n
    out = [line.split() for line in output.strip("\n").split("\n")]
    if not out or len(out[0]) != 1 or not out[0][0].isdigit() or len(out) != int(out[0][0]) + 1:
        return ["the first line must be the number F of fence segments, followed by F lines"]
    segments = set()
    for line in out[1:]:
        if len(line) != 4 or not all(x.isdigit() for x in line):
            return [f"'{' '.join(line)}' is not four integers"]
        a, b, c, d = map(int, line)
        if abs(a - c) + abs(b - d) != 1 or not all(1 <= r <= rows + 1 for r in (a, c)) or not all(1 <= x <= cols + 1 for x in (b, d)):
            return [f"segment {a} {b} {c} {d} does not join two adjacent points of the campus"]
        segments.add(frozenset(((a, b), (c, d))))
    if not segments:
        return ["there is no fence"]
    links = {}
    for s in segments:
        p, q = tuple(s)
        links.setdefault(p, set()).add((q[0] - p[0], q[1] - p[1]))
        links.setdefault(q, set()).add((p[0] - q[0], p[1] - q[1]))
    if bad := [p for p, ds in links.items() if len(ds) != 2]:
        return [f"point {bad[0]} has {len(links[bad[0]])} fence segments: the fence touches or crosses itself, or is not closed"]
    start = min(links)
    seen, stack = {start}, [start]
    while stack:
        p = stack.pop()
        for dr, dc in links[p]:
            if (p[0] + dr, p[1] + dc) not in seen:
                seen.add((p[0] + dr, p[1] + dc))
                stack.append((p[0] + dr, p[1] + dc))
    if seen != set(links):
        return ["the fence is not one single loop"]

    def straight(p):
        """Whether the fence goes straight through point p (its two segments are opposite)."""
        return p in links and tuple(map(sum, zip(*links[p]))) == (0, 0)

    for r, c in groups["black"]:
        if (r, c) not in links or straight((r, c)):
            return [f"the fence does not turn on the black circle at {(r, c)}"]
        for dr, dc in links[r, c]:
            q = (r + dr, c + dc)
            if (dr, dc) not in links[q]:
                return [f"the fence is not straight after the black circle at {(r, c)}"]
    for r, c in groups["white"]:
        if not straight((r, c)):
            return [f"the fence does not go straight through the white circle at {(r, c)}"]
        if all(straight((r + dr, c + dc)) for dr, dc in links[r, c]):
            return [f"the fence does not turn before or after the white circle at {(r, c)}"]

    def side(r, c, s):
        """Whether side s (t, b, l, r) of cell (r, c) is a fence segment."""
        return frozenset({"t": ((r, c), (r, c + 1)), "b": ((r + 1, c), (r + 1, c + 1)), "l": ((r, c), (r + 1, c)),
                          "r": ((r, c + 1), (r + 1, c + 1))}[s]) in segments

    def inside(r, c):
        return sum(side(r, x, "l") for x in range(1, c + 1)) % 2 == 1

    for r, c in groups["professor"]:
        if not inside(r, c):
            return [f"the professor at {(r, c)} is outside the fence"]
    for r, c in groups["student"]:
        if inside(r, c):
            return [f"the student at {(r, c)} is inside the fence"]
    for r, c, v in groups["admin"]:
        if sum(side(r, c, s) for s in "tblr") != v:
            return [f"the administrator at {(r, c)} is not surrounded by {v} fence segments"]
    for r, c, v in groups["outpost"]:
        if not inside(r, c):
            return [f"the outpost at {(r, c)} is outside the fence"]
        visible = 1
        for s, (dr, dc) in (("t", (-1, 0)), ("b", (1, 0)), ("l", (0, -1)), ("r", (0, 1))):
            y, x = r, c
            while not side(y, x, s) and 1 <= y + dr <= rows and 1 <= x + dc <= cols:
                y, x = y + dr, x + dc
                visible += 1
        if visible != v:
            return [f"the outpost at {(r, c)} sees {visible} cells, not {v}"]
    return []


if __name__ == "__main__":
    errors = check(open(sys.argv[1]).read(), open(sys.argv[2]).read())
    print("\n".join(errors) if errors else "OK")
