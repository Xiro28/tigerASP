"""The clingo of the agents' shell (tiger/shell_clingo.py): it answers soon, goes on behind, and prints only so much."""
import os
import subprocess
import sys
import time

import pytest

from tiger import isolated, shell_clingo
from tiger.shell_clingo import Clingo

HARD = "{p(P,H) : H = 1..11} = 1 :- P = 1..12. :- p(P,H), p(Q,H), P < Q."  # pigeons: a search without end
ENDLESS = "{a(1..60)}."


@pytest.fixture
def shell(tmp_path):
    """shell(command): run in the agent's folder, with its clingo, which waits 1 second here and goes on up to 5."""
    work, temporary = tmp_path / "problem", tmp_path / "tmp"
    work.mkdir()
    temporary.mkdir()
    bin_ = isolated.commands(tmp_path / "commands", work)
    (work / "hard.lp").write_text(HARD)
    (work / "endless.lp").write_text(ENDLESS)
    env = os.environ | {"PATH": f"{bin_}{os.pathsep}{os.environ['PATH']}", "TMPDIR": str(temporary),
                        "TIGER_CLINGO_WAIT": "1", "TIGER_CLINGO_SECONDS": "5"}

    def run(command: str) -> subprocess.CompletedProcess:
        return subprocess.run(["bash", "-c", command], cwd=work, env=env, capture_output=True, text=True, timeout=30)
    run.work, run.temporary = work, temporary
    return run


def last(file, seconds: float = 12) -> str:
    """The last line of a run in the background, once it has ended."""
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        if file.exists() and (line := file.read_text().splitlines()[-1:]) and line[0].startswith(("Ended", "Stopped")):
            return line[0]
        time.sleep(0.1)
    raise AssertionError(file.read_text() if file.exists() else f"no {file}")


def test_a_short_run_is_clingos_own(shell):
    done = shell("echo 'a. {b}.' | clingo - 0")
    assert "Models       : 2" in done.stdout and not done.stderr and done.returncode == 30
    assert shell("echo 'a :- b(X' | clingo -").returncode == 65
    assert not (shell.work / "scratch").exists()


def test_a_long_run_goes_on_in_the_background(shell):
    began = time.monotonic()
    done = shell("clingo hard.lp | grep -c Solving; clingo hard.lp > out.txt && echo next")
    assert time.monotonic() - began < 4
    assert done.stdout == "1\n" and done.stderr.count("Still running after 1 seconds. It goes on in the background, up "
                                                      "to 5 seconds in all, and writes to scratch/clingo-") == 2
    assert last(shell.work / "scratch" / "clingo-1.txt") == Clingo.TOO_LONG.format(seconds=5)
    assert last(shell.work / "scratch" / "clingo-2.txt") == Clingo.TOO_LONG.format(seconds=5)
    assert "Solving..." in (shell.work / "scratch" / "clingo-2.txt").read_text()
    assert not any(f.is_file() for f in shell.temporary.rglob("*"))


def test_one_that_ends_in_the_background_has_all_its_output(shell):
    done = shell(f"'{sys.executable}' '{shell_clingo.__file__}' . sh -c 'echo soon; sleep 2; echo late'")
    assert done.stdout == "soon\n" and "Still running" in done.stderr
    assert last(shell.work / "scratch" / "clingo-1.txt").startswith("Ended after 2 ")
    assert (shell.work / "scratch" / "clingo-1.txt").read_text().startswith("soon\nlate\n")


def test_two_go_on_at_most(shell):
    shell("clingo hard.lp & clingo hard.lp & wait")
    shell("clingo hard.lp")
    lines = [last(shell.work / "scratch" / f"clingo-{n}.txt") for n in (1, 2, 3)]
    assert sum("newer runs of clingo took its place" in line for line in lines) == 1 and "place" not in lines[2], lines


def test_output_without_end_is_stopped(shell):
    done = shell("clingo endless.lp 0")
    assert len(done.stdout) == Clingo.MOST and done.returncode == 1
    assert "Stopped: more than 200 KB of output. Ask for fewer answer sets, or show fewer predicates." in done.stderr
    assert shell("clingo endless.lp 0 | head -1").stdout.startswith("clingo version")
    time.sleep(0.5)
    left = subprocess.run(["pgrep", "-f", str(shell.work.parent)], capture_output=True, text=True).stdout
    assert not left
