"""Slant (LPCP 2022, problem 5): the contest's input as facts, and an answer set as the contest's output."""

import re

SLASH = {"b": "\\", "f": "/"}


def facts(text: str) -> str:
    """size(S) and one island(R,C,B) per point that is an island (B >= 0; -1 is an empty point)."""
    numbers = iter(text.split())
    size = int(next(numbers))
    islands = [f"island({r},{c},{b})." for r in range(1, size + 2) for c in range(1, size + 2) if (b := int(next(numbers))) >= 0]
    return f"size({size}).\n" + " ".join(islands) + "\n"


def input_text(facts: str) -> str:
    """The contest's input of facts (as facts() writes them): the inverse of facts()."""
    (size,) = _one(facts, "size", 1)
    return "\n".join([str(size)] + _grid(size + 1, size + 1, _atoms(facts, "island", 3), empty="-1")) + "\n"

def answer(atoms: list[str], given: str) -> str:
    """The S lines of \\ and / from the bridge(R,C,X) atoms, X b (\\) or f (/); a cell without an atom, with two, or
    with another X is a mistake."""
    size = int(given.split()[0])
    cells = {}
    for a in atoms:
        m = re.fullmatch(r"bridge\((\d+),(\d+),(\w+)\)", a)
        if not m:
            raise ValueError(f"not a bridge on a cell: {a}")
        r, c = int(m[1]), int(m[2])
        if (r, c) in cells:
            raise ValueError(f"two bridges on cell ({r},{c})")
        cells[(r, c)] = SLASH[m[3]]
    return "\n".join("".join(cells[(r, c)] for c in range(1, size + 1)) for r in range(1, size + 1)) + "\n"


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
