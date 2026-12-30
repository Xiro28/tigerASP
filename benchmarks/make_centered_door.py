"""Build the instances of centered_door: small random networks, the answer found by brute force (every set of
removed wires, with the rules of the text taken literally) and checked against reference.lp.

    python benchmarks/make_centered_door.py
"""

import itertools
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tiger.asp import project, solve  # noqa: E402

FOLDER = Path(__file__).resolve().parent / "problems" / "centered_door"
# name: (seed, entrance chips, extra entrance wires, exit chips, the door opens, the distance equals the cable)
INSTANCES = {"i1_opens": (1, 6, 4, 7, True, False), "i2_exact": (2, 8, 5, 8, True, True),
             "i3_even_tree": (3, 7, 6, 6, True, False), "n1_short": (4, 7, 5, 9, False, True),
             "n2_far": (5, 9, 4, 7, False, False)}


def pieces(chips: list[int], wires: list[tuple], removed: int) -> list[int]:
    """Sizes of the pieces of a network once a chip is removed (wires are (a, b, ...))."""
    left, sizes = set(chips) - {removed}, []
    while left:
        todo, seen = [left.pop()], 1
        while todo:
            a = todo.pop()
            for w in wires:
                for x, y in ((w[0], w[1]), (w[1], w[0])):
                    if x == a and y in left:
                        left.remove(y), todo.append(y)
                        seen += 1
        sizes.append(seen)
    return sizes


def central(chips: list[int], wires: list[tuple]) -> set[int]:
    """Central chips of a connected network."""
    return {c for c in chips if all(s <= (len(chips) + 1) // 2 for s in pieces(chips, wires, c))}


def connected(chips: list[int], wires: list[tuple]) -> bool:
    """One piece (a chip that is not there leaves the rest whole)."""
    return pieces(chips + [-1], wires, -1) == [len(chips)]


def cable(n: int, wires: list[tuple]) -> int:
    """The longest cable: wires removed with the network connected and its central chips still central."""
    chips, before = list(range(n)), central(list(range(n)), wires)
    best = 0
    for k in range(len(wires) + 1):
        for out in itertools.combinations(range(len(wires)), k):
            kept = [w for i, w in enumerate(wires) if i not in out]
            if connected(chips, kept) and before <= central(chips, kept):
                best = max(best, sum(wires[i][2] for i in out))
    return best


def network(rng: random.Random, n: int, extra: int) -> list[tuple]:
    """A connected entrance network: a random tree plus extra wires, lengths 0..20."""
    wires = [(rng.randrange(i), i, rng.randint(0, 20)) for i in range(1, n)]
    while extra:
        a, b = sorted(rng.sample(range(n), 2))
        if all(w[:2] != (a, b) for w in wires):
            wires.append((a, b, rng.randint(0, 20)))
            extra -= 1
    return wires


def instance(seed: int, ne: int, extra: int, ns: int, opens: bool, exact: bool) -> tuple[str, int]:
    """The facts of one instance and its answer."""
    rng = random.Random(seed)
    wires = network(rng, ne, extra)
    length = cable(ne, wires)
    tree = [(rng.randrange(i), i) for i in range(1, ns)]
    middle = sorted(central(list(range(ns)), tree))
    door = rng.choice(middle) if opens else -1
    near = lambda: rng.randint(0, length)  # noqa: E731
    far = lambda: length + (1 if exact else rng.randint(1, 30))  # noqa: E731
    dist = {i: (length if exact and i == door else near() if i == door else far() if i in middle else near()) for i in range(ns)}
    facts = ([f"entrance_chips({ne})."] + [f"entrance_wire({a},{b},{l})." for a, b, l in wires] + [f"exit_chips({ns})."]
             + [f"exit_wire({a},{b})." for a, b in tree] + [f"distance({i},{d})." for i, d in dist.items()])
    return "\n".join(facts) + "\n", door


def main() -> None:
    """Write the instances; each answer must be the one of reference.lp."""
    reference = (FOLDER / "reference.lp").read_text()
    for name, spec in INSTANCES.items():
        facts, door = instance(*spec)
        got = [project(m.atoms, ["opens/1"]) for m in solve(reference + facts, 2, 60, ("--opt-mode=optN",)).optimal]
        assert {tuple(a) for a in got} == {(f"opens({door})",)}, (name, door, got)
        (FOLDER / "instances" / f"{name}.lp").write_text(facts)
        print(name, "opens", door)


if __name__ == "__main__":
    main()
