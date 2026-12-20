"""suboptimal.py: valid but not optimal answers (the reference with its objective forced worse) must be rejected."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]  # the repository
VALIDATION = ROOT / "benchmarks" / "validazione"
REFERENCE = Path(__file__).resolve().parent / "reference"  # <problem>.lp: the reference encodings
WORSE = {  # a constraint that forbids the optimum, appended to the reference (the optimization is dropped)
    "fence_for_fans": "q(Q) :- Q = #sum{ R-C,X,Y : on(X,Y), reward(X,Y,R), cost(X,Y,C) }. :- q(Q), best(B), Q >= B.",
    "difference_game": ":- final(V), best(B), V <= B.",
    "city_lifelines": ":- #count{ I : served(I) } >= B, best(B).",
    "remote_lights": ":- len(L), best(B), L <= B.",
}


def main() -> None:
    sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(Path(__file__).parent))
    import bench
    from solve import solve
    for name, worse in WORSE.items():
        folder = VALIDATION / name
        reference = (REFERENCE / f"{folder.name}.lp").read_text()
        plain = "\n".join(l for l in reference.splitlines() if not l.startswith(("#maximize", "#minimize")))
        found = []
        for lp in sorted((folder / "instances").glob("c*.lp")):
            models, *_ = solve(reference + "\n" + lp.read_text(), 1, opt=True)
            cost = models[-1][1][0]
            best = -cost if "#maximize" in reference else cost
            sub, status, *_ = solve(plain + "\n" + worse + f"\nbest({best}).\n" + lp.read_text(), 1)
            if not sub:
                found.append((lp.stem, status))
                continue
            found.append((lp.stem, best, bench.verdict(folder, lp.stem, sub[0][0])[:60] or "ACCEPTED"))
        print(name, found, flush=True)


if __name__ == "__main__":
    main()
