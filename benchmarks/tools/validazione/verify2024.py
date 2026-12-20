"""verify2024.py PROBLEM_DIR CONTEST_DIR: for problems 1-3 of LPCP 2024, the facts (the instance without comments)
and the official solution (its first comment line); the reference encoding (reference/<problem>.lp) must have
exactly that one answer set. Writes instances/cK.lp and cK.expected; the example is instance 1 (the problems.pdf
example), copied by hand to example.lp."""
import re, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from solve import solve

problem, contest = Path(sys.argv[1]), Path(sys.argv[2])
reference = (Path(__file__).resolve().parent / "reference" / f"{problem.name}.lp").read_text()
(problem / "instances").mkdir(exist_ok=True)
for f in sorted(contest.glob("instance*.lp")):
    lines = f.read_text().splitlines()
    facts = "\n".join(l for l in lines if l.strip() and not l.startswith("%")) + "\n"
    official = sorted(set(re.findall(r"\w+\([^()]*\)", next(l for l in lines if l.startswith("%")))))
    models, status, g, t, _ = solve(reference + "\n" + facts, 2)
    same = len(models) == 1 and models[0][0] == official
    k = int(re.search(r"(\d+)", f.name).group(1))
    print(f"c{k}: {status} models={len(models)} official={'SAME' if same else 'DIFFERENT'} {t:.1f}s")
    (problem / "instances" / f"c{k}.lp").write_text(facts)
    (problem / "instances" / f"c{k}.expected").write_text("\n".join(a + "." for a in official) + "\n")
