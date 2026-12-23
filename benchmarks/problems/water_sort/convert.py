"""Water Sort (LPCP 2021, problem 5): the contest's input as facts, and an answer set as the contest's output."""

import re


def facts(text: str) -> str:
    """bottles(F,E) and one water(B,P,X) per slot of the full bottles 1..F."""
    numbers = iter(text.split())
    full, empty = int(next(numbers)), int(next(numbers))
    slots = [f"water({b},{p},{next(numbers)})." for b in range(1, full + 1) for p in range(1, 5)]
    return f"bottles({full},{empty}).\n" + " ".join(slots) + "\n"


def input_text(facts: str) -> str:
    """The contest's input of facts (as facts() writes them): the inverse of facts()."""
    full, empty = _one(facts, "bottles", 2)
    slots = {(int(b), int(p)): x for b, p, x in _atoms(facts, "water", 3)}
    if set(slots) != {(b, p) for b in range(1, full + 1) for p in range(1, 5)}:
        raise ValueError("one water(B,P,X) is needed for each bottle B in 1..F and position P in 1..4")
    return "\n".join([f"{full} {empty}"] + [" ".join(slots[b, p] for p in range(1, 5)) for b in range(1, full + 1)]) + "\n"

def answer(atoms: list[str], given: str) -> str:
    """The number of pours and their bottles from the pour(K,FROM,TO) atoms; the pours must be numbered 1..N,
    once each."""
    steps = {}
    for a in atoms:
        if m := re.fullmatch(r"pour\((\d+),(\d+),(\d+)\)", a):
            k, source, target = m.groups()
            if int(k) in steps:
                raise ValueError(f"two pours numbered {k}")
            steps[int(k)] = f"{source} {target}"
    if sorted(steps) != list(range(1, len(steps) + 1)):
        raise ValueError(f"the pours are not numbered 1..{len(steps)}")
    return "\n".join([str(len(steps))] + [steps[k] for k in range(1, len(steps) + 1)]) + "\n"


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
