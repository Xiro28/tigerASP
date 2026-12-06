"""Import the instances of the LPCP contest 2026 (https://github.com/lpcp-contest/lpcp-contest-2026): each
instance.<k>.in becomes the facts instances/c<k>.lp, and its official solution instance.<k>.out the expected output
instances/c<k>.expected (the atoms of the output predicates; scored in place of reference.lp, see bench.py).

    git clone --depth 1 https://github.com/lpcp-contest/lpcp-contest-2026 /tmp/lpcp
    python benchmarks/import_lpcp.py /tmp/lpcp

problem-1 is hot_pots, problem-3 centered_door, problem-4 reversible_ledger, problem-5 minizinc_derby. The Hot Pots
solutions are unique: checked when they were imported (2026-11-06). Instance 3 of Hot Pots gives 7 targets for 8 pots:
the missing one is 0 (no target).
Left out (2026-11-09): instance 5 of problem-4 (K=18: its answer, 13587007808720, does not fit in clingo's 32-bit
integers) and instance 4 of problem-5 (its official solution lists 10 of its 15 instances). The solution of instance 5
of problem-5 is a clingo log: its permutation is read from the last answer. The MiniZinc Derby has many optimal
orders: bench.py scores it on the entertainment of the order, not on the atoms (see bench.py, derby).
The Derby lines are "I T S" (instance, team, score), as the contest's score.py reads them; its README says "S T I".
"""

import sys
from pathlib import Path

PROBLEMS = Path(__file__).resolve().parent / "problems"
DIRECTIONS = {"U": "u", "D": "d", "L": "l", "R": "r"}


def hot_pots(text: str) -> str:
    """The facts of a Hot Pots instance."""
    lines = [line.split() for line in text.strip().splitlines()]
    rows, cols, n, pots = map(int, lines[0])
    targets = lines[n + 1] + ["0"] * (pots - len(lines[n + 1]))
    facts = [f"grid_size({rows},{cols})."]
    facts += [" ".join(f"dumpling({i},{r},{c},{v})." for i, (r, c, v) in enumerate(lines[1:n + 1], 1))]
    facts += [" ".join(f"pot_target({a},{s})." for a, s in enumerate(targets, 1))]
    facts += [" ".join(f"pot_at({r},{c},{x})." for c, x in enumerate(row, 1) if x != "0") for r, row in enumerate(lines[n + 2:], 1)]
    return "\n".join(line for line in facts if line) + "\n"


def hot_pots_expected(text: str) -> str:
    """The expected moves of a Hot Pots solution."""
    moves = [line.split() for line in text.strip().splitlines()]
    return "\n".join(f"move({i},{DIRECTIONS[d]},{k})." for i, (d, k) in enumerate(moves, 1)) + "\n"


def centered_door(text: str) -> str:
    """The facts of a Centered Door instance (read as a stream of numbers: line breaks vary)."""
    numbers = iter(text.split())
    take = lambda: int(next(numbers))
    ne, me = take(), take()
    facts = [f"entrance_chips({ne})."] + [f"entrance_wire({take()},{take()},{take()})." for _ in range(me)]
    ns, ms = take(), take()
    facts += [f"exit_chips({ns})."] + [f"exit_wire({take()},{take()})." for _ in range(ms)]
    facts += [f"distance({i},{take()})." for i in range(ns)]
    return "\n".join(facts) + "\n"


def centered_door_expected(text: str) -> str:
    """The expected chip of a Centered Door solution."""
    return f"opens({int(text.split()[0])}).\n"


def reversible_ledger(text: str) -> str:
    """The fact of a Reversible Ledger instance."""
    return f"max_digits({int(text.split()[0])}).\n"


def reversible_ledger_expected(text: str) -> str:
    """The expected count of a Reversible Ledger solution."""
    return f"count({int(text.split()[0])}).\n"


def minizinc_derby(text: str) -> str:
    """The facts of a MiniZinc Derby instance: one line "I T S" per instance and team."""
    return "\n".join(f"score({i},{t},{s})." for i, t, s in (line.split() for line in text.splitlines() if len(line.split()) == 3)) + "\n"


def minizinc_derby_expected(text: str) -> str:
    """The order of a MiniZinc Derby solution as position(I,P) atoms: the instances in a line, or, in a clingo log,
    the permutation(I,P) atoms of its last answer."""
    if "Answer:" in text:
        last = text.split("Answer:")[-1].splitlines()[1]
        pairs = [atom[len("permutation("):-1].split(",") for atom in last.split() if atom.startswith("permutation(")]
        return " ".join(f"position({i},{p})." for i, p in sorted(pairs, key=lambda x: int(x[1]))) + "\n"
    return " ".join(f"position({i},{p})." for p, i in enumerate(text.split(), 1)) + "\n"


IMPORTS = {"problem-1": ("hot_pots", hot_pots, hot_pots_expected),
           "problem-3": ("centered_door", centered_door, centered_door_expected),
           "problem-4": ("reversible_ledger", reversible_ledger, reversible_ledger_expected),
           "problem-5": ("minizinc_derby", minizinc_derby, minizinc_derby_expected)}
LEFT_OUT = {("problem-4", "5"), ("problem-5", "4")}  # see above


def main() -> None:
    """Write instances/c<k>.lp and c<k>.expected of every imported problem."""
    repo = Path(sys.argv[1])
    for source, (name, facts, expected) in IMPORTS.items():
        folder = PROBLEMS / name / "instances"
        folder.mkdir(parents=True, exist_ok=True)
        for given in sorted((repo / source).glob("instance.*.in")):
            k = given.name.split(".")[1]
            if (source, k) in LEFT_OUT:
                continue
            (folder / f"c{k}.lp").write_text(facts(given.read_text()))
            (folder / f"c{k}.expected").write_text(expected(given.with_suffix(".out").read_text()))
            print(name, f"c{k}")


if __name__ == "__main__":
    main()
