#!/usr/bin/env python3
"""Checker for Fence for Fans (simple version). Usage: check.py INSTANCE OUTPUT. INSTANCE is the instance's facts;
OUTPUT has one line "X1 Y1 X2 Y2" per fence atom. Prints OK when the fence is a valid cycle whose quality is the
optimal one (optimum.txt next to this file: the official optimal profits of the contest), else what is wrong."""
import hashlib
import re
import sys
from pathlib import Path

OPTIMUM = {}  # from optimum.txt: "<SHA-1 of the instance, stripped> <optimal quality> <instance>" per line
OWN = "% an input of the agent's own"  # convert.input_text's line: no optimum is known, a valid answer is accepted


def check(given: str, output: str) -> list[str]:
    width = int(re.search(r"^width\((\d+)\)\.", given, re.M).group(1))
    height = int(re.search(r"^height\((\d+)\)\.", given, re.M).group(1))
    length = int(re.search(r"^length\((\d+)\)\.", given, re.M).group(1))
    budget = int(re.search(r"^budget\((\d+)\)\.", given, re.M).group(1))
    cost = {(int(x), int(y)): int(c) for x, y, c in re.findall(r"^cost\((\d+),(\d+),(-?\d+)\)\.", given, re.M)}
    reward = {(int(x), int(y)): int(r) for x, y, r in re.findall(r"^reward\((\d+),(\d+),(-?\d+)\)\.", given, re.M)}
    optimum = OPTIMUM.get(hashlib.sha1(given.strip().encode()).hexdigest())
    if optimum is None and OWN not in given:
        return ["the optimum of this instance is not known (optimum.txt)"]
    edges = set()
    for line in output.split("\n"):
        if not line.strip():
            continue
        x1, y1, x2, y2 = map(int, line.split())
        edges.add(((x1, y1), (x2, y2)))
    if not edges:
        return ["the fence is empty"]
    errors = []
    for a, b in edges:
        if (b, a) not in edges:
            errors.append(f"fence{a + b} without its symmetric atom fence{b + a}")
        if abs(a[0] - b[0]) + abs(a[1] - b[1]) != 1:
            errors.append(f"fence{a + b} joins cells that are not horizontally or vertically adjacent")
        for c in (a, b):
            if not (1 <= c[0] <= width and 1 <= c[1] <= height):
                errors.append(f"cell {c} is outside the grid")
    if errors:
        return errors[:10]
    neighbors = {}
    for a, b in edges:
        neighbors.setdefault(a, set()).add(b)
    cells = set(neighbors)
    for c, n in neighbors.items():
        if len(n) != 2:
            errors.append(f"cell {c} has {len(n)} fence neighbors, not 2")
    if errors:
        return errors[:10]
    start = min(cells)
    seen, stack = {start}, [start]
    while stack:
        for n in neighbors[stack.pop()]:
            if n not in seen:
                seen.add(n)
                stack.append(n)
    if seen != cells:
        return ["the fence is not one single cycle"]
    if negative := [c for c in cells if reward[c] < 0]:
        return [f"cell {negative[0]} with a negative reward is on the cycle"]
    if len(cells) > length:
        return [f"the cycle has {len(cells)} cells, more than the length limit {length}"]
    spent = sum(cost[c] for c in cells)
    if spent > budget:
        return [f"the cycle costs {spent}, more than the budget {budget}"]
    profit = sum(reward[c] - cost[c] for c in cells)
    if optimum is not None and profit != optimum:
        return [f"the quality of the cycle is {profit}: it is not optimal"]
    return []


if __name__ == "__main__":
    for line in (Path(__file__).parent / "optimum.txt").read_text().splitlines():
        sha, best, _ = line.split()
        OPTIMUM[sha] = int(best)
    errors = check(open(sys.argv[1]).read(), open(sys.argv[2]).read())
    print("\n".join(errors) if errors else "OK")
