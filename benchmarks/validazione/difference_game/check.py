#!/usr/bin/env python3
"""Checker for Difference Game. Usage: check.py INSTANCE OUTPUT (the contest's formats). Prints OK when every line
follows from the previous one by replacing two integers with their absolute difference, the last line holds one
integer, and it is the smallest one that can be obtained; else what is wrong."""
import sys
from collections import Counter
from functools import lru_cache


@lru_cache(maxsize=None)
def smallest(numbers: tuple) -> int:
    """The smallest integer the game can end with from these integers (sorted)."""
    if len(numbers) == 1:
        return numbers[0]
    best = None
    for i in range(len(numbers)):
        for j in range(i + 1, len(numbers)):
            rest = numbers[:i] + numbers[i + 1:j] + numbers[j + 1:] + (abs(numbers[i] - numbers[j]),)
            value = smallest(tuple(sorted(rest)))
            best = value if best is None else min(best, value)
    return best


def check(given: str, output: str) -> list[str]:
    current = Counter(int(x) for x in given.split())
    lines = [line.split() for line in output.strip("\n").split("\n") if line.strip()]
    if len(lines) != sum(current.values()) - 1:
        return [f"the output must have {sum(current.values()) - 1} lines"]
    for k, line in enumerate(lines, 1):
        after = Counter(int(x) for x in line)
        values = sorted(current.elements())
        if not any(Counter(values[:i] + values[i + 1:j] + values[j + 1:] + [abs(values[i] - values[j])]) == after
                   for i in range(len(values)) for j in range(i + 1, len(values))):
            return [f"line {k} does not replace two integers with their absolute difference"]
        current = after
    final = next(iter(current.elements()))
    best = smallest(tuple(sorted(int(x) for x in given.split())))
    return [] if final == best else [f"the game ends with {final}: it is not the smallest integer that can be obtained"]


if __name__ == "__main__":
    errors = check(open(sys.argv[1]).read(), open(sys.argv[2]).read())
    print("\n".join(errors) if errors else "OK")
