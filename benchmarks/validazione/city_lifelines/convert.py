"""City Lifelines (LPCP 2025, problem 4): the contest's input as facts, and an answer set as the contest's output."""

import re


def facts(text: str) -> str:
    """intersections(N), street(U,V) and request(I,A,B) (I-th depot-hospital request, from depot A to hospital B)."""
    lines = [line.split() for line in text.strip().splitlines()]
    n, m, k = map(int, lines[0])
    out = [f"intersections({n})."]
    out.append(" ".join(f"street({u},{v})." for u, v in lines[1:1 + m]))
    out.append(" ".join(f"request({i},{a},{b})." for i, (a, b) in enumerate(lines[1 + m:1 + m + k], 1)))
    return "\n".join(out) + "\n"


OWN = "% an input of the agent's own"  # its optimum is not known: check.py judges only that the answer is valid


def input_text(facts: str) -> str:
    """The contest's input of facts (as facts() writes them): the inverse of facts(), and the line OWN."""
    n, = _one(facts, "intersections", 1)
    streets, requests = _atoms(facts, "street", 2), _numbered(facts, "request", 3)
    for pair in streets + requests:
        for u in pair:
            _within("an intersection", u, 1, n)
    if not requests:
        raise ValueError("there is no request")
    lines = [(n, len(streets), len(requests)), *streets, *requests]
    return "\n".join(" ".join(map(str, line)) for line in lines) + f"\n{OWN}\n"


def answer(atoms: list[str], given: str) -> str:
    """The number of served requests, then one line per served request: the intersections of its route, from the
    depot to the hospital, following its route(I,U,V) atoms."""
    lines = [line.split() for line in given.strip().splitlines()]
    n, m, k = map(int, lines[0])
    requests = {i: tuple(map(int, r)) for i, r in enumerate(lines[1 + m:1 + m + k], 1)}
    following = {}
    for a in atoms:
        if not (mt := re.fullmatch(r"route\((\d+),(\d+),(\d+)\)", a)):
            raise ValueError(f"not a route(I,U,V) atom of numbers: {a}")
        i, u, v = map(int, mt.groups())
        if i not in requests:
            raise ValueError(f"no request {i}")
        if (i, u) in following:
            raise ValueError(f"the route of request {i} leaves intersection {u} twice")
        following[i, u] = v
    routes = []
    for i in sorted({i for i, _ in following}):
        node, path = requests[i][0], [requests[i][0]]
        while (i, node) in following and len(path) <= len(following):
            node = following[i, node]
            path.append(node)
        if len(path) - 1 != sum(1 for j, _ in following if j == i):
            raise ValueError(f"the route(I,U,V) atoms of request {i} are not one path from its depot")
        if path[-1] != requests[i][1]:  # the checker matches a route with any request of its two ends: not request i's
            raise ValueError(f"the route of request {i} does not end at its hospital {requests[i][1]}")
        routes.append(" ".join(map(str, path)))
    return "\n".join([str(len(routes))] + routes) + "\n"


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


def _numbered(facts: str, name: str, arity: int, count: int | None = None) -> list[tuple[int, ...]]:
    """The arguments after the first of the name/arity atoms, whose first argument numbers them 1..count, once each."""
    found = sorted(_atoms(facts, name, arity))
    if [f[0] for f in found] != list(range(1, (len(found) if count is None else count) + 1)):
        raise ValueError(f"the first arguments of {name}/{arity} must be 1..{count or 'N'}, once each")
    return [f[1:] for f in found]


def _within(what: str, value: int, low: int, high: int | None = None) -> None:
    if value < low or high is not None and value > high:
        raise ValueError(f"{what} is {value}: it must be {f'at least {low}' if high is None else f'from {low} to {high}'}")
