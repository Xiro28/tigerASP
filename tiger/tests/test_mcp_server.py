"""tiger as an MCP server (tiger/mcp_server.py): its tools, called as an MCP client calls them."""

import asyncio

import yaml

from tiger import mcp_server
from tiger.node import Node, init


def problem(tmp_path) -> Node:
    n = init(tmp_path / "n", "N", ["p/1"], ["a/1"])
    (n.path / "examples" / "e.in.lp").write_text("p(1). p(2).\n")
    (n.path / "examples" / "e.expect.yaml").write_text(yaml.safe_dump({"all": ["a(1). a(2)."]}))
    return n


def call(n: Node, tool: str, **arguments) -> str:
    server = mcp_server.server(n.path)
    result = asyncio.run(server.call_tool(tool, arguments))
    content = result[0] if isinstance(result, tuple) else result.content
    return "\n".join(getattr(c, "text", str(c)) for c in content)


def test_the_tools(tmp_path):
    server = mcp_server.server(problem(tmp_path).path)
    names = {t.name for t in asyncio.run(server.list_tools())}
    assert names == {"write_solution", "edit_solution", "run", "judge", "find_templates", "template", "skill"}


def test_writing_and_editing_answer_with_the_results(tmp_path):
    n = problem(tmp_path)
    said = call(n, "write_solution", program="a(X) :- p(X), X > 1.")
    assert "0 of 1 examples pass" in said and (n.path / "solution.lp").read_text() == "a(X) :- p(X), X > 1.\n"
    said = call(n, "edit_solution", old_text=", X > 1", new_text="")
    assert "all 1 examples pass" in said
    assert "examples pass" in call(n, "edit_solution", oldString="p(X)", newString="p(X), X > 0")  # Kilo's names for them
    tool = next(t for t in asyncio.run(mcp_server.server(n.path).list_tools()) if t.name == "edit_solution")
    assert set(tool.input_schema["properties"]) == {"old_text", "new_text"} == set(tool.input_schema["required"])
    assert "occurs 0 times" in call(n, "edit_solution", old_text="nothing like this", new_text="x")
    assert call(n, "judge").startswith("e: pass in ")


HARD = """{ in(X,H) : h(H) } = 1 :- x(X).
:- in(X,H), in(Y,H), X < Y.
x(1..12). h(1..11).
"""  # a pigeonhole: clingo does not end


def test_an_edit_does_not_wait_for_a_slow_program(tmp_path, monkeypatch):
    """The whole answer has results.SECONDS, whatever the limit of an example; judge keeps the example's own."""
    import time
    from tiger import checks, results
    monkeypatch.setattr(results, "SECONDS", 2.0)
    monkeypatch.setattr(checks, "QUICK_DIAGNOSIS", 1.0)
    n = problem(tmp_path)
    (n.path / "examples" / "e.expect.yaml").write_text(yaml.safe_dump({"all": ["a(1). a(2)."], "timeout": 60}))
    began = time.monotonic()
    said = call(n, "write_solution", program="a(X) :- p(X).\n" + HARD)
    assert "0 of 1 examples pass" in said and "timeout" in said
    assert time.monotonic() - began < 15


def test_a_program_that_passes_is_taken_as_it_is(tmp_path):
    """No constraint is taken out to see whether the examples notice: a program that passes gets that answer, no more."""
    said = call(problem(tmp_path), "write_solution", program="a(X) :- p(X).\n:- a(9).\n:- a(8).\n")
    assert "all 1 examples pass" in said and "a(9)" not in said


def test_an_unfinished_diagnosis_says_nothing(tmp_path):
    """Out of time is not impossible: without the time to tell, no reason is given."""
    from tiger import checks
    n = problem(tmp_path)
    run = checks._Run(n, "a(X) :- p(X).\n:- a(1).\n" + HARD, "p(1).", 1.0, solved=False, quick=1.0)
    assert run.why_not(["a(1)"]) == []


def test_run_with_and_without_the_solution(tmp_path):
    n = problem(tmp_path)
    call(n, "write_solution", program="a(X) :- p(X).")
    assert "a(1)" in call(n, "run", input="e", show="a")
    alone = call(n, "run", input="p(7).", rules="b(X) :- p(X).", solution_too=False)
    assert "b(7)" in alone and "a(" not in alone


def test_skills_name_the_mcp_tools(tmp_path):
    text = call(problem(tmp_path), "skill", name="debugging")
    assert "`run`" in text and "tiger run" not in text and "draft" not in text


def test_kilo_is_asked_again_when_it_stops_early(tmp_path):
    import json
    from tiger import bench
    n = problem(tmp_path)
    log = tmp_path / "kilo.jsonl"
    finish = lambda reason: json.dumps({"type": "step_finish", "sessionID": "ses_1", "part": {"reason": reason}})
    log.write_text(finish("length") + "\n")
    assert bench.kilo_session(log) == "ses_1"
    assert bench.kilo_nudge(log, n, tmp_path) == bench.KILO_CUT  # an answer cut at max_tokens
    log.write_text(finish("stop") + "\n")
    assert "not written yet" in bench.kilo_nudge(log, n, tmp_path)
    n.write_solution("a(1).\n")
    assert "1 of 1 examples fail" in bench.kilo_nudge(log, n, tmp_path)
    n.write_solution("a(X) :- p(X).\n")
    assert bench.kilo_nudge(log, n, tmp_path) == ""  # done


def test_bare_kilo_has_its_own_tools_and_clingo(tmp_path):
    from types import SimpleNamespace
    from tiger import bench
    settings = SimpleNamespace(url="http://server:11434", model="m", num_ctx=8192)
    tied, bare = (bench.kilo_config(settings, tmp_path, 1000, b) for b in (False, True))
    assert "mcp" in tied and tied["permission"]["edit"] == {"*": "deny", "scratch/*": "allow", "*/scratch/*": "allow"}
    assert "mcp" not in bare and bare["permission"]["edit"] == "allow"
    assert bare["permission"]["bash"]["clingo *"] == "allow" and bare["permission"]["bash"]["*"] == "deny"
    assert not any("tiger" in c for c in bare["permission"]["bash"])
    assert tied["permission"]["bash"] == bare["permission"]["bash"]  # the same shell, and it says that clingo is there
    assert "command -v *" in tied["permission"]["bash"]


def test_an_mcp_session_is_kept(tmp_path):
    """Each solution.lp written is an attempt (its tool as action, the client as model); every call and its answer go in
    a file, made at the first call."""
    import json
    from mcp import Client
    from mcp.types import Implementation
    from tiger import attempts
    from tiger.node import CONVERSATIONS
    n = problem(tmp_path)
    server = mcp_server.server(n.path)
    assert not (n.path / CONVERSATIONS).exists()

    async def session():
        async with Client(server, client_info=Implementation(name="kilo", version="7.10.0")) as client:
            await client.call_tool("write_solution", {"program": "a(X) :- p(X), X > 1."})
            await client.call_tool("run", {"input": "e", "show": "a"})
            await client.call_tool("edit_solution", {"old_text": ", X > 1", "new_text": ""})
    asyncio.run(session())
    made = attempts.all_of(n)
    assert [a.info["action"] for a in made] == ["write_solution", "edit_solution"]
    assert [a.info["passed"] for a in made] == [0, 1] and made[0].info["model"] == "kilo 7.10.0"
    [log] = (n.path / CONVERSATIONS).glob("mcp-*.jsonl")
    assert made[1].info["conversation"] == log.name
    calls = [json.loads(line) for line in log.read_text().splitlines()]
    assert [c["tool"] for c in calls] == ["write_solution", "run", "edit_solution"] and calls[0]["client"] == "kilo 7.10.0"
    assert "0 of 1 examples pass" in calls[0]["answer"] and "all 1 examples pass" in calls[2]["answer"]


PARALLEL_CALLS = """
import asyncio, sys
from pathlib import Path
from tiger import mcp_server
from tiger.node import init
n = init(Path(sys.argv[1]) / "n", "N", ["p/1"], ["a/1"])
if sys.argv[2] == "warm":
    mcp_server.warm()
server = mcp_server.server(n.path)
calls = [server.call_tool("find_templates", {"query": "nodes reachable from a start"}) for _ in range(3)] + \\
    [server.call_tool("template", {"name": "@dumbo/transitive closure"}) for _ in range(3)]
async def all_of():
    return await asyncio.gather(*calls, return_exceptions=True)
print(sum(isinstance(r, Exception) for r in asyncio.run(all_of())))
"""


def test_template_calls_at_once_in_a_fresh_cache(tmp_path):
    """Several template calls at once, as an agent sends them, in a fresh dumbo-asp cache (Kilo's is one per session):
    none fails once the server has loaded the templates before its first call (tiger mcp does)."""
    import os
    import subprocess
    import sys
    env = {k: v for k, v in os.environ.items() if not k.startswith("DUMBO_ASP_")} | {
        "XDG_CACHE_HOME": str(tmp_path / "cache"), "TIGER_EMBED_MODEL": "off"}
    done = subprocess.run([sys.executable, "-c", PARALLEL_CALLS, str(tmp_path), "warm"], capture_output=True,
                          text=True, env=env)
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == "0", done.stdout
