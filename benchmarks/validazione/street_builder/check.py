#!/usr/bin/env python3
"""Checker for Street Builder. Usage: check.py INSTANCE OUTPUT (the contest's formats). Prints OK or what is wrong."""
import sys

SIDES = {1: "ld", 2: "ud", 3: "lu", 4: "ur", 5: "rd", 6: "lr"}  # the sides each type of road part joins
STEP = {"u": (-1, 0, "d"), "d": (1, 0, "u"), "l": (0, -1, "r"), "r": (0, 1, "l")}


def check(given: str, output: str) -> list[str]:
    numbers = list(map(int, given.split()))
    size, a, b = numbers[:3]
    cols, rows = numbers[3:3 + size], numbers[3 + size:3 + 2 * size]
    fixed = numbers[3 + 2 * size:]
    values = output.split()
    if len(values) != size * size or any(v not in "0123456" or len(v) != 1 for v in values):
        return [f"the output must be {size} lines of {size} integers between 0 and 6"]
    grid = {(r, c): int(values[(r - 1) * size + c - 1]) for r in range(1, size + 1) for c in range(1, size + 1)}
    errors = [f"cell ({r},{c}) must keep the existing part {fixed[(r - 1) * size + c - 1]}" for (r, c) in grid
              if fixed[(r - 1) * size + c - 1] and grid[r, c] != fixed[(r - 1) * size + c - 1]]
    for r in range(1, size + 1):
        if sum(1 for c in range(1, size + 1) if grid[r, c]) != rows[r - 1]:
            errors.append(f"row {r} does not have {rows[r - 1]} road parts")
    for c in range(1, size + 1):
        if sum(1 for r in range(1, size + 1) if grid[r, c]) != cols[c - 1]:
            errors.append(f"column {c} does not have {cols[c - 1]} road parts")
    if errors:
        return errors[:10]
    if "l" not in SIDES.get(grid[a, 1], ""):
        return [f"the street does not start from point A, on the left of cell ({a},1)"]
    (r, c), came, visited = (a, 1), "l", set()
    while True:
        visited.add((r, c))
        out = SIDES[grid[r, c]].replace(came, "", 1)
        if (r, c) == (size, b) and out == "d":
            break
        dr, dc, back = STEP[out]
        r, c, came = r + dr, c + dc, back
        if (r, c) not in grid or not grid[r, c] or came not in SIDES[grid[r, c]]:
            return [f"the street leaves the grid or breaks after cell ({r - dr},{c - dc})"]
        if (r, c) in visited:
            return [f"the street passes twice through cell ({r},{c})"]
    if unused := [cell for cell, t in grid.items() if t and cell not in visited]:
        return [f"the road part in cell {unused[0]} is not on the street from A to B"]
    return []


if __name__ == "__main__":
    errors = check(open(sys.argv[1]).read(), open(sys.argv[2]).read())
    print("\n".join(errors) if errors else "OK")
