"""tiger as an MCP server (tiger/mcp_server.py): its tools, called as an MCP client calls them."""

import asyncio

import yaml

from tiger import claude_code, mcp_server
from tiger.node import Node, init


def problem(tmp_path) -> Node:
    n = init(tmp_path / "n", "N", ["p/1"], ["a/1"])
    (n.path / "examples" / "e.in.lp").write_text("p(1). p(2).\n")
    (n.path / "examples" / "e.expect.yaml").write_text(yaml.safe_dump({"all": ["a(1). a(2)."]}))
    return n


def call(n: Node, tool: str, **arguments) -> str:
    server = mcp_server.server(n.path)
    result = asyncio.run(server.call_tool(tool, arguments))
    content = result[0] if isinstance(result, tuple) else result
    return "\n".join(getattr(c, "text", str(c)) for c in content)


def test_the_tools(tmp_path):
    server = mcp_server.server(problem(tmp_path).path)
    names = {t.name for t in asyncio.run(server.list_tools())}
    assert names == {"write_solution", "edit_solution", "check", "run", "find_templates", "template", "skill"}


def test_writing_and_editing_answer_with_the_results(tmp_path):
    n = problem(tmp_path)
    said = call(n, "write_solution", program="a(X) :- p(X), X > 1.")
    assert "0 of 1 examples pass" in said and (n.path / "solution.lp").read_text() == "a(X) :- p(X), X > 1.\n"
    said = call(n, "edit_solution", old_text=", X > 1", new_text="")
    assert "all 1 examples pass" in said
    assert "occurs 0 times" in call(n, "edit_solution", old_text="nothing like this", new_text="x")
    assert "all 1 examples pass" in call(n, "check")


def test_run_with_and_without_the_solution(tmp_path):
    n = problem(tmp_path)
    call(n, "write_solution", program="a(X) :- p(X).")
    assert "a(1)" in call(n, "run", input="e", show="a")
    alone = call(n, "run", input="p(7).", rules="b(X) :- p(X).", solution_too=False)
    assert "b(7)" in alone and "a(" not in alone


def test_skills_name_the_mcp_tools(tmp_path):
    text = call(problem(tmp_path), "skill", name="debugging")
    assert "`run`" in text and "tiger run" not in text and "the draft" not in text


def test_the_guide_for_an_agent_with_mcp_tools():
    text = claude_code.guide(None, "mcp")
    assert "write_solution" in text and "tiger run" not in text and "scratch/" not in text
    assert "tiger run" in claude_code.guide(None)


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


def test_bare_kilo_has_its_own_tools_and_the_shell_of_bare_claude_code(tmp_path):
    from types import SimpleNamespace
    from tiger import bench
    settings = SimpleNamespace(url="http://server:11434", model="m", num_ctx=8192)
    tied, bare = (bench.kilo_config(settings, tmp_path, 1000, b) for b in (False, True))
    assert "mcp" in tied and tied["permission"]["edit"] == "deny"
    assert "mcp" not in bare and bare["permission"]["edit"] == "allow"
    assert bare["permission"]["bash"]["tiger check *"] == "allow" and bare["permission"]["bash"]["*"] == "deny"
