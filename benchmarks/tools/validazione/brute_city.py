"""brute_city.py INSTANCE.in...: the maximum number of City Lifelines requests served by edge-disjoint simple paths, by brute force (a check of optimum.txt independent of clingo)."""
import sys
from pathlib import Path
for f in sys.argv[1:]:
    lines = [l.split() for l in Path(f).read_text().strip().splitlines()]
    n, m, k = map(int, lines[0])
    adj = {}
    for u, v in lines[1:1 + m]:
        adj.setdefault(int(u), []).append(int(v)); adj.setdefault(int(v), []).append(int(u))
    reqs = [tuple(map(int, r)) for r in lines[1 + m:1 + m + k]]
    def paths(a, b):
        out, stack = [], [(a, [a])]
        while stack:
            node, p = stack.pop()
            if node == b:
                out.append(frozenset(frozenset(e) for e in zip(p, p[1:]))); continue
            for x in adj.get(node, []):
                if x not in p: stack.append((x, p + [x]))
        return out
    options = [paths(a, b) for a, b in reqs]
    best = 0
    def search(i, used, count):
        global best
        best = max(best, count)
        if i == len(options) or count + len(options) - i <= best: return
        for p in options[i]:
            if not (p & used): search(i + 1, used | p, count + 1)
        search(i + 1, used, count)
    search(0, frozenset(), 0)
    print(f, best, [len(o) for o in options])
