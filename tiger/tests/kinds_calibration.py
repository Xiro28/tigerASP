"""The calibration of skills.kind_of (KIND_SIMILAR, KIND_MARGIN) on textbook problems that no benchmark has
(kinds_heldout.yaml): each problem's similarity to each kind, then the thresholds that get the most kinds right with
a wrong kind costing two (a wrong kind refuses a plan; a missed one only leaves the plan as it was without kinds).
Needs the embedding server (.env): `poetry run python tiger/tests/kinds_calibration.py`."""

from pathlib import Path

import yaml
from dotenv import load_dotenv

from tiger import semantic, skills

HELD_OUT = Path(__file__).with_name("kinds_heldout.yaml")


def main() -> None:
    load_dotenv(".env")
    kinds = [s for s in skills.available().values() if s.kind]
    names = [k.name for k in kinds]
    problems = yaml.safe_load(HELD_OUT.read_text())
    scored = [(p["kind"], semantic.rank(p["text"], [k.kind for k in kinds], instruction=skills.KIND_INSTRUCTION))
              for p in problems]
    if any(s is None for _, s in scored):
        raise SystemExit("no semantic search: set the embedding server in .env")
    for kind, s in scored:
        print(f"{kind:13}", "  ".join(f"{n} {v:.3f}" for n, v in zip(names, s)))

    def pick(s, similar, margin):
        ranked = sorted(zip(s, names), reverse=True)
        return "none" if ranked[0][0] < similar or ranked[0][0] - ranked[1][0] < margin else ranked[0][1]

    results = []
    for similar in [x / 100 for x in range(45, 71)]:
        for margin in [x / 100 for x in range(0, 13)]:
            got = [(kind, pick(s, similar, margin)) for kind, s in scored]
            right = sum(k == g for k, g in got)
            wrong = sum(g not in (k, "none") for k, g in got)
            results.append((right - 2 * wrong, right, wrong, similar, margin))
    top = max(r[0] for r in results)
    best = [r for r in results if r[0] == top]
    print(f"best: {best[0][1]} of {len(scored)} right, {best[0][2]} wrong, for similar "
          f"{min(r[3] for r in best)}-{max(r[3] for r in best)}, margin {min(r[4] for r in best)}-"
          f"{max(r[4] for r in best)}; now {skills.KIND_SIMILAR}, {skills.KIND_MARGIN}: "
          f"{sum(k == pick(s, skills.KIND_SIMILAR, skills.KIND_MARGIN) for k, s in scored)} right")


if __name__ == "__main__":
    main()
