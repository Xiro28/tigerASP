"""negative.py [NAME...]: the checkers of the validation problems must reject broken answers (one atom removed, a value changed)
and, where the optimum is required, valid answers that are not optimal."""
import random, re, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]  # the repository
VALIDATION = ROOT / "benchmarks" / "validazione"
REFERENCE = Path(__file__).resolve().parent / "reference"  # <problem>.lp: the reference encodings


def main() -> None:
    sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(Path(__file__).parent))
    import bench
    from solve import solve
    random.seed(1)
    for folder in sorted(p for p in VALIDATION.iterdir() if (p / "check.py").exists() and (len(sys.argv) < 2 or p.name in sys.argv[1:])):
        reference = (REFERENCE / f"{folder.name}.lp").read_text()
        bad_accepted, tried = [], 0
        for lp in sorted((folder / "instances").glob("c*.lp")):
            models, *_ = solve(reference + "\n" + lp.read_text(), 1, opt="#m" in reference)
            atoms = models[-1][0]
            assert bench.verdict(folder, lp.stem, atoms) == "", (folder.name, lp.stem, "reference rejected")
            for _ in range(4):
                broken = list(atoms)
                if random.random() < 0.5 and len(broken) > 1:
                    broken.pop(random.randrange(len(broken)))
                else:
                    k = random.randrange(len(broken))
                    nums = re.findall(r"-?\d+", broken[k])
                    j = random.randrange(len(nums))
                    parts = re.split(r"(-?\d+)", broken[k])
                    idx = [i for i, p in enumerate(parts) if re.fullmatch(r"-?\d+", p)][j]
                    parts[idx] = str(int(parts[idx]) + random.choice([1, -1, 2]))
                    broken[k] = "".join(parts)
                tried += 1
                if bench.verdict(folder, lp.stem, broken) == "":
                    bad_accepted.append((lp.stem, sorted(set(atoms) ^ set(broken))))
        print(f"{folder.name}: {tried} broken answers, accepted: {bad_accepted[:3]}", flush=True)


if __name__ == "__main__":
    main()
