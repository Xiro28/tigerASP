"""Beer Jugs (LPCP 2022, problem 2): the contest's input as facts, and an answer set as the contest's output."""

import re


def facts(text: str) -> str:
    """jugs(A,B), the capacities of the two jugs."""
    a, b = map(int, text.split()[:2])
    return f"jugs({a},{b}).\n"


def input_text(facts: str) -> str:
    """The contest's input of facts (as facts() writes them): the inverse of facts()."""
    a, b = _one(facts, "jugs", 2)
    return f"{a} {b}\n"

def answer(atoms: list[str], given: str) -> str:
    """The number of actions and the actions in order from the action(T,X) atoms; the actions must be numbered 1..N,
    once each."""
    actions = {}
    for a in atoms:
        m = re.fullmatch(r"action\((\d+),(\w+)\)", a)
        if not m:
            raise ValueError(f"not an action of the sequence: {a}")
        if int(m[1]) in actions:
            raise ValueError(f"two actions numbered {m[1]}")
        actions[int(m[1])] = m[2]
    if sorted(actions) != list(range(1, len(actions) + 1)):
        raise ValueError(f"the actions are not numbered 1..{len(actions)}")
    return "\n".join([str(len(actions))] + [actions[t] for t in range(1, len(actions) + 1)]) + "\n"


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
