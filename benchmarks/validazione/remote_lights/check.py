#!/usr/bin/env python3
"""Checker for Remote Lights. Usage: check.py INSTANCE OUTPUT (the contest's formats). Prints OK when every move
carries a remote controller to an adjacent room without one and at the end every room is lit; else what is wrong."""
import sys


def check(given: str, output: str) -> list[str]:
    values = [int(x) for x in given.split()]
    rooms = {divmod(k, 5): v for k, v in enumerate(values) if v}
    lit = {cell for cell, v in rooms.items() if v in (1, 3)}
    remotes = {cell for cell, v in rooms.items() if v in (3, 4)}
    for k, line in enumerate((line for line in output.split("\n") if line.strip()), 1):
        numbers = line.split()
        if len(numbers) != 4 or not all(x.isdigit() for x in numbers):
            return [f"move {k} is not four integers"]
        r, c, r2, c2 = (int(x) - 1 for x in numbers)
        if (r, c) not in remotes:
            return [f"move {k}: there is no remote controller in ({r + 1},{c + 1})"]
        if (r2, c2) not in rooms:
            return [f"move {k}: ({r2 + 1},{c2 + 1}) is not a room of the level"]
        if abs(r - r2) + abs(c - c2) != 1:
            return [f"move {k}: ({r + 1},{c + 1}) and ({r2 + 1},{c2 + 1}) are not adjacent rooms"]
        if (r2, c2) in remotes:
            return [f"move {k}: there already is a remote controller in ({r2 + 1},{c2 + 1})"]
        remotes = remotes - {(r, c)} | {(r2, c2)}
        lit ^= {(r2, c2)}
    if dark := sorted(set(rooms) - lit):
        return [f"room ({dark[0][0] + 1},{dark[0][1] + 1}) is dark at the end"]
    return []


if __name__ == "__main__":
    errors = check(open(sys.argv[1]).read(), open(sys.argv[2]).read())
    print("\n".join(errors) if errors else "OK")
