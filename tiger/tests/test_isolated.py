"""The agents of tiger bench run isolated (tiger/isolated.py): what they can read and write, their clingo, their text."""
import os
import subprocess
import sys
from pathlib import Path

import pytest

from tiger import bench, isolated, script_rule

LUA = "#script (lua)\nfunction main(prg) prg:ground({{\"base\", {}}}) prg:solve() end\n#end.\n"
MAIN = "#script (python)\ndef main(prg):\n    prg.ground([(\"base\", [])])\n    prg.solve()\n#end.\n"
TERM = "#script (python)\nfrom clingo import Number\ndef twice(x):\n    return Number(2 * x.number)\n#end.\na(@twice(4)).\n"


@pytest.fixture
def run(tmp_path):
    """run(tiger, command...): the command as an agent's child, isolated; its folders are those of a bench run."""
    if not Path("/sys/kernel/security/lsm").exists() or "landlock" not in Path("/sys/kernel/security/lsm").read_text():
        pytest.skip("no Landlock in this kernel")
    out = tmp_path / "outside.txt"
    out.write_text("secret")
    made = {}

    def start(tiger: bool, *command: str, stdin: str = "") -> subprocess.CompletedProcess:
        if tiger not in made:
            top = tmp_path / f"run{tiger}"
            for f in ("problem", "judge", "home"):
                (top / f).mkdir(parents=True)
            (top / "judge" / "judge.py").write_text("the judge")
            env = dict(os.environ) | {"PATH": f"{Path(sys.executable).parent}{os.pathsep}{os.environ['PATH']}"}
            made[tiger] = isolated.wrap("/usr/bin/env", top, env, tiger), env, top
        before, env, top = made[tiger]
        return subprocess.run([*before, *command], cwd=top / "problem", env=env, input=stdin, capture_output=True,
                              text=True, timeout=60)
    start.outside = out
    return start


def test_an_agent_reads_and_writes_its_own_folder_only(run):
    assert run(False, "sh", "-c", "echo a. > x.lp && cat x.lp && rm x.lp").stdout == "a.\n"
    for command in (f"cat {run.outside}", f"echo x > {run.outside}", f"ls {Path.home()}", f"cat {bench.__file__}",
                    f"cat {Path(bench.__file__).parent.parent}/pyproject.toml", "cat ../judge/judge.py",
                    f"python3 -c 'open(\"{run.outside}\")'", "ls ../.."):
        done = run(False, "sh", "-c", command)
        assert done.returncode and "ermission denied" in done.stderr, command
    assert run.outside.read_text() == "secret"


def test_a_file_has_a_most_and_bash_starts_quietly(run):
    done = run(False, "sh", "-c", "head -c 1200000000 /dev/zero > big; ls -l big | cut -d' ' -f5; rm big")
    assert int(done.stdout) <= isolated.MOST
    done = run(False, "bash", "-ic", "echo ok")
    assert "ok" in done.stdout and "bashrc" not in done.stderr


def test_tigers_tools_read_its_code_and_the_judge_not_the_benchmarks(run):
    assert run(True, "cat", "../judge/judge.py").stdout == "the judge"
    assert run(True, "tiger", "--help").returncode == 0
    for path in (bench.PROBLEMS, Path(bench.__file__).parent / "tests", run.outside):
        assert "ermission denied" in run(True, "ls" if path.is_dir() else "cat", str(path)).stderr


def test_the_agents_clingo_is_the_one_that_scores(run):
    import clingo
    assert f"clingo version {clingo.__version__}" in run(False, "clingo", "-", stdin="a.").stdout
    assert "a(8)" in run(False, "clingo", stdin=TERM).stdout
    shown = run(False, "clingo", "-", "0", "-c", "n=2", stdin="{a(1..n)}.").stdout
    assert "Models       : 4" in shown
    for program in (LUA, MAIN):
        done = run(False, "clingo", "-", stdin=program)
        assert done.returncode and "may only compute" in done.stderr and "Answer" not in done.stdout
        assert script_rule.scripts_said(program)
    steps = "#include <incmode>. #program step(t). a(t). #program check(t). :- query(t), t < 3."
    assert "SATISFIABLE" in run(False, "clingo", stdin=steps).stdout


def test_the_text_and_the_shell_only_when_asked(monkeypatch):
    monkeypatch.delenv(isolated.Isolated.ENV, raising=False)
    before, shell = bench.bare_prompt(), bench.bare_shell()
    assert "python" not in before and "python3" not in shell
    monkeypatch.setenv(isolated.Isolated.ENV, "1")
    assert bench.bare_prompt() == before + isolated.Isolated.NOTE and bench.bare_shell() == (*shell, "python3", "python")


DRAFT = """p(1..3). c(1..2).
__apply_template__("@dumbo/guess total function", (domain, p), (codomain, c), (function, at)).
"""


def test_the_clingo_of_the_arm_with_templates_expands_them(run, monkeypatch):
    monkeypatch.delenv("TIGER_TEMPLATES", raising=False)
    run(True, "sh", "-c", "printf -- '---\\ntitle: N\\ninput: [p/1]\\noutput: [at/2]\\n---\\nN\\n' > problem.md")
    done = run(True, "sh", "-c", f"mkdir -p scratch; cat > scratch/d.lp <<'E'\n{DRAFT}E\nclingo scratch/d.lp 0 --quiet=2")
    assert "Models       : 8" in done.stdout, done.stderr
    assert "Reading from scratch/d.lp" in done.stdout and "expanded" not in done.stdout + done.stderr
    assert "expanded-" not in run(True, "sh", "-c", "ls -R $TMPDIR").stdout  # nothing left
    done = run(True, "sh", "-c", f"cat > scratch/e.lp <<'E'\n{DRAFT}bad(X) :- at(Y,_).\nE\nclingo scratch/e.lp")
    assert "scratch/e.lp (templates expanded), line " in done.stderr and "in: bad(X) :- at(Y,_)." in done.stderr, done.stderr
    assert done.returncode and "expanded-" not in done.stderr
    assert "none.lp" in run(True, "clingo", "scratch/none.lp").stderr
    assert "Models       : 4" in run(True, "clingo", "-", "0", stdin="{a(1..2)}.").stdout
    done = run(True, "clingo", "-", stdin='__apply_template__("@dumbo/no such template").')
    assert done.returncode and "o such template" in done.stderr
    for program in (LUA, MAIN):
        assert "may only compute" in run(True, "clingo", "-", stdin=program).stderr


def test_without_templates_clingo_is_the_plain_one(run, monkeypatch):
    monkeypatch.setenv("TIGER_TEMPLATES", "off")
    assert "Models       : 8" not in run(True, "clingo", "-", "0", stdin=DRAFT).stdout
