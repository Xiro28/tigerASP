"""Claude Code as tiger's model (TIGER_PROVIDER=claude-code): tiger keeps its loop (sessions, rounds, subproblems,
delegation, deadlines, checks) and each turn of a session is a run of `claude -p`, on Claude Code's own login and
models, not on an API key.

A turn of a session with tools is a Claude Code run that has tiger's tools and no others: the tiger process serves
the session's workbench over MCP (streamable HTTP on 127.0.0.1, a server per turn; the tools offered are those the
workbench offers at each request), and Claude Code calls them until it answers without one, or tiger stops it (the
session ended with done or ask, the steps of a turn, the deadline). The next turn goes on with the same Claude Code
session (--resume). A turn with no tools (a review, a summary, an answer of auto mode) is a run with no tools at all.

Claude Code runs with tiger's prompt as its whole system prompt (--system-prompt), no built-in tools (--tools ""), no
MCP server but tiger's (--strict-mcp-config), no settings of the user or of a project (--setting-sources), in a
folder of its own outside the repository; it compacts its context itself (tiger does not: num_ctx 0).

    TIGER_PROVIDER=claude-code      this backend
    TIGER_CLAUDE_MODEL              the model Claude Code takes (opus, sonnet, haiku, a full name); default: its own
    TIGER_CLAUDE                    the claude command (default: claude on the PATH, else ~/.local/bin/claude)
    TIGER_CLAUDE_STEPS              tool-calling steps of one turn, at most (default 40)
    TIGER_CLAUDE_EFFORT             Claude Code's effort level (low, medium, high, ...), when given
"""

import asyncio
import contextlib
import json
import os
import shutil
import socket
import tempfile
import time
import uuid
from functools import cached_property
from pathlib import Path

from pydantic_ai.messages import (ModelRequest, ModelResponse, TextPart, ThinkingPart, ToolCallPart,
                                  UserPromptPart)

from tiger.llm import Client, Conversation, LLMError, Progress, TimeUp, Turn

PROVIDER = "claude-code"
PREFIX = "mcp__tiger__"  # Claude Code's name of an MCP tool: mcp__<server>__<tool>
STEPS = int(os.environ.get("TIGER_CLAUDE_STEPS") or 40)
TOOL_TIMEOUT_MS = 6 * 3600 * 1000  # a tool may run a session on a subproblem: hours, not Claude Code's default
AFTER_END = 20.0  # seconds Claude Code has to say its last words after done or ask, before it is stopped
TOOLS_NOTE = ("\n\nThe tools named above are tiger's, as mcp__tiger__<name> (mcp__tiger__write, mcp__tiger__check, "
              "...); there are no others: no shell, no file tools.")


def command() -> str:
    found = os.environ.get("TIGER_CLAUDE") or shutil.which("claude")
    if not found and (home := Path.home() / ".local" / "bin" / "claude").exists():
        found = str(home)
    if not found:
        raise LLMError("no claude command: install Claude Code, or set TIGER_CLAUDE")
    return found


def environment() -> dict[str, str]:
    """Claude Code on its own login: no Anthropic settings of tiger's environment (a server or a key in .env would
    send it elsewhere)."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("ANTHROPIC_")}
    env |= {"MCP_TOOL_TIMEOUT": str(TOOL_TIMEOUT_MS), "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
            "DISABLE_AUTOUPDATER": "1"}
    return env


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@contextlib.asynccontextmanager
async def serving(bench):
    """The tools of bench (a Workbench) as an MCP server on 127.0.0.1 for the time of the block: its URL."""
    import uvicorn
    from mcp import types
    from mcp.server.lowlevel import Server

    async def list_tools(ctx, params) -> types.ListToolsResult:
        from tiger.tools import TOOL_NAMES
        return types.ListToolsResult(tools=[
            types.Tool(name=d["function"]["name"], description=d["function"]["description"],
                       input_schema=d["function"]["parameters"])
            for d in bench.offered(bench.only) if d["function"]["name"] in TOOL_NAMES])

    async def call_tool(ctx, params) -> types.CallToolResult:
        text = await bench.acall(params.name, dict(params.arguments or {}))
        return types.CallToolResult(content=[types.TextContent(type="text", text=text)])

    server = Server("tiger", on_list_tools=list_tools, on_call_tool=call_tool)
    app = server.streamable_http_app(stateless_http=True, json_response=True)
    port = _free_port()
    web = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", lifespan="on"))
    task = asyncio.create_task(web.serve())
    for _ in range(200):
        if web.started or task.done():
            break
        await asyncio.sleep(0.05)
    if task.done():
        task.result()  # its error
    try:
        yield f"http://127.0.0.1:{port}/mcp"
    finally:
        web.should_exit = True
        with contextlib.suppress(Exception):
            await asyncio.wait_for(task, 5)


class ClaudeCodeClient(Client):
    """A Client whose turns are runs of Claude Code (see the module)."""

    @property
    def ollama(self) -> bool:
        return False

    @cached_property
    def model(self):
        """A stand-in for the Pydantic AI agent tiger makes: the turns never ask it."""
        from pydantic_ai.models.test import TestModel
        return TestModel()

    def check(self) -> str:
        try:
            command()
        except LLMError as e:
            return str(e)
        return ""

    def adopt_context(self) -> None:
        pass

    def _folder(self, conversation: Conversation) -> Path:
        """Claude Code's folder for a conversation, outside the repository (its CLAUDE.md files stay out): its
        sessions are kept by folder, so --resume needs the same one."""
        found = getattr(conversation, "claude_folder", None)
        if found is None or not Path(found).exists():
            found = tempfile.mkdtemp(prefix="tiger-claude-")
            conversation.claude_folder = found
        return Path(found)

    def _args(self, conversation: Conversation, text: str, mcp_url: str | None) -> list[str]:
        args = [command(), "-p", text, "--output-format", "stream-json", "--verbose", "--setting-sources", "project",
                "--permission-mode", "dontAsk", "--tools", "", "--strict-mcp-config"]
        if model := os.environ.get("TIGER_CLAUDE_MODEL", "").strip():
            args += ["--model", model]
        if effort := os.environ.get("TIGER_CLAUDE_EFFORT", "").strip():
            args += ["--effort", effort]
        if mcp_url:
            args += ["--mcp-config", json.dumps({"mcpServers": {"tiger": {"type": "http", "url": mcp_url}}}),
                     "--allowedTools", f"{PREFIX}*"]
        session = getattr(conversation, "claude_session", None)
        if session:
            args += ["--resume", session]
        else:
            conversation.claude_session = str(uuid.uuid4())
            args += ["--session-id", conversation.claude_session,
                     "--system-prompt", conversation.system + (TOOLS_NOTE if mcp_url else "")]
        return args

    async def turn(self, agent, conversation: Conversation, text: str | None, deps,
                   progress: Progress | None = None, answered=None) -> Turn:
        """One turn: text to Claude Code (the session's, resumed), which calls the tools of deps (a Workbench; None:
        no tools) until it answers without one. The conversation gets the text, the calls and the last answer."""
        text = text or "Go on."
        conversation.messages.append(ModelRequest(parts=[UserPromptPart(content=text)]))
        if deps is None:
            return await self._run(conversation, text, None, None, progress)
        async with serving(deps) as url:
            return await self._run(conversation, text, url, deps, progress)

    async def _run(self, conversation: Conversation, text: str, url: str | None, bench, progress) -> Turn:
        start = time.monotonic()
        process = await asyncio.create_subprocess_exec(
            *self._args(conversation, text, url), cwd=self._folder(conversation), env=environment(),
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
            limit=64 * 1024 * 1024)
        calls: list[ToolCallPart] = []
        said, thinking, notices = "", "", []
        steps, ended_at, result, why = 0, None, None, ""
        seen: set[str] = set()

        async def lines():
            while True:
                line = await process.stdout.readline()
                if not line:
                    return
                yield line.decode(errors="replace")

        try:
            async for line in lines():
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    if line.strip():
                        notices.append(line.strip()[:300])
                    continue
                kind = event.get("type")
                if kind == "system" and event.get("session_id"):
                    conversation.claude_session = event["session_id"]
                elif kind == "assistant":
                    message = event.get("message") or {}
                    usage = message.get("usage") or {}
                    if (mid := message.get("id")) and mid not in seen:
                        seen.add(mid)
                        conversation.calls.append({
                            "model": message.get("model", "claude-code"), "tokens": usage.get("output_tokens"),
                            "prompt_tokens": (usage.get("input_tokens") or 0)
                            + (usage.get("cache_read_input_tokens") or 0)
                            + (usage.get("cache_creation_input_tokens") or 0),
                            "seconds": round(time.monotonic() - start, 1)})
                    acted = False
                    for block in message.get("content") or []:
                        if block.get("type") == "text" and block.get("text"):
                            said = block["text"]
                            if progress:
                                progress("text", said, len(said), time.monotonic() - start)
                        elif block.get("type") == "thinking" and block.get("thinking"):
                            thinking = block["thinking"]
                            if progress:
                                progress("thinking", thinking, len(thinking), time.monotonic() - start)
                        elif block.get("type") == "tool_use":
                            acted = True
                            name = str(block.get("name", "")).removeprefix(PREFIX)
                            calls.append(ToolCallPart(tool_name=name, args=block.get("input") or {},
                                                      tool_call_id=block.get("id") or f"call_{len(calls)}"))
                    steps += acted
                elif kind == "result":
                    result = event
                if bench is not None and bench.ended and ended_at is None:
                    ended_at = time.monotonic()
                if self.deadline is not None and time.monotonic() > self.deadline:
                    why = "time"
                elif steps >= STEPS and kind == "user":  # the results of the last step allowed are in
                    why = "steps"
                elif ended_at is not None and time.monotonic() - ended_at > AFTER_END:
                    why = "ended"
                if why:
                    break
        finally:
            if process.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    process.terminate()
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(process.wait(), 10)
                if process.returncode is None:
                    with contextlib.suppress(ProcessLookupError):
                        process.kill()
                    await process.wait()
        if why == "time":
            raise TimeUp("the session's time ran out while Claude Code worked")
        if result is not None and (result.get("is_error") or result.get("subtype", "success") != "success") \
                and not calls and why == "":
            raise LLMError(f"Claude Code: {str(result.get('result') or result.get('subtype'))[:300]}")
        if result is None and not calls and why == "":
            raise LLMError("Claude Code gave no result" + (f": {'; '.join(notices)[:300]}" if notices else ""))
        if result is not None and result.get("result"):
            said = result["result"]
        parts = ([ThinkingPart(content=thinking)] if thinking else []) + ([TextPart(content=said)] if said else [])
        record = parts + ([TextPart(content="(tiger's tools called in this turn: "
                                    + ", ".join(c.tool_name for c in calls) + ")")] if calls else [])
        conversation.messages.append(ModelResponse(parts=record or [TextPart(content="")], model_name="claude-code"))
        if why == "steps":
            conversation.stopped.append({"stopped": f"steps ({STEPS}, TIGER_CLAUDE_STEPS)", "content": said})
        return Turn(ModelResponse(parts=parts + calls, model_name="claude-code"), text_only=not calls)
