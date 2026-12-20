"""score_reference.py [NAME...]: the reference encoding of each validation problem (all, or those named), scored by
bench.load_problem and bench.score as tiger bench scores an encoding: every instance must be right."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]  # the repository
VALIDATION = ROOT / "benchmarks" / "validazione"
REFERENCE = Path(__file__).resolve().parent / "reference"  # <problem>.lp: the reference encodings

def main() -> None:
    sys.path.insert(0, str(ROOT))
    import bench
    for name in sys.argv[1:] or sorted(p.name for p in VALIDATION.iterdir() if p.is_dir()):
        folder = VALIDATION / name
        problem = bench.load_problem(folder)
        scores = bench.score((REFERENCE / f"{name}.lp").read_text(), problem)
        ok = sum(s["correct"] for s in scores.values())
        print(f"{name}: {ok}/{len(scores)} criterion={bench.criterion_of(problem)} seen={problem['seen']}",
              {n: (s["got"], s["note"][:120]) for n, s in scores.items() if not s["correct"]} or "", flush=True)


if __name__ == "__main__":
    main()
