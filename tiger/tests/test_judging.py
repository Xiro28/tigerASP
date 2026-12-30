"""judge in the background, on solution.lp and on drafts (tiger/judging.py), and what comes late."""
import asyncio
import os
import subprocess
import time

import pytest
import yaml

from tiger import judging, mcp_server, submit
from tiger.node import init

HOLD = """{ in(X,H) : h(H) } = 1 :- x(X).
:- in(X,H), in(Y,H), X < Y.
x(1..13). h(1..12).
"""  # a pigeonhole: clingo does not end


@pytest.fixture
def n(tmp_path):
    n = init(tmp_path / "n", "N", ["p/1"], ["a/1"])
    for name, facts, atoms in (("quick", "p(1).", "a(1)."), ("slow", "p(2). slow.", "a(2).")):
        (n.path / "examples" / f"{name}.in.lp").write_text(facts)
        (n.path / "examples" / f"{name}.expect.yaml").write_text(yaml.safe_dump({"all": [atoms], "timeout": 9}))
    (n.path / "scratch").mkdir()
    return n


@pytest.fixture
def call(n):
    server = mcp_server.server(n.path)

    def call(tool, **arguments) -> str:
        result = asyncio.run(server.call_tool(tool, arguments))
        return "\n".join(c.text for c in (result[0] if isinstance(result, tuple) else result.content))
    return call


SLOW = "a(X) :- p(X).\n" + HOLD.replace("x(1..13).", "x(1..13) :- slow.")


def test_a_late_verdict_comes_with_the_next_answers(n, call, monkeypatch):
    monkeypatch.setattr(judging, "WAIT", 4.0)
    n.write_solution(SLOW)
    began = time.monotonic()
    said = call("judge")
    assert time.monotonic() - began < 8 and "quick: pass in" in said and "slow: no verdict yet, after 4s" in said
    assert "Late result" not in call("skill", name="debugging")
    deadline = time.monotonic() + 30
    while "Late result" not in (said := call("skill", name="debugging")) and time.monotonic() < deadline:
        time.sleep(0.5)
    assert "Late result of judge (solution.lp on the examples):\nslow: timeout in" in said and "quick" not in said.split("Late")[1]
    assert "Late result" not in call("skill", name="debugging")  # told once


def test_a_change_of_the_program_ends_its_judging_and_not_a_drafts(n, call, monkeypatch):
    monkeypatch.setattr(judging, "WAIT", 3.0)
    began = []

    class Kept(judging.Judging):
        def __init__(self, *given):
            super().__init__(*given)
            began.append(self)
    monkeypatch.setattr(judging, "Judging", Kept)
    n.write_solution(SLOW)
    (n.path / "scratch" / "draft.lp").write_text(SLOW + "% a draft\n")
    call("judge", input="slow")
    call("judge", input="slow", program="scratch/draft.lp")
    said = call("write_solution", program="a(X) :- p(X).")
    assert "all 2 examples pass" in said
    assert "The judging of solution.lp on slow stopped before a verdict on slow: the program changed." in said
    solution, draft = began
    assert not subprocess.run(["pgrep", "-g", str(solution.process.pid)], capture_output=True, text=True).stdout.strip()
    assert not draft.stopped
    draft.stop("the test ends")


def test_a_draft_is_judged_and_solution_is_not_touched(n, call):
    n.write_solution("a(X) :- p(X), X > 1.\n")
    (n.path / "scratch" / "draft.lp").write_text("a(X) :- p(X).")
    said = call("judge", program="scratch/draft.lp")
    assert "quick: pass in" in said and "slow: pass in" in said
    assert "quick: fail in" in call("judge") and "X > 1" in (n.path / "solution.lp").read_text()
    assert "Nothing" in call("judge", program="scratch/none.lp") or "no file" in call("judge", program="scratch/none.lp")
    assert "no file" in call("judge", program="../../etc/passwd")
    assert "There is no example" in call("judge", input="nope")


def test_a_draft_may_apply_templates(n, call):
    (n.path / "scratch" / "draft.lp").write_text(
        '__apply_template__("@dumbo/guess total function", (domain, p), (codomain, c), (function, at)).\nc(1).\na(X) :- at(X,_).\n')
    assert "quick: pass in" in call("judge", program="scratch/draft.lp")


def test_the_late_verdicts_of_submit(n, call, tmp_path, monkeypatch):
    held = init(tmp_path / "judged", "N", ["p/1"], ["a/1"])
    (held.path / "holdout").mkdir()
    for name, facts, atoms in (("h1", "p(1).", "a(1)."), ("h2", "p(7331). slow.", "a(7331).")):
        (held.path / "holdout" / f"{name}.in.lp").write_text(facts)
        (held.path / "holdout" / f"{name}.expect.yaml").write_text(f"all: ['{atoms}']\n")
    monkeypatch.setattr(submit.Submit, "WAIT", 4)
    monkeypatch.setattr(submit.Submit, "SECONDS", 8)
    from tiger import checks
    service = submit.Service(held, tmp_path / "log.jsonl")
    monkeypatch.setenv(submit.Submit.ENV, service.address)
    n.write_solution(SLOW)
    server = mcp_server.server(n.path)
    said = str(asyncio.run(server.call_tool("submit", {})))
    assert "instance 2: no verdict yet" in said and "Late result" not in said
    service.current.found.append({"instance": 2, "status": checks.TIMEOUT, "ok": False, "seconds": 8, "said": "no answer"})
    said = str(asyncio.run(server.call_tool("skill", {"name": "debugging"})))
    assert "Late result of submit:" in said and "instance 2: timeout" in said and "7331" not in said
    assert "Late result" not in str(asyncio.run(server.call_tool("skill", {"name": "debugging"})))
    service.stop()


def test_the_judging_ends_with_the_server(n):
    program = ("import sys, time; from pathlib import Path; from tiger import judging; judging.WAIT = 3\n"
               "j = judging.Judging(Path(sys.argv[1]), sys.argv[2], 'slow', ['slow'], 'x', False); print(j.process.pid, flush=True)\n"
               "time.sleep(3)")
    import sys
    pid = subprocess.run([sys.executable, "-c", program, str(n.path), SLOW], capture_output=True, text=True, timeout=30).stdout.strip()
    for _ in range(20):
        if not (left := subprocess.run(["pgrep", "-g", pid], capture_output=True, text=True).stdout.strip()):
            break
        time.sleep(0.5)
    assert pid and not left and os.getpid()
