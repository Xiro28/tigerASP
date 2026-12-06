"""Build the benchmark instances: a random solution of the reference encoding, then clues from it until it is unique.

    python benchmarks/make_instances.py

Writes benchmarks/problems/<problem>/instances/*.lp (uniqueness checked with clingo) and prints the example
instance of each problem with its solution, to paste in problem.md.
"""

import random
from pathlib import Path

import clingo

PROBLEMS = Path(__file__).resolve().parent / "problems"


def solutions(program: str, limit: int, seed: int = 0) -> list[list[clingo.Symbol]]:
    """Up to limit answer sets (shown atoms), with a random heuristic when seed is not 0."""
    args = [str(limit)] + ([f"--seed={seed}", "--rand-freq=1"] if seed else [])
    ctl = clingo.Control(args, logger=lambda *_: None)
    ctl.add("base", [], program)
    ctl.ground([("base", [])])
    found = []
    ctl.solve(on_model=lambda m: found.append(sorted(m.symbols(shown=True))))
    return found


def unique_instance(reference: str, given: str, clue, seed: int) -> str:
    """Facts given + clues (clue(atom) -> fact) from a random solution, added until the solution is unique."""
    rng = random.Random(seed)
    solution = solutions(reference + given, 1, seed)[0]
    rng.shuffle(solution)
    clues = []
    while len(solutions(reference + given + "".join(clues), 2)) > 1:
        clues.append(clue(solution[len(clues)]))
    return given + "\n" + "\n".join(sorted(clues)) + "\n"


def to_clue(atom: clingo.Symbol) -> str:
    """assign(R,C,V) or cell(R,C,A,B) as clue(...)."""
    return f"clue({','.join(map(str, atom.arguments))})."


INSTANCES = {
    "latin_diagonal": [("example", "size(5).", 11), ("i1_size5", "size(5).", 12), ("i2_size6", "size(6).", 13),
                       ("i3_size7", "size(7).", 14)],
    "graeco_latin": [("example", "size(4).", 21), ("i1_size4", "size(4).", 22), ("i2_size5", "size(5).", 23)],
    "sudoku": [("example", "subgrid(2).", 31), ("i1_4x4", "subgrid(2).", 32), ("i2_9x9", "subgrid(3).", 33),
               ("i3_9x9", "subgrid(3).", 34)],
}
UNSAT = {
    "latin_diagonal": {"u1_size3": "size(3).", "u2_conflict": "size(5).\nclue(1,1,1).\nclue(2,2,1)."},
    "graeco_latin": {"u1_size2": "size(2).", "u2_conflict": "size(4).\nclue(1,1,1,1).\nclue(2,2,1,1)."},
    "sudoku": {"u1_conflict": "subgrid(3).\nclue(1,1,5).\nclue(2,3,5)."},
}


def main() -> None:
    """Write every instance and print the examples."""
    for problem, specs in INSTANCES.items():
        folder = PROBLEMS / problem
        reference = (folder / "reference.lp").read_text()
        for name, given, seed in specs:
            facts = unique_instance(reference, given, to_clue, seed)
            (folder / "instances" / f"{name}.lp").write_text(facts)
            if name == "example":
                answer = " ".join(map(str, solutions(reference + facts, 1)[0]))
                print(f"===== {problem} example\n{facts}\nexpected: {answer}\n")
        for name, facts in UNSAT[problem].items():
            assert not solutions(reference + facts, 1), f"{problem}/{name} is satisfiable"
            (folder / "instances" / f"{name}.lp").write_text(facts + "\n")


if __name__ == "__main__":
    main()
