"""Nine Cells (LPCP 2023, problem 2): the contest's input as facts, and an answer set as the contest's output."""

import re


def facts(text: str) -> str:
    """cell(R,C,V) for the 9 cells, listed left-to-right, top-to-bottom."""
    values = [int(x) for x in text.split()]
    return "\n".join(" ".join(f"cell({r},{c},{values[(r - 1) * 3 + c - 1]})." for c in (1, 2, 3)) for r in (1, 2, 3)) + "\n"


def input_text(facts: str) -> str:
    """The contest's input of facts (as facts() writes them): the inverse of facts()."""
    cells = _cells(_atoms(facts, "cell", 3), "cell", 3, 3)
    if len(cells) != 9:
        raise ValueError(f"nine cells are needed, there are {len(cells)}")
    for v in cells.values():
        _within("a digit", v, 0, 8)
    return "".join(f"{cells[r, c]}\n" for r in (1, 2, 3) for c in (1, 2, 3))


def answer(atoms: list[str], given: str) -> str:
    """Nine lines, one per cell (left-to-right, top-to-bottom): its increments, each amount A repeated N times for
    increments(R,C,A,N), then 0."""
    amounts = {(r, c): [] for r in (1, 2, 3) for c in (1, 2, 3)}
    seen = set()
    for a in atoms:  # the statement: amounts 1..5, N >= 1, at most one atom per cell and amount
        if not (m := re.fullmatch(r"increments\((\d+),(\d+),(\d+),(\d+)\)", a)):
            raise ValueError(f"not an increments(R,C,A,N) atom of numbers: {a}")
        r, c, amount, n = map(int, m.groups())
        if (r, c) not in amounts:
            raise ValueError(f"no cell ({r},{c})")
        if not 1 <= amount <= 5 or n < 1:
            raise ValueError(f"{a}: the amount must be 1..5 and N at least 1")
        if (r, c, amount) in seen:
            raise ValueError(f"two atoms for cell ({r},{c}) and amount {amount}")
        seen.add((r, c, amount))
        amounts[r, c] += [amount] * n
    return "".join(" ".join(map(str, sorted(amounts[r, c]) + [0])) + "\n" for r in (1, 2, 3) for c in (1, 2, 3))


def _atoms(facts: str, name: str, arity: int) -> list[tuple[int, ...]]:
    """The arguments, integers, of every name/arity atom of facts, in their order; ValueError for a repeated atom."""
    found = [tuple(a.strip() for a in f.split(",")) for f in re.findall(rf"(?<!\w){name}\(([^()]*)\)", facts)]
    if any(len(f) != arity or not all(re.fullmatch(r"-?\d+", a) for a in f) for f in found):
        raise ValueError(f"{name} takes {arity} integers")
    if len(set(found)) != len(found):
        raise ValueError(f"a {name}/{arity} fact is given twice")
    return [tuple(map(int, f)) for f in found]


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
