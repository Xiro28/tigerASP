"""Hashi (LPCP 2022, problem 3): the contest's input as facts, and an answer set as the contest's output."""

import re


def facts(text: str) -> str:
    """grid_size(R,C) and one island(R,C,B) per island."""
    numbers = iter(text.split())
    rows, cols = int(next(numbers)), int(next(numbers))
    islands = [f"island({r},{c},{b})." for r in range(1, rows + 1) for c in range(1, cols + 1) if (b := int(next(numbers)))]
    return f"grid_size({rows},{cols}).\n" + " ".join(islands) + "\n"


def input_text(facts: str) -> str:
    """The contest's input of facts (as facts() writes them): the inverse of facts()."""
    rows, cols = _one(facts, "grid_size", 2)
    return "\n".join([f"{rows} {cols}"] + _grid(rows, cols, _atoms(facts, "island", 3))) + "\n"

def answer(atoms: list[str], given: str) -> str:
    """The number of bridges and one line per bridge from the bridge(R1,C1,R2,C2,N) atoms: N lines for the pair, with
    the 0-based coordinates of the contest's output; N below 1 is a mistake."""
    bridges = []
    for a in atoms:
        m = re.fullmatch(r"bridge\((\d+),(\d+),(\d+),(\d+),(-?\d+)\)", a)
        if not m:
            raise ValueError(f"not a bridge between two cells: {a}")
        r1, c1, r2, c2, n = map(int, m.groups())
        if n < 1:
            raise ValueError(f"{n} bridges in {a}")
        bridges += [f"{r1 - 1} {c1 - 1} {r2 - 1} {c2 - 1}"] * n
    return "\n".join([str(len(bridges))] + sorted(bridges)) + "\n"


def _atoms(facts: str, name: str, arity: int) -> list[tuple[str, ...]]:
    """The arguments of every name/arity atom of facts (as written)."""
    found = re.findall(rf"(?<![\w]){name}\(([^()]*)\)", facts)
    found = [tuple(a.strip() for a in f.split(",")) for f in found]
    if any(len(f) != arity for f in found):
        raise ValueError(f"{name} takes {arity} arguments")
    return found


def _one(facts: str, name: str, arity: int) -> tuple[int, ...]:
    found = _atoms(facts, name, arity)
    if len(found) != 1:
        raise ValueError(f"exactly one {name}/{arity} fact is needed, there are {len(found)}")
    return tuple(int(x) for x in found[0])


def _grid(rows: int, cols: int, cells, empty: str = "0", base: int = 1) -> list[str]:
    """The lines of a rows x cols grid of the values at (R,C) in cells, empty elsewhere."""
    grid = [[empty] * cols for _ in range(rows)]
    for r, c, v in cells:
        r, c = int(r) - base, int(c) - base
        if not (0 <= r < rows and 0 <= c < cols):
            raise ValueError(f"the cell ({r + base},{c + base}) is outside the grid")
        grid[r][c] = str(v)
    return [" ".join(row) for row in grid]
