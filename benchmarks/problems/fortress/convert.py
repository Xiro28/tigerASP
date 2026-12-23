"""Fortress (LPCP 2022, problem 1): the contest's input as facts, and an answer set as the contest's output."""

import re


def facts(text: str) -> str:
    """grid_size(R,C) and one poi(R,C,D) per point-of-interest."""
    numbers = iter(text.split())
    rows, cols = int(next(numbers)), int(next(numbers))
    pois = [f"poi({r},{c},{d})." for r in range(1, rows + 1) for c in range(1, cols + 1) if (d := int(next(numbers)))]
    return f"grid_size({rows},{cols}).\n" + " ".join(pois) + "\n"


def input_text(facts: str) -> str:
    """The contest's input of facts (as facts() writes them): the inverse of facts()."""
    rows, cols = _one(facts, "grid_size", 2)
    return "\n".join([f"{rows} {cols}"] + _grid(rows, cols, _atoms(facts, "poi", 3))) + "\n"

def answer(atoms: list[str], given: str) -> str:
    """The number of walls and their cells from the wall(R,C) atoms; an atom with other arguments is a mistake."""
    walls = []
    for a in atoms:
        m = re.fullmatch(r"wall\((\d+),(\d+)\)", a)
        if not m:
            raise ValueError(f"not a wall of a cell: {a}")
        walls.append(f"{m[1]} {m[2]}")
    return "\n".join([str(len(walls))] + sorted(walls)) + "\n"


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
