#!/usr/bin/env python3
"""Checker for Nine Cells. Usage: check.py INSTANCE OUTPUT (the contest's formats). Prints OK or what is wrong."""
import sys


def check(given: str, output: str) -> list[str]:
    values = [int(x) for x in given.split()]
    lines = [line.split() for line in output.strip("\n").split("\n")]
    if len(values) != 9 or len(lines) != 9:
        return ["the output must have nine lines"]
    increments = []
    for k, line in enumerate(lines, 1):
        if not line or line[-1] != "0" or not all(x.isdigit() and 1 <= int(x) <= 5 for x in line[:-1]):
            return [f"line {k} must be increments between 1 and 5 followed by 0"]
        increments.append([int(x) for x in line[:-1]])
    errors = []
    for cell in range(9):
        r, c = divmod(cell, 3)
        final = values[cell] + sum(increments[cell])
        final += sum(len(increments[n]) for n in range(9) if abs(n // 3 - r) + abs(n % 3 - c) == 1)
        if final != 9:
            errors.append(f"cell {cell + 1} ends with {final}, not 9")
    return errors


if __name__ == "__main__":
    errors = check(open(sys.argv[1]).read(), open(sys.argv[2]).read())
    print("\n".join(errors) if errors else "OK")
