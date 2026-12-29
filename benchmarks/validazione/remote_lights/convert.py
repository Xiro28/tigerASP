"""Remote Lights (LPCP 2023, problem 5): the contest's input as facts, and an answer set as the contest's output."""

import re


def facts(text: str) -> str:
    """room(R,C) for the rooms of the level, lit(R,C) for those initially turned on, remote(R,C) for those with a remote
    controller."""
    values = [int(x) for x in text.split()]
    out = []
    for k, v in enumerate(values):
        r, c = divmod(k, 5)
        if v:
            out.append(f"room({r + 1},{c + 1}).")
        if v in (1, 3):
            out.append(f"lit({r + 1},{c + 1}).")
        if v in (3, 4):
            out.append(f"remote({r + 1},{c + 1}).")
    return " ".join(out) + "\n"


def input_text(facts: str) -> str:
    """The contest's input of facts (as facts() writes them): the inverse of facts()."""
    rooms, lit, remote = (set(_cells(_atoms(facts, name, 2), name, 5, 5)) for name in ("room", "lit", "remote"))
    if not rooms:
        raise ValueError("there is no room")
    if other := (lit | remote) - rooms:
        raise ValueError(f"the cell {min(other)} is lit or has a remote controller, and is no room")
    value = {(False, False): 2, (True, False): 1, (True, True): 3, (False, True): 4}  # by lit, remote
    return "".join(" ".join(str(value[(r, c) in lit, (r, c) in remote] if (r, c) in rooms else 0) for c in range(1, 6))
                   + "\n" for r in range(1, 6))


def answer(atoms: list[str], given: str) -> str:
    """One line "R C R' C'" per move(K,R,C,R',C'), in the order of K."""
    moves = {}
    for a in atoms:
        if m := re.fullmatch(r"move\((\d+),(\d+),(\d+),(\d+),(\d+)\)", a):
            k, *cells = map(int, m.groups())
            if k in moves:
                raise ValueError(f"two moves numbered {k}")
            moves[k] = cells
    if sorted(moves) != list(range(1, len(moves) + 1)):
        raise ValueError(f"the moves are not numbered 1..{len(moves)}")
    return "".join(" ".join(map(str, moves[k])) + "\n" for k in range(1, len(moves) + 1))


def _atoms(facts: str, name: str, arity: int) -> list[tuple[int, ...]]:
    """The arguments, integers, of every name/arity atom of facts, in their order; ValueError for a repeated atom."""
    found = [tuple(a.strip() for a in f.split(",")) for f in re.findall(rf"(?<!\w){name}\(([^()]*)\)", facts)]
    if any(len(f) != arity or not all(re.fullmatch(r"-?\d+", a) for a in f) for f in found):
        raise ValueError(f"{name} takes {arity} integers")
    if len(set(found)) != len(found):
        raise ValueError(f"a {name}/{arity} fact is given twice")
    return [tuple(map(int, f)) for f in found]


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
