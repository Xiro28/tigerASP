"""build_checked.py PROBLEM_DIR CONTEST_DIR: instance.K.in -> instances/cK.in + cK.lp (convert.facts); the README's
example instance -> instances/example.in + example.lp."""
import importlib.util, re, sys
from pathlib import Path

problem, contest = Path(sys.argv[1]), Path(sys.argv[2])
spec = importlib.util.spec_from_file_location("convert", problem / "convert.py")
convert = importlib.util.module_from_spec(spec); spec.loader.exec_module(convert)
(problem / "instances").mkdir(exist_ok=True)
for f in sorted(contest.glob("instance.*.in")):
    k = f.name.split(".")[1]
    (problem / "instances" / f"c{k}.in").write_text(f.read_text())
    (problem / "instances" / f"c{k}.lp").write_text(convert.facts(f.read_text()))
readme = (contest / "README.md").read_text()
example = re.search(r"Instance(?: in input)?:\s*```\n(.*?)```", readme, re.S).group(1)
(problem / "instances" / "example.in").write_text(example)
(problem / "instances" / "example.lp").write_text(convert.facts(example))
print(sorted(p.name for p in (problem / "instances").iterdir()))
