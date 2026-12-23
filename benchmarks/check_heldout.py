"""Check a problem of the held-out set (HELDOUT/problems/NAME) as tiger bench will score it: its tree is made
(make_tree: the example, the smallest and the largest instance seen, the others hidden), the reference encoding
(HELDOUT/references/NAME.lp) is its solution, and every example and hidden instance must pass, each
judged by the problem's checker through convert.py; each wrong answer of WRONG (a file of answer sets, one per
line, each an instance name then its atoms) must be rejected by the checker.

    poetry run python benchmarks/check_heldout.py NAME [NAME ...]

It prints, for each problem, the instances seen and hidden with their outcome and seconds, and exits 1 when one
fails."""

import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tiger import bench, checks  # noqa: E402

ROOT = Path(os.environ.get("TIGER_HELDOUT") or Path.home() / "tiger-heldout")
HELDOUT, REFERENCES = ROOT / "problems", ROOT / "references"


def check(name: str, folder: Path | None = None, reference: Path | None = None) -> bool:
    folder, reference = folder or HELDOUT / name, reference or REFERENCES / f"{name}.lp"
    with tempfile.TemporaryDirectory() as tmp:
        root = bench.make_tree(folder, Path(tmp) / name)
        (root.path / "solution.lp").write_text(reference.read_text())
        start = time.monotonic()
        seen = checks.check_all(root, fresh=True)
        hidden = checks.check_all(root, holdout=True, fresh=True)
        ok = all(o.ok for o in seen + hidden) and len(hidden) >= 5
        print(f"{name}: {'OK' if ok else 'FAILS'} ({time.monotonic() - start:.0f} s); "
              f"seen {len(seen)}, hidden {len(hidden)}")
        for kind, outcomes in (("seen", seen), ("hidden", hidden)):
            for o in outcomes:
                print(f"  {kind} {o.example}: {o.status} {o.seconds:.1f} s {'' if o.ok else o.reason[:300]}")
        return ok


if __name__ == "__main__":
    if len(sys.argv) == 3 and Path(sys.argv[1]).is_dir():
        results = [check(Path(sys.argv[1]).name, Path(sys.argv[1]), Path(sys.argv[2]))]
    else:
        results = [check(n) for n in sys.argv[1:]]
    sys.exit(0 if all(results) else 1)
