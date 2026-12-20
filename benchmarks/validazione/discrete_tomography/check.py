#!/usr/bin/env python3
"""Checker for Discrete Tomography. Usage: check.py INSTANCE OUTPUT (the contest's formats). Prints OK when the
densities are non-negative integers with the measured row and column sums, the non-zero cells are connected
(horizontally, vertically or diagonally) and there are no holes (every zero cell reaches the border of the slice
through horizontally or vertically adjacent zero cells); else what is wrong."""
import sys


def check(given: str, output: str) -> list[str]:
    numbers = [int(x) for x in given.split()]
    rows, cols = numbers[:2]
    row_sums, col_sums = numbers[2:2 + rows], numbers[2 + rows:2 + rows + cols]
    values = output.split()
    if len(values) != rows * cols or not all(v.isdigit() for v in values):
        return [f"the output must be {rows} lines of {cols} non-negative integers"]
    grid = [[int(values[i * cols + j]) for j in range(cols)] for i in range(rows)]
    errors = [f"row {i + 1} sums to {sum(grid[i])}, not {row_sums[i]}" for i in range(rows) if sum(grid[i]) != row_sums[i]]
    errors += [f"column {j + 1} sums to {sum(grid[i][j] for i in range(rows))}, not {col_sums[j]}" for j in range(cols)
               if sum(grid[i][j] for i in range(rows)) != col_sums[j]]
    if errors:
        return errors[:10]
    full = {(i, j) for i in range(rows) for j in range(cols) if grid[i][j]}
    if full:
        start = min(full)
        seen, stack = {start}, [start]
        while stack:
            i, j = stack.pop()
            for n in ((i + di, j + dj) for di in (-1, 0, 1) for dj in (-1, 0, 1)):
                if n in full and n not in seen:
                    seen.add(n)
                    stack.append(n)
        if seen != full:
            return ["the non-zero cells are not connected"]
    empty = {(i, j) for i in range(rows) for j in range(cols)} - full
    border = [(i, j) for i, j in empty if i in (0, rows - 1) or j in (0, cols - 1)]
    seen, stack = set(border), list(border)
    while stack:
        i, j = stack.pop()
        for n in ((i - 1, j), (i + 1, j), (i, j - 1), (i, j + 1)):
            if n in empty and n not in seen:
                seen.add(n)
                stack.append(n)
    if holes := sorted(empty - seen):
        return [f"cell ({holes[0][0] + 1},{holes[0][1] + 1}) is a hole"]
    return []


if __name__ == "__main__":
    errors = check(open(sys.argv[1]).read(), open(sys.argv[2]).read())
    print("\n".join(errors) if errors else "OK")
