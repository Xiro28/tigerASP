"""Pipes (LPCP 2021, problem 3): the contest's input as facts, and an answer set as the contest's output."""

import re


def facts(text: str) -> str:
    """size(S) and one pipe(I,J,P) per cell, P the two-digit code of the pipe (type and orientation)."""
    numbers = iter(text.split())
    size = int(next(numbers))
    pipes = [f"pipe({r},{c},{next(numbers)})." for r in range(1, size + 1) for c in range(1, size + 1)]
    return f"size({size}).\n" + " ".join(pipes) + "\n"


def input_text(facts: str) -> str:
    """The contest's input of facts (as facts() writes them): the inverse of facts()."""
    (size,) = _one(facts, "size", 1)
    pipes = _atoms(facts, "pipe", 3)
    if len({(r, c) for r, c, _ in pipes}) != size * size or len(pipes) != size * size:
        raise ValueError("one pipe(I,J,P) is needed for each cell")
    return "\n".join([str(size)] + _grid(size, size, pipes)) + "\n"

def answer(atoms: list[str], given: str) -> str:
    """The rotations from the rotate(I,J,K) atoms, one per cell: cell (I,J) is listed K times, row by row; a cell
    without an atom, or with two, is a mistake."""
    size = int(given.split()[0])
    turns = {}
    for a in atoms:
        if m := re.fullmatch(r"rotate\((\d+),(\d+),(\d+)\)", a):
            i, j, k = map(int, m.groups())
            if (i, j) in turns:
                raise ValueError(f"two rotations of the pipe in ({i},{j})")
            turns[(i, j)] = k
    rotations = [f"{i} {j}" for i in range(1, size + 1) for j in range(1, size + 1) for _ in range(turns[(i, j)])]
    return "\n".join([str(len(rotations))] + rotations) + "\n"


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
