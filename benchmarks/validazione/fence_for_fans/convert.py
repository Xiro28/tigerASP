"""Fence for Fans (LPCP 2024, problem 4, simple version): the contest's instances are already facts; their comments
(the official optimal solutions and profits) are dropped. An answer set becomes one line "X1 Y1 X2 Y2" per fence atom."""

import re


def facts(text: str) -> str:
    """The instance without its comment lines."""
    return "\n".join(line for line in text.splitlines() if line.strip() and not line.startswith("%")) + "\n"


OWN = "% an input of the agent's own"  # its optimum is not known: check.py judges only that the answer is valid


def input_text(facts: str) -> str:
    """The contest's input of facts (as facts() writes them): the inverse of facts(), and the line OWN."""
    width, height = _one(facts, "width", 1)[0], _one(facts, "height", 1)[0]
    _within("the width", width, 1)
    _within("the height", height, 1)
    out = [f"width({width}).", f"height({height})."]
    for name in ("cost", "reward"):
        found = _atoms(facts, name, 3)
        if len(_cells(found, name, width, height)) != width * height:
            raise ValueError(f"every cell needs a {name}/3 fact")
        if name == "cost":
            for *_, v in found:
                _within("a cost", v, 0)
        out += [f"{name}({x},{y},{v})." for x, y, v in found]
    for name in ("length", "budget"):
        v, = _one(facts, name, 1)
        _within(f"the {name}", v, 0)
        out.append(f"{name}({v}).")
    return "\n".join(out) + f"\n{OWN}\n"


def answer(atoms: list[str], given: str) -> str:
    """One line per fence(X1,Y1,X2,Y2) atom."""
    lines = [" ".join(m.groups()) for a in atoms if (m := re.fullmatch(r"fence\((-?\d+),(-?\d+),(-?\d+),(-?\d+)\)", a))]
    return "\n".join(sorted(lines)) + "\n"


def _atoms(facts: str, name: str, arity: int) -> list[tuple[int, ...]]:
    """The arguments, integers, of every name/arity atom of facts, in their order; ValueError for a repeated atom."""
    found = [tuple(a.strip() for a in f.split(",")) for f in re.findall(rf"(?<!\w){name}\(([^()]*)\)", facts)]
    if any(len(f) != arity or not all(re.fullmatch(r"-?\d+", a) for a in f) for f in found):
        raise ValueError(f"{name} takes {arity} integers")
    if len(set(found)) != len(found):
        raise ValueError(f"a {name}/{arity} fact is given twice")
    return [tuple(map(int, f)) for f in found]


def _one(facts: str, name: str, arity: int) -> tuple[int, ...]:
    found = _atoms(facts, name, arity)
    if len(found) != 1:
        raise ValueError(f"exactly one {name}/{arity} fact is needed, there are {len(found)}")
    return found[0]


def _within(what: str, value: int, low: int, high: int | None = None) -> None:
    if value < low or high is not None and value > high:
        raise ValueError(f"{what} is {value}: it must be {f'at least {low}' if high is None else f'from {low} to {high}'}")


def _cells(found: list[tuple[int, ...]], name: str, rows: int, cols: int) -> dict[tuple[int, int], int]:
    """The value of each cell (its first two arguments) of the atoms found: in the grid, one value each."""
    cells = {}
    for r, c, *v in found:
        if not (1 <= r <= rows and 1 <= c <= cols):
            raise ValueError(f"{name}: the cell ({r},{c}) is outside the grid")
        if (r, c) in cells:
            raise ValueError(f"{name}: two values for the cell ({r},{c})")
        cells[r, c] = v[0] if v else 1
    return cells
