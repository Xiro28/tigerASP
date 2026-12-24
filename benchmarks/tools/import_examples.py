"""Import the answers of the examples of the LPCP problems: the README of every problem of the contests
(https://github.com/lpcp-contest/lpcp-contest-<year>) shows the answer of its example, so the contestants read it too.

    for y in 2020 2021 2022 2023 2024 2025 2026; do
        git clone --depth 1 https://github.com/lpcp-contest/lpcp-contest-$y /tmp/lpcp/$y; done
    python benchmarks/tools/import_examples.py /tmp/lpcp

instances/example.expected: the answer of the example, when it is the only one (or the optimum of the derby).
instances/example.possible: one valid answer among many, not always the best, when the contest's checker decides.
Nothing is written that is not verified: the input of the README is our example, the atoms in the contest's format are
the README's answer (when it is the only one), and the checker accepts them (when it decides). An example that is also a
hidden instance (remote_lights, street_builder) gets no answer: it would give away one that is scored. The examples of 2024 are
instance 1 of the contest: their expected output is c1.expected; fence_for_fans has its solution in a comment.
sudoku, latin_diagonal and graeco_latin are not of the LPCP: their examples have no answer."""

import importlib.util
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
import bench  # noqa: E402

README = {  # problem -> year/problem of its README
    "hot_pots": "2026/1", "strawberry_vanilla": "2026/2", "centered_door": "2026/3", "reversible_ledger": "2026/4", "minizinc_derby": "2026/5",
    "crazy_frog": "2021/1", "buttons_and_scissors": "2021/2", "pipes": "2021/3", "ball_sort": "2021/4", "water_sort": "2021/5",
    "fortress": "2022/1", "beer_jugs": "2022/2", "hashi": "2022/3", "robeep": "2022/4", "slant": "2022/5",
    "aquarium": "2020/1", "stitches": "2020/2", "tapa": "2020/3", "masyu": "2020/4", "shingoki": "2020/5",
    "exercise_grid": "2023/1", "nine_cells": "2023/2", "street_builder": "2023/3", "difference_game": "2023/4", "remote_lights": "2023/5",
    "discrete_tomography": "2025/1", "campus_fence": "2025/2", "leaper_tours": "2025/3", "city_lifelines": "2025/4"}
FIRST = ("area_fifty_won", "gates_to_truth", "tile_them_all")  # the example is c1


def numbered(name: str, out: str) -> list[str]:
    """name(K,...) for the K-th line after the first (the number of lines)."""
    return [f"{name}({k},{','.join(line.split())})" for k, line in enumerate(out.splitlines()[1:], 1)]


def cells(out: str) -> list[tuple[int, int, str]]:
    """(row, column, value) of a grid, its values separated by spaces."""
    return [(r, c, v) for r, line in enumerate(out.splitlines(), 1) for c, v in enumerate(line.split(), 1)]


def marked(name: str, out: str) -> list[str]:
    """name(R,C) for the cells with a *."""
    return [f"{name}({r},{c})" for r, line in enumerate(out.splitlines(), 1) for c, x in enumerate(line, 1) if x == "*"]


def links(name: str, out: str, base: int) -> list[str]:
    """name(R,C,h) for the first list of cells and name(R,C,v) for the second, their coordinates from base."""
    lines, atoms = [list(map(int, line.split())) for line in out.splitlines()], []
    for kind in "hv":
        n = lines.pop(0)[0]
        atoms += [f"{name}({r + 1 - base},{c + 1 - base},{kind})" for r, c in lines[:n]]
        lines = lines[n:]
    return atoms


def rotations(out: str, given: str) -> list[str]:
    turns, size = out.splitlines()[1:], int(given.split()[0])
    return [f"rotate({i},{j},{turns.count(f'{i} {j}')})" for i in range(1, size + 1) for j in range(1, size + 1)]


def bridges(out: str) -> list[str]:
    pairs = [tuple(int(x) + 1 for x in line.split()) for line in out.splitlines()[1:]]
    return [f"bridge({','.join(map(str, p))},{pairs.count(p)})" for p in dict.fromkeys(pairs)]


def procedures(out: str) -> list[str]:
    return [f"{name}({i},{x})" for name, line in zip(("main", "sub"), out.splitlines()) for i, x in enumerate(line.rstrip(" .").split(), 1)]


def steps(out: str, given: str) -> list[str]:
    """The two integers replaced at every line: those whose difference makes the next list."""
    left, atoms = sorted(map(int, given.split())), []
    for k, line in enumerate(out.splitlines(), 1):
        after = sorted(map(int, line.split()))
        a, b = next((a, b) for i, a in enumerate(left) for j, b in enumerate(left) if j < i
                    and sorted([x for n, x in enumerate(left) if n not in (i, j)] + [a - b]) == after)
        atoms, left = atoms + [f"step({k},{a},{b})"], after
    return atoms


def routes(out: str, given: str) -> list[str]:
    lines = [line.split() for line in given.strip().splitlines()]
    requests = [tuple(r) for r in lines[1 + int(lines[0][1]):]]
    paths = [line.split() for line in out.splitlines()[1:]]
    return [f"route({requests.index((p[0], p[-1])) + 1},{u},{v})" for p in paths for u, v in zip(p, p[1:])]


def atoms_of(name: str, out: str, given: str) -> list[str]:
    """The atoms of a README's answer, in the output format of our problem.md."""
    lines = out.splitlines()
    return {
        "hot_pots": lambda: [f"move({i},{m.split()[0].lower()},{m.split()[1]})" for i, m in enumerate(re.split(r",|\n", out), 1)],
        "strawberry_vanilla": lambda: [f"flavor({r},{c},{v})" for r, c, v in cells(out)],
        "centered_door": lambda: [f"opens({out})"],
        "reversible_ledger": lambda: [f"count({out})"],
        "minizinc_derby": lambda: [f"position({i},{p})" for p, i in enumerate(out.split(), 1)],
        "crazy_frog": lambda: numbered("jump", out), "buttons_and_scissors": lambda: numbered("cut", out),
        "pipes": lambda: rotations(out, given), "ball_sort": lambda: numbered("move", out), "water_sort": lambda: numbered("pour", out),
        "fortress": lambda: [f"wall({','.join(line.split())})" for line in lines[1:]],
        "beer_jugs": lambda: numbered("action", out), "hashi": lambda: bridges(out), "robeep": lambda: procedures(out),
        "slant": lambda: [f"bridge({r},{c},{'b' if x == chr(92) else 'f'})" for r, line in enumerate(lines, 1) for c, x in enumerate(line, 1)],
        "aquarium": lambda: marked("water", out), "stitches": lambda: links("stitch", out, 1), "tapa": lambda: marked("black", out),
        "masyu": lambda: links("link", out, 0), "shingoki": lambda: links("link", out, 0),
        "exercise_grid": lambda: [f"assign({r},{c},{v})" for r, c, v in cells(out)],
        "nine_cells": lambda: [f"increments({i // 3 + 1},{i % 3 + 1},{a},{line.split().count(a)})" for i, line in enumerate(lines)
                               for a in sorted(set(line.split()) - {"0"})],
        "street_builder": lambda: [f"road({r},{c},{v})" for r, c, v in cells(out) if v != "0"],
        "difference_game": lambda: steps(out, given),
        "remote_lights": lambda: [f"move({k},{','.join(line.split())})" for k, line in enumerate(lines, 1)],
        "discrete_tomography": lambda: [f"density({r},{c},{v})" for r, c, v in cells(out) if v != "0"],
        "campus_fence": lambda: [f"fence({','.join(line.split())})" for line in lines[1:]],
        "leaper_tours": lambda: [f"move({','.join(line.split())})" for line in lines],
        "city_lifelines": lambda: routes(out, given)}[name]()


def module(file: Path):
    """A python file of the benchmarks."""
    spec = importlib.util.spec_from_file_location(file.stem, file)
    found = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(found)
    return found


def example(readme: Path) -> tuple[str, str]:
    """The input and the answer of the example of a README: its first two blocks after the title Example."""
    text = re.split(r"^#+ Example.*$", readme.read_text(encoding="utf-8"), maxsplit=1, flags=re.M)[1]
    given, out = re.findall(r"```[^\n]*\n(.*?)```", text, re.S)[:2]
    return "\n".join(line.rstrip() for line in given.strip().splitlines()), "\n".join(line.rstrip() for line in out.strip("\n").splitlines())


def atoms_in(text: str) -> list[str]:
    """The atoms of a text, sorted."""
    return sorted(re.findall(r"\w+\([^()]*\)", text))


def hidden(folder: Path) -> list[str]:
    """The scored instances that are the example, and that the agent does not see."""
    facts, seen = atoms_in((folder / "instances" / "example.lp").read_text()), bench.seen_instances(folder)
    return [f.stem for f in sorted((folder / "instances").glob("*.lp")) if f.stem != "example" and f not in seen and atoms_in(f.read_text()) == facts]


def verified(folder: Path, given: str, out: str, atoms: list[str]) -> str:
    """"" when the atoms are the README's answer of our example, else what does not agree."""
    facts = (folder / "instances" / "example.lp").read_text()
    imported = ROOT / "benchmarks" / "tools" / "test" / "import_lpcp.py"
    known = module(folder / "convert.py").facts if (folder / "convert.py").exists() else getattr(module(imported), folder.name)
    if atoms_in(known(given)) != atoms_in(facts):
        return "the input of the README is not our example"
    if (folder / "instances" / "example.in").exists():
        return bench.verdict(folder, "example", atoms)
    if (folder / "convert.py").exists() and module(folder / "convert.py").answer(atoms, given).split() != out.split():
        return "the atoms do not give back the answer of the README"
    return ""


def write(folder: Path, atoms: list[str], given: str = "", out: str = "") -> None:
    """Write the answer of the example, when it is verified."""
    wrong = verified(folder, given, out, atoms) if given else bench.verdict(folder, "example", atoms)
    if same := hidden(folder):
        wrong = f"no answer given, the example is the hidden instance {', '.join(same)}"
    kind = "possible" if (folder / "instances" / "example.in").exists() else "expected"
    if not wrong:
        (folder / "instances" / f"example.{kind}").write_text("\n".join(a + "." for a in atoms) + "\n")
    print(f"{folder.name}: {wrong or f'{kind}, {len(atoms)} atoms'}")


if __name__ == "__main__":
    lpcp = Path(sys.argv[1])
    for folder in sorted((ROOT / "benchmarks").glob("*/*/")):
        if folder.name in README:
            year, n = README[folder.name].split("/")
            given, out = example(lpcp / year / f"problem-{n}" / "README.md")
            write(folder, atoms_of(folder.name, out, given), given, out)
        elif folder.name in FIRST:
            first = folder / "instances" / "c1.lp"
            assert first.read_text() == (folder / "instances" / "example.lp").read_text()
            (folder / "instances" / "example.expected").write_text(first.with_suffix(".expected").read_text())
            print(f"{folder.name}: expected, c1's")
        elif folder.name == "fence_for_fans":
            solution = next(line for line in (lpcp / "2024/problem-4/instance01.lp").read_text().splitlines() if line.startswith("% fence("))
            write(folder, re.findall(r"fence\([^()]*\)", solution))
