#!/usr/bin/env python3
"""Checker for Leaper Tours on Toroidal Boards. Usage: check.py INSTANCE OUTPUT (the contest's formats). Prints OK
when the moves are leaper moves on the torus forming one closed tour through every field exactly once; else what is
wrong."""
import sys


def check(given: str, output: str) -> list[str]:
    n, m, p, q = (int(x) for x in given.split())
    steps = {(dr % n, dc % m) for a, b in ((p, q), (q, p)) for dr in (a, -a) for dc in (b, -b)}
    following = {}
    for k, line in enumerate((line for line in output.split("\n") if line.strip()), 1):
        numbers = line.split()
        if len(numbers) != 4 or not all(x.isdigit() for x in numbers):
            return [f"line {k} is not four integers"]
        a, b, c, d = map(int, numbers)
        if not (1 <= a <= n and 1 <= c <= n and 1 <= b <= m and 1 <= d <= m):
            return [f"line {k}: a field is outside the board"]
        if ((c - a) % n, (d - b) % m) not in steps:
            return [f"line {k}: ({a},{b}) to ({c},{d}) is not a ({p},{q})-leaper move on the toroidal board"]
        if (a, b) in following:
            return [f"two moves leave ({a},{b})"]
        following[a, b] = (c, d)
    if len(following) != n * m:
        return [f"the tour has {len(following)} moves, not {n * m}"]
    field, seen = (1, 1), set()
    while field not in seen:
        seen.add(field)
        field = following[field]
    if field != (1, 1) or len(seen) != n * m:
        return ["the moves are not one single closed tour through every field"]
    return []


if __name__ == "__main__":
    errors = check(open(sys.argv[1]).read(), open(sys.argv[2]).read())
    print("\n".join(errors) if errors else "OK")
