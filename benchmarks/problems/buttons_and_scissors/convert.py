"""Buttons and Scissors (LPCP 2021, problem 2): the contest's input as facts, and an answer set as the contest's
output."""

import re


def facts(text: str) -> str:
    """size(S), colors(C) and one button(I,J,X) per cell."""
    numbers = iter(text.split())
    size, colors = int(next(numbers)), int(next(numbers))
    buttons = [f"button({r},{c},{next(numbers)})." for r in range(1, size + 1) for c in range(1, size + 1)]
    return f"size({size}).\ncolors({colors}).\n" + " ".join(buttons) + "\n"


def input_text(facts: str) -> str:
    """The contest's input of facts (as facts() writes them): the inverse of facts()."""
    (size,), (colors,) = _one(facts, "size", 1), _one(facts, "colors", 1)
    buttons = _atoms(facts, "button", 3)
    if len({(r, c) for r, c, _ in buttons}) != size * size or len(buttons) != size * size:
        raise ValueError("one button(I,J,X) is needed for each cell")
    return "\n".join([f"{size} {colors}"] + _grid(size, size, buttons)) + "\n"

def answer(atoms: list[str], given: str) -> str:
    """The number of cuts and their end cells from the cut(K,I1,J1,I2,J2) atoms; the cuts must be numbered 1..N,
    once each."""
    cuts = {}
    for a in atoms:
        if m := re.fullmatch(r"cut\((\d+),(\d+),(\d+),(\d+),(\d+)\)", a):
            k, *ends = m.groups()
            if int(k) in cuts:
                raise ValueError(f"two cuts numbered {k}")
            cuts[int(k)] = " ".join(ends)
    if sorted(cuts) != list(range(1, len(cuts) + 1)):
        raise ValueError(f"the cuts are not numbered 1..{len(cuts)}")
    return "\n".join([str(len(cuts))] + [cuts[k] for k in range(1, len(cuts) + 1)]) + "\n"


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
