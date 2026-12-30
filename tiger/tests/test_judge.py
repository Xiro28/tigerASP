"""The tool judge: solution.lp on the agent's own facts and on the examples."""

from types import SimpleNamespace

import yaml

from tiger import bench, judging, running
from tiger.node import Node, init
from tiger.tests.test_mcp_server import call as call_of

JUDGE = """import sys
if '--facts' in sys.argv and 'odd' in open(sys.argv[-1]).read():
    print('odd input'); sys.exit(2)
atoms = sys.stdin.read().split()
sys.exit(0 if 'color(1,r)' in atoms else print('1 is not red') or 1)
"""


def caller(n: Node):
    return lambda tool, **arguments: call_of(n, tool, **arguments)


def colouring(tmp_path) -> Node:
    n = init(tmp_path / "col", "Colouring", ["node/1", "edge/2", "col/1"], ["color/2"])
    (n.path / "examples" / "tri.in.lp").write_text("node(1..3). edge(1,2). edge(2,3). edge(1,3). col(r). col(g). "
                                                   "col(b).\n")
    (n.path / "examples" / "tri.expect.yaml").write_text(yaml.safe_dump({"models": 6, "contains": [
        "color(1,r). color(2,g). color(3,b)."]}))
    return n


def judged(tmp_path, program: str) -> Node:
    n = colouring(tmp_path)
    (n.path / "judge.py").write_text(JUDGE)
    (n.path / "examples" / "j.in.lp").write_text("node(1). col(r).\n")
    (n.path / "examples" / "j.expect.yaml").write_text(yaml.safe_dump({"judge": "judge.py"}))
    (n.path / "solution.lp").write_text(program)
    return n


def test_judge_facts_of_the_agents_own(tmp_path):
    n = judged(tmp_path, "color(X,C) :- node(X), C = #min { D : col(D) }.\n")
    call = caller(n)
    said = call("judge", input="node(1). col(r).")
    assert said.startswith("your facts: pass in ") and "the judge accepts the answer set" in said
    said = call("judge", input="node(1). col(g). col(r).")
    assert said.startswith("your facts: fail in ") and "1 is not red" in said
    said = call("judge", input="node(1). col(odd).")
    assert "no verdict" in said and "cannot judge these facts: odd input" in said
    assert "not a set of facts" in call("judge", input="node(X) :- .")
    assert "There is no example 'k'" in call("judge", input="k")


def test_the_judge_reads_ground_facts(tmp_path):  # an interval of the agent's facts is written out
    n = judged(tmp_path, "color(X,r) :- node(X).\n")
    (n.path / "judge.py").write_text("import sys\nsys.exit(2 if '..' in open(sys.argv[-1]).read() else 0)\n")
    assert caller(n)("judge", input="node(1..3). col(r).").startswith("your facts: pass in ")


def test_the_judge_says_when_the_best_is_not_known(tmp_path):
    n = judged(tmp_path, "color(X,r) :- node(X).\n")
    call = caller(n)
    said = "valid; whether it is the best is not known"
    assert said not in call("judge", input="node(1). col(r).")
    (n.path / ".judge" / "instances").mkdir(parents=True)
    (n.path / ".judge" / "instances" / "j.best").write_text("cost: 1\n")
    assert said in call("judge", input="node(1). col(r).")


def test_judge_the_examples(tmp_path):
    call = caller(judged(tmp_path, "color(X,r) :- node(X).\n"))
    assert call("judge", input="j").startswith("j: pass in ")
    lines = call("judge").splitlines()
    assert len(lines) == 2 and lines[0].startswith("j: pass") and lines[1].startswith("tri: fail")


def test_judge_when_there_is_nothing_to_judge(tmp_path, monkeypatch):
    n = judged(tmp_path, ":- node(1).\n")
    call = caller(n)
    assert "no verdict" in call("judge", input="node(1). col(r).")  # no answer set
    (n.path / "solution.lp").write_text("p(1..13). h(1..12). { a(X,Y) : h(Y) } = 1 :- p(X). :- a(X,Y), a(Z,Y), X < Z.\n")
    monkeypatch.setattr(judging, "WAIT", 1)  # the answer; the judging has a process of its own
    assert "no verdict yet" in call("judge", input="node(1). col(r).")
    monkeypatch.setattr(running, "JUDGE_RUN_TIMEOUT", 1)
    told = []
    running.judge_each(n, n.solution, "node(1). col(r).", lambda *verdict: told.append(verdict))
    assert [name for name, _ in told] == [running.OWN] and "timeout" in told[0][1]
    (n.path / "solution.lp").write_text("")
    assert "Nothing to judge" in call("judge")
    (n.path / "solution.lp").write_text("color(X,r) :- node(X).\n")
    (n.path / "examples" / "j.expect.yaml").unlink()
    assert "has no judge" in call("judge", input="node(1). col(r).")


def test_kilo_waits_for_a_long_call(tmp_path):  # its own limit, 60 s, lost the results of slow checks
    settings = SimpleNamespace(url="http://server:11434", model="m", num_ctx=8192)
    assert bench.kilo_config(settings, tmp_path, 1000)["mcp"]["tiger"]["timeout"] == 600_000


def test_a_file_of_the_agents_own(tmp_path, monkeypatch):
    n = judged(tmp_path, "color(X,r) :- node(X).\n")
    call, own = caller(n), tmp_path / "tmp" / "kilo"
    own.mkdir(parents=True)
    monkeypatch.setenv("TMPDIR", str(tmp_path / "tmp"))
    (own / "big.lp").write_text("node(1..30). col(r).\n")
    (n.path / "mine.lp").write_text("node(1). col(r).\n")
    (tmp_path / "secret.lp").write_text("node(7). col(r).\n")
    for given in ("big.lp", str(own / "big.lp"), "mine.lp"):
        assert call("judge", input=given).startswith("your facts: pass in "), given
    assert "color(30,r)" in call("run", input=str(own / "big.lp"), show="color")
    assert call("judge", input="examples/j.in.lp").startswith("j: pass in ")
    for given in ("../secret.lp", str(tmp_path / "secret.lp"), "none.lp"):
        assert "there is no file" in call("judge", input=given) and "there is no file" in call("run", input=given)
