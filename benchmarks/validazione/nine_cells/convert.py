"""Nine Cells (LPCP 2023, problem 2): the contest's input as facts, and an answer set as the contest's output."""

import re


def facts(text: str) -> str:
    """cell(R,C,V) for the 9 cells, listed left-to-right, top-to-bottom."""
    values = [int(x) for x in text.split()]
    return "\n".join(" ".join(f"cell({r},{c},{values[(r - 1) * 3 + c - 1]})." for c in (1, 2, 3)) for r in (1, 2, 3)) + "\n"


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
