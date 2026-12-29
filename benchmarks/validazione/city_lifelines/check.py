#!/usr/bin/env python3
"""Checker for City Lifelines. Usage: check.py INSTANCE OUTPUT (the contest's formats). Prints OK when every route is a
simple path of streets from the depot to the hospital of a different request, no street is in two routes, and the
number of served requests is the maximum one; else what is wrong."""
import hashlib
import sys
from pathlib import Path

OPTIMUM = {}  # from optimum.txt next to this file: "<SHA-1 of the instance, stripped> <maximum> <instance>" per line
OWN = "% an input of the agent's own"  # convert.input_text's line: no optimum is known, a valid answer is accepted


def check(given: str, output: str) -> list[str]:
    lines = [line.split() for line in given.strip().splitlines()]
    n, m, k = map(int, lines[0])
    streets = {frozenset(map(int, s)) for s in lines[1:1 + m]}
    requests = [tuple(map(int, r)) for r in lines[1 + m:1 + m + k]]
    out = [line.split() for line in output.strip("\n").split("\n")]
    if not out or len(out[0]) != 1 or not out[0][0].isdigit() or len(out) != int(out[0][0]) + 1:
        return ["the first line must be the number P of routes, followed by P lines"]
    used_streets, used_requests = set(), set()
    for number, route in enumerate(out[1:], 1):
        path = [int(x) for x in route]
        if len(path) < 2 or len(set(path)) != len(path):
            return [f"route {number} is not a simple path"]
        pair = next((i for i, (a, b) in enumerate(requests) if (a, b) == (path[0], path[-1]) and i not in used_requests), None)
        if pair is None:
            return [f"route {number} does not join the depot and the hospital of a request not served yet"]
        used_requests.add(pair)
        for u, v in zip(path, path[1:]):
            street = frozenset((u, v))
            if street not in streets:
                return [f"route {number}: there is no street between {u} and {v}"]
            if street in used_streets:
                return [f"route {number}: the street between {u} and {v} is used by another route"]
            used_streets.add(street)
    best = OPTIMUM.get(hashlib.sha1(given.strip().encode()).hexdigest())
    if best is None and OWN in given:
        return []
    if best is None:
        return ["the maximum of this instance is not known (optimum.txt)"]
    if len(used_requests) != best:
        return [f"{len(used_requests)} requests are served: it is not the maximum"]
    return []


if __name__ == "__main__":
    for line in (Path(__file__).parent / "optimum.txt").read_text().splitlines():
        sha, best, _ = line.split()
        OPTIMUM[sha] = int(best)
    errors = check(open(sys.argv[1]).read(), open(sys.argv[2]).read())
    print("\n".join(errors) if errors else "OK")
