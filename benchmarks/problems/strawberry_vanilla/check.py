#!/usr/bin/env python3
"""Checker for problem 2 (Strawberry vs Vanilla). Usage: check.py instance.N.in instance.N.out"""
import sys


def read_grid(path):
    nums = open(path).read().split()
    return nums


def check(inpath, outpath):
    errs = []
    it = iter(read_grid(inpath))
    R, C = int(next(it)), int(next(it))
    clues = [[int(next(it)) for _ in range(C)] for _ in range(R)]

    vals = read_grid(outpath)
    if len(vals) != R * C:
        return [f"output has {len(vals)} values, expected {R*C}"]
    if any(v not in ("0", "1") for v in vals):
        return ["output contains values other than 0/1"]
    g = [[int(vals[r * C + c]) for c in range(C)] for r in range(R)]

    seen = [[False] * C for _ in range(R)]
    for r0 in range(R):
        for c0 in range(C):
            if seen[r0][c0]:
                continue
            flavor = g[r0][c0]
            comp, stack, seen[r0][c0] = [], [(r0, c0)], True
            while stack:
                r, c = stack.pop()
                comp.append((r, c))
                for nr, nc in ((r - 1, c), (r + 1, c), (r, c - 1), (r, c + 1)):
                    if 0 <= nr < R and 0 <= nc < C and not seen[nr][nc] and g[nr][nc] == flavor:
                        seen[nr][nc] = True
                        stack.append((nr, nc))
            rs = [r for r, _ in comp]
            cs = [c for _, c in comp]
            h = max(rs) - min(rs) + 1
            w = max(cs) - min(cs) + 1
            is_rect = h * w == len(comp)  # bounding box fully filled
            name = "strawberry" if flavor else "vanilla"
            at = f"({min(rs)+1},{min(cs)+1})"
            if flavor and not is_rect:
                errs.append(f"strawberry block at {at} (size {len(comp)}) is not a rectangle")
            if not flavor and is_rect:
                errs.append(f"vanilla block at {at} is a {h}x{w} rectangle")
            for r, c in comp:
                if clues[r][c] and clues[r][c] != len(comp):
                    errs.append(f"clue {clues[r][c]} at ({r+1},{c+1}) but {name} block has {len(comp)} cells")
    return errs

if __name__ == "__main__":
    if len(sys.argv) == 3:
        e = check(sys.argv[1], sys.argv[2])
        print("\n".join(e) if e else "OK")
        sys.exit(1 if e else 0)
    else:
        sys.exit(__doc__)
