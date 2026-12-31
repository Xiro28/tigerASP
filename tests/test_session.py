"""The attempts (session.py): each a process killed when its minutes are up, the encoding it leaves, its strategy, and the
next attempt, which reads the folder."""

import subprocess
import time

import pytest

import session
from agent import Agent
from tests.test_agent import ANALYSIS, RIGHT, WRONG, FakeLLM, answer, call, events, folder  # noqa: F401

SLOW = "{p(1..40)}. n(S) :- S = #sum{X*X,X : p(X)}. :- n(S), S != 11071. q(X,Y,Z,W) :- X=1..400, Y=1..400, Z=1..400, W=1..400."  # its grounding does not end


class Steps(FakeLLM):
    """It plans, then does what then says: hang, clingo (runs a right program, then hangs), ground (a run that does not end), solve."""

    then = "solve"

    def agent(self, messages, fields):
        if "plan" in fields:
            again = {"start": self.start} if "start" in fields else {}
            return answer("PLAN", plan=ANALYSIS, **again)
        if "Step ANALYZE" in messages[-1]["content"]:
            return call("cat", "PLAN", path="problem.md")
        if self.then == "solve" or "cause" in fields:
            return answer(strategy="follow the edges", code=self.codes[0]) if "code" in fields else super().agent(messages, fields)
        if self.then == "clingo" and self.calls < 4:
            return call("clingo", "WRITE", code=self.codes[0], instance="")
        if self.then == "ground":
            return call("clingo", "WRITE", code=SLOW, instance="")
        time.sleep(600)

    start = "best"


def steps(then, code=RIGHT, start="best"):
    llm = Steps([code])
    llm.then, llm.start = then, start
    return llm


def states(folder):  # noqa: F811
    return [e["state"] for e in events(folder, "state")]


def test_an_attempt_that_is_right_ends_the_attempts_and_leaves_its_strategy(folder):  # noqa: F811
    llm = steps("solve")
    found = session.attempts(folder, "solve", llm, minutes=2, n=3)
    assert found["status"] == "correct" and found["attempts"] == 1 and found["strategy"] == "strategies/strategy_1.md"
    text = (folder.path / found["strategy"]).read_text()
    assert "follow the edges" in text and ANALYSIS in text and "right on the instances" in text
    assert llm.calls > 0 and llm.usage and not (folder.path / "running.json").exists()  # its usage came back


def test_a_session_is_killed_at_its_time_and_every_attempt_has_it(folder):  # noqa: F811
    start = time.time()
    found = session.attempts(folder, "solve", steps("hang"), minutes=0.1, n=2)
    assert 12 <= time.time() - start < 40
    assert found == {"encoding": None, "status": "none", "attempts": 2, "strategy": "strategies/strategy_2.md", "report": "no encoding"}
    text = (folder.path / "strategies/strategy_1.md").read_text()
    assert "its time was up" in text and "no encoding was written" in text and ANALYSIS in text
    assert not (folder.path / "running.json").exists() and sum("is killed" in e["text"] for e in events(folder, "decision")) == 2


def group(pid: int) -> list[str]:
    """The processes of a session: itself and the clingo it runs."""
    listed = subprocess.run(["ps", "-eo", "pgid,stat,args"], capture_output=True, text=True).stdout.splitlines()
    return [line for line in listed if line.split()[0] == str(pid) and not line.split()[1].startswith("Z")]


def test_the_clingo_of_a_killed_session_is_killed_too(folder, monkeypatch):  # noqa: F811
    real, seen = session.kill, []
    monkeypatch.setattr(session, "kill", lambda child: (seen.append((child.pid, group(child.pid))), real(child)))
    session.attempts(folder, "solve", steps("ground"), minutes=0.15)
    pid, before = seen[0]
    assert sum("spawn_main" in line for line in before) >= 2, before  # the session and its clingo
    until = time.time() + 20  # killed at once, but the system takes a moment to free its memory
    while group(pid) and time.time() < until:
        time.sleep(0.2)
    assert not group(pid)


def test_the_best_program_run_with_clingo_is_the_encoding_when_none_was_written(folder):  # noqa: F811
    agent = Agent(folder, FakeLLM())
    agent.close({WRONG: {"i1": False}, RIGHT: {"i1": True}})
    assert folder.encodings() == [1] and folder.encoding(1).strip() == RIGHT and folder.run(1)["status"] == "correct"


def test_what_a_killed_session_left_undone_is_done(folder):  # noqa: F811
    folder.add_encoding(WRONG, {"phase": "direct", "state": "WRITE", "strategy": "the start only"})  # killed before its run
    Agent(folder, FakeLLM()).close({WRONG: {"i1": False}})
    assert folder.encodings() == [1] and folder.run(1)["status"] == "wrong" and folder.kept() == 1
    assert [f["encoding"] for f in folder.failures()] == [1]


@pytest.mark.parametrize("start, state", [("best", "DIAGNOSE"), ("new", "WRITE")])
def test_a_new_attempt_reads_the_folder_and_its_plan_says_where_to_start(folder, start, state):  # noqa: F811
    folder.add_encoding(WRONG, {"phase": "direct", "state": "WRITE", "strategy": "the start only"})
    Agent(folder, FakeLLM()).close({})
    folder.add_strategy("- end: its time was up")
    folder.write("notes/direct.md", "the old plan")
    llm = steps("solve", start=start)
    agent = Agent(folder, llm)
    assert agent.solve() == 2 and folder.run(2)["status"] == "correct"
    assert states(folder)[:3] == ["ANALYZE", "PLAN", state]
    first = next(t for t in llm.asked if "Step ANALYZE" in t)
    assert "Earlier attempts worked in this folder" in first and "strategies/strategy_1.md" in first and "the old plan" not in first
    assert "## Approach" in "".join(llm.asked) and agent.plan("direct") == ANALYSIS


def test_the_first_attempt_is_asked_nothing_of_earlier_ones(folder):  # noqa: F811
    llm = steps("solve")
    Agent(folder, llm).solve()
    asked = "".join(llm.asked)
    assert "Earlier attempts" not in asked and "## Approach" not in asked and '"start"' not in asked and "{" + "plan_again" not in asked


def test_a_stop_kills_the_session(folder):  # noqa: F811
    def heard():
        raise KeyboardInterrupt
    with pytest.raises(KeyboardInterrupt):
        session.attempts(folder, "solve", steps("hang"), minutes=1, heard=heard)
    assert not (folder.path / "running.json").exists() and "stopped" in events(folder, "end")[-1]["text"]


class Failing(FakeLLM):
    def chat(self, *args, **kwargs):
        raise RuntimeError("the server is gone")


def test_a_session_that_fails_says_why(folder):  # noqa: F811
    with pytest.raises(RuntimeError, match="the server is gone"):
        session.attempts(folder, "solve", Failing(), minutes=1, n=2)
    assert folder.strategies() == 0
