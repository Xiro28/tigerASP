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
