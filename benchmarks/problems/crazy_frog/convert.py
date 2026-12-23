"""Crazy Frog (LPCP 2021, problem 1): the contest's input as facts, and an answer set as the contest's output."""

import re


def facts(text: str) -> str:
    """size(S), start(I,J) and one obstacle(I,J) per cell with an obstacle."""
    numbers = iter(text.split())
    size, i, j = int(next(numbers)), int(next(numbers)), int(next(numbers))
    obstacles = [f"obstacle({r},{c})." for r in range(1, size + 1) for c in range(1, size + 1) if int(next(numbers))]
    return f"size({size}).\nstart({i},{j}).\n" + " ".join(obstacles) + "\n"


def input_text(facts: str) -> str:
    """The contest's input of facts (as facts() writes them): the inverse of facts()."""
    (size,), (i, j) = _one(facts, "size", 1), _one(facts, "start", 2)
    obstacles = [(r, c, 1) for r, c in _atoms(facts, "obstacle", 2)]
    return "\n".join([f"{size} {i} {j}"] + _grid(size, size, obstacles)) + "\n"

def answer(atoms: list[str], given: str) -> str:
    """The number of jumps and their landing cells from the jump(K,I,J) atoms; the jumps must be numbered 1..N, once
    each."""
    jumps = {}
    for a in atoms:
        if m := re.fullmatch(r"jump\((\d+),(\d+),(\d+)\)", a):
            k, i, j = m.groups()
            if int(k) in jumps:
                raise ValueError(f"two jumps numbered {k}")
            jumps[int(k)] = f"{i} {j}"
    if sorted(jumps) != list(range(1, len(jumps) + 1)):
        raise ValueError(f"the jumps are not numbered 1..{len(jumps)}")
    return "\n".join([str(len(jumps))] + [jumps[k] for k in range(1, len(jumps) + 1)]) + "\n"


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
