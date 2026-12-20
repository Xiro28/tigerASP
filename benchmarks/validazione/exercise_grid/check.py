#!/usr/bin/env python3
"""Checker for Exercise Grid. Usage: check.py INSTANCE OUTPUT (the contest's formats). Prints OK or what is wrong."""
import sys


def check(given: str, output: str) -> list[str]:
    numbers = list(map(int, given.split()))
    size, cells = numbers[0], numbers[1:]
    fixed = [cells[i * size:(i + 1) * size] for i in range(size)]
    values = output.split()
    if len(values) != size * size or any(v not in ("0", "1") for v in values):
        return [f"the output must be {size} lines of {size} integers 0 or 1"]
    grid = [[int(values[i * size + j]) for j in range(size)] for i in range(size)]
    cols = [[grid[i][j] for i in range(size)] for j in range(size)]
    errors = []
    for i in range(size):
        for j in range(size):
            if fixed[i][j] != 2 and fixed[i][j] != grid[i][j]:
                errors.append(f"cell ({i + 1},{j + 1}) is {fixed[i][j]} in the instance")
    for name, lines in (("row", grid), ("column", cols)):
        for k, line in enumerate(lines, 1):
            if sum(line) != size // 2:
                errors.append(f"{name} {k} has {sum(line)} ones, not {size // 2}")
            for t in range(size - 2):
                if line[t] == line[t + 1] == line[t + 2]:
                    errors.append(f"{name} {k} has three equal values from position {t + 1}")
        if len({tuple(line) for line in lines}) != size:
            errors.append(f"two {name}s are equal")
    return errors[:10]


if __name__ == "__main__":
    errors = check(open(sys.argv[1]).read(), open(sys.argv[2]).read())
    print("\n".join(errors) if errors else "OK")
