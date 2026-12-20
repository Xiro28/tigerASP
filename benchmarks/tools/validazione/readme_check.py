"""readme_check.py PROBLEM_DIR CONTEST_DIR: the README's example instance and "Possible output" through check.py."""
import re, subprocess, sys, tempfile
from pathlib import Path
problem, contest = Path(sys.argv[1]), Path(sys.argv[2])
readme = (contest / "README.md").read_text()
given = re.search(r"Instance(?: in input)?:\s*```\n(.*?)```", readme, re.S).group(1)
out = re.search(r"(?:Possible output|Solution in output):\s*```\n(.*?)```", readme, re.S).group(1)
with tempfile.TemporaryDirectory() as w:
    Path(w, "in").write_text(given); Path(w, "out").write_text(out)
    print(subprocess.run([sys.executable, str(problem / "check.py"), f"{w}/in", f"{w}/out"], capture_output=True, text=True).stdout.strip())
