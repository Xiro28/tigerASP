"""Difference Game (LPCP 2023, problem 4): the contest's input as facts, and an answer set as the contest's output."""

import re


def facts(text: str) -> str:
    """number(I,V): the I-th initial integer is V."""
    return " ".join(f"number({i},{v})." for i, v in enumerate(text.split(), 1)) + "\n"


def input_text(facts: str) -> str:
    """The contest's input of facts (as facts() writes them): the inverse of facts()."""
    values = [v for v, in _numbered(facts, "number", 2)]
    _within("the number of integers", len(values), 1, 8)  # the checker tries every game
    for v in values:
        _within("an integer", v, 0)
    return " ".join(map(str, values)) + "\n"


def answer(atoms: list[str], given: str) -> str:
    """One line per step(K,A,B), in the order of K: the integers left after replacing A and B with |A-B|."""
    steps = {}
    for a in atoms:
        if m := re.fullmatch(r"step\((\d+),(\d+),(\d+)\)", a):
            k, x, y = map(int, m.groups())
            if k in steps:
                raise ValueError(f"two steps numbered {k}")
            steps[k] = (x, y)
    if sorted(steps) != list(range(1, len(steps) + 1)):
        raise ValueError(f"the steps are not numbered 1..{len(steps)}")
    numbers, lines = [int(x) for x in given.split()], []
    for k in range(1, len(steps) + 1):
        x, y = steps[k]
        for v in (x, y):
            if v not in numbers:
                raise ValueError(f"step {k} uses {v}, which is not among the integers left")
            numbers.remove(v)
        numbers.append(abs(x - y))
        lines.append(" ".join(map(str, numbers)))
    return "\n".join(lines) + "\n"


def _atoms(facts: str, name: str, arity: int) -> list[tuple[int, ...]]:
    """The arguments, integers, of every name/arity atom of facts, in their order; ValueError for a repeated atom."""
    found = [tuple(a.strip() for a in f.split(",")) for f in re.findall(rf"(?<!\w){name}\(([^()]*)\)", facts)]
    if any(len(f) != arity or not all(re.fullmatch(r"-?\d+", a) for a in f) for f in found):
        raise ValueError(f"{name} takes {arity} integers")
    if len(set(found)) != len(found):
        raise ValueError(f"a {name}/{arity} fact is given twice")
    return [tuple(map(int, f)) for f in found]


def _numbered(facts: str, name: str, arity: int, count: int | None = None) -> list[tuple[int, ...]]:
    """The arguments after the first of the name/arity atoms, whose first argument numbers them 1..count, once each."""
    found = sorted(_atoms(facts, name, arity))
    if [f[0] for f in found] != list(range(1, (len(found) if count is None else count) + 1)):
        raise ValueError(f"the first arguments of {name}/{arity} must be 1..{count or 'N'}, once each")
    return [f[1:] for f in found]


def _within(what: str, value: int, low: int, high: int | None = None) -> None:
    if value < low or high is not None and value > high:
        raise ValueError(f"{what} is {value}: it must be {f'at least {low}' if high is None else f'from {low} to {high}'}")
