"""Claude Code as tiger's model (tiger/claude_backend.py), without Claude Code: a fake claude command."""
import asyncio
import json
import stat
import sys

from tiger import claude_backend
from tiger.llm import Conversation, Settings, client


class Bench:
    only = None
    ended = ""

    def offered(self, only):
        schema = {"type": "object", "properties": {"program": {"type": "string"}}}
        return [{"function": {"name": "write", "description": "write it", "parameters": schema}},
                {"function": {"name": "elsewhere", "description": "not tiger's", "parameters": schema}}]

    async def acall(self, name, arguments):
        return f"{name}: {arguments}"


def test_the_provider_makes_a_claude_code_client(monkeypatch):
    monkeypatch.setenv("TIGER_PROVIDER", "claude-code")
    monkeypatch.setenv("TIGER_CLAUDE_MODEL", "sonnet")
    settings = Settings.from_env()
    assert settings.model == "sonnet" and settings.num_ctx == 0  # Claude Code compacts on its own
    assert isinstance(client(settings), claude_backend.ClaudeCodeClient)


def test_the_workbench_is_served_over_mcp():
    from mcp.client.session import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    async def go():
        async with claude_backend.serving(Bench()) as url:
            async with streamable_http_client(url) as streams:
                async with ClientSession(streams[0], streams[1]) as s:
                    await s.initialize()
                    names = [t.name for t in (await s.list_tools()).tools]
                    said = (await s.call_tool("write", {"program": "a."})).content[0].text
        return names, said
    names, said = asyncio.run(go())
    assert names == ["write"] and said == "write: {'program': 'a.'}"


def fake_claude(tmp_path, events: list[dict]):
    script = tmp_path / "claude"
    lines = "\n".join(json.dumps(e) for e in events)
    script.write_text(f"#!{sys.executable}\nimport sys\nsys.stdout.write({lines!r} + '\\n')\n")
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return script


def test_a_turn_reads_the_stream(tmp_path, monkeypatch):
    monkeypatch.setenv("TIGER_CLAUDE", str(fake_claude(tmp_path, [
        {"type": "system", "subtype": "init", "session_id": "s1"},
        {"type": "assistant", "message": {"id": "m1", "usage": {"input_tokens": 10, "output_tokens": 3},
                                          "content": [{"type": "tool_use", "id": "t1", "name": "mcp__tiger__check",
                                                       "input": {}}]}},
        {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t1"}]}},
        {"type": "assistant", "message": {"id": "m2", "usage": {"output_tokens": 2},
                                          "content": [{"type": "text", "text": "All pass."}]}},
        {"type": "result", "subtype": "success", "result": "All pass.", "session_id": "s1"}])))
    llm = claude_backend.ClaudeCodeClient(Settings(model="claude-code", url="", provider="claude-code"))
    conversation = Conversation(system="the system prompt")
    turn = asyncio.run(llm.turn(None, conversation, "Solve it.", Bench()))
    assert [c.tool_name for c in turn.calls] == ["check"] and not turn.text_only
    assert conversation.claude_session == "s1" and len(conversation.calls) == 2
    monkeypatch.setenv("TIGER_CLAUDE", str(fake_claude(tmp_path, [
        {"type": "assistant", "message": {"id": "m1", "content": [{"type": "text", "text": "All pass."}]}},
        {"type": "result", "subtype": "success", "result": "All pass."}])))
    no_tools = asyncio.run(llm.turn(None, Conversation(system="s"), "Summarize.", None))
    assert no_tools.text_only and no_tools.response.parts[-1].content == "All pass."


def test_an_error_of_claude_code_is_an_llm_error(tmp_path, monkeypatch):
    import pytest
    from tiger.llm import LLMError
    monkeypatch.setenv("TIGER_CLAUDE", str(fake_claude(tmp_path, [
        {"type": "result", "subtype": "success", "is_error": True, "result": "Not logged in"}])))
    llm = claude_backend.ClaudeCodeClient(Settings(model="claude-code", url="", provider="claude-code"))
    with pytest.raises(LLMError, match="Not logged in"):
        asyncio.run(llm.turn(None, Conversation(system="s"), "hi", None))


def test_claude_code_gets_the_anthropic_base_of_an_openai_url():
    from tiger.bench import anthropic_base
    assert anthropic_base("http://localhost:18080/v1") == "http://localhost:18080"
    assert anthropic_base("http://localhost:11434") == "http://localhost:11434"
