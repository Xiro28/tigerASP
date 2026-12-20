"""verify2020.py PROBLEM_DIR CONTEST_DIR: solve every instance of an LPCP 2020 problem (and the README's example) with
the reference encoding (reference/<problem>.lp), check that it has one answer set and that its contest output
has the SHA-1 given by the README; then write instances/cK.lp and cK.expected (example.lp only, without expected)."""
import hashlib, importlib.util, re, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from solve import solve

problem, contest = Path(sys.argv[1]), Path(sys.argv[2])
spec = importlib.util.spec_from_file_location("convert", problem / "convert.py")
convert = importlib.util.module_from_spec(spec); spec.loader.exec_module(convert)
readme = (contest / "README.md").read_text()
shas = dict((k, h) for h, k in re.findall(r"([0-9a-f]{40})  instance\.(\d+)\.out", readme))
example_in = re.search(r"Instance:\s*```\n(.*?)```", readme, re.S).group(1)
example_sha = re.search(r"SHA-1 of the expected output: `([0-9a-f]{40})`", readme).group(1)
reference = (Path(__file__).resolve().parent / "reference" / f"{problem.name}.lp").read_text()
(problem / "instances").mkdir(exist_ok=True)
items = [("example", example_in, example_sha)] + [(f"c{k}", (contest / f"instance.{k}.in").read_text(), shas[k]) for k in sorted(shas)]
for name, given, sha in items:
    f = convert.facts(given)
    models, status, g, t, exhausted = solve(reference + "\n" + f, 2)
    out = convert.answer(models[0][0], given) if models else ""
    ok = hashlib.sha1(out.encode()).hexdigest() == sha
    print(f"{name}: {status} models={len(models)} sha={'OK' if ok else 'MISMATCH'} ground={g:.1f}s total={t:.1f}s")
    if len(models) == 1 and ok:
        (problem / "instances" / f"{name}.lp").write_text(f)
        if name != "example":
            (problem / "instances" / f"{name}.expected").write_text("\n".join(a + "." for a in models[0][0]) + "\n")
