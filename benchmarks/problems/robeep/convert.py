"""RoBeep! (LPCP 2022, problem 4): the contest's input as facts, and an answer set as the contest's output."""

import re


def facts(text: str) -> str:
    """grid_size(R,C), one height(R,C,H) per cell that is not a hole, start(R,C,D), main_size(M), sub_size(S) and one
    bulb(R,C) per light bulb; the contest's 0-based coordinates become 1-based."""
    numbers = iter(text.split())
    rows, cols, r0, c0, d0, main, sub, bulbs = (int(next(numbers)) for _ in range(8))
    heights = [f"height({r},{c},{h})." for r in range(1, rows + 1) for c in range(1, cols + 1) if (h := int(next(numbers))) >= 0]
    targets = [f"bulb({int(next(numbers)) + 1},{int(next(numbers)) + 1})." for _ in range(bulbs)]
    return (f"grid_size({rows},{cols}).\n" + " ".join(heights) + f"\nstart({r0 + 1},{c0 + 1},{d0}).\n"
            f"main_size({main}).\nsub_size({sub}).\n" + " ".join(targets) + "\n")


def input_text(facts: str) -> str:
    """The contest's input of facts (as facts() writes them): the inverse of facts(); 1-based coordinates become the
    contest's 0-based ones."""
    rows, cols = _one(facts, "grid_size", 2)
    r0, c0, d0 = _one(facts, "start", 3)
    (main,), (sub,) = _one(facts, "main_size", 1), _one(facts, "sub_size", 1)
    bulbs = _atoms(facts, "bulb", 2)
    lines = [f"{rows} {cols} {r0 - 1} {c0 - 1} {d0} {main} {sub} {len(bulbs)}"]
    lines += _grid(rows, cols, _atoms(facts, "height", 3), empty="-1")
    lines += [f"{int(r) - 1} {int(c) - 1}" for r, c in bulbs]
    return "\n".join(lines) + "\n"

def answer(atoms: list[str], given: str) -> str:
    """The main procedure and the subroutine, one line each ended by " .", from the main(I,X) and sub(I,X) atoms; each
    procedure must have exactly one action for each of its M (or S) instructions."""
    size = dict(zip(("main", "sub"), map(int, given.split()[5:7])))
    procedures = {"main": {}, "sub": {}}
    for a in atoms:
        m = re.fullmatch(r"(main|sub)\((\d+),(\w+)\)", a)
        if not m:
            raise ValueError(f"not an instruction of a procedure: {a}")
        if int(m[2]) in procedures[m[1]]:
            raise ValueError(f"two actions for instruction {m[2]} of {m[1]}")
        procedures[m[1]][int(m[2])] = m[3]
    lines = []
    for name, steps in procedures.items():
        if sorted(steps) != list(range(1, size[name] + 1)):
            raise ValueError(f"the instructions of {name} are not numbered 1..{size[name]}")
        lines.append(" ".join([steps[i] for i in range(1, size[name] + 1)] + ["."]))
    return "\n".join(lines) + "\n"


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
