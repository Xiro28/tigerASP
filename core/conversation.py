"""The conversations of the decomposer, its checker and the test generator: converse (one turn of a role, with
or without local tools), talk and turns (the LLM calls tools until it answers without one), and what a role keeps
of its conversation (kept).

Left from v1, unused by the agent: the writers (latest, written, latest_call, planned with WRITER_THINK) and the
tools of mcp-solver-asp (--mcp: MCP_SOLVER_COMMAND, MCP_SOLVER_ARGS)."""

import asyncio
import json
import os
import time

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from support import progress
from core.asp import strip_think
from core.llm import LLM, call, earlier, env

TOOLS = ("add_item", "replace_item", "delete_item", "get_model", "solve_model")  # not clear_model: it drops the given items
RESULT_CHARS = 4000  # a tool result longer than this is cut
LAST = ("You reached the limit of tool calls: answer now with how your code works in <how> ... </how> and your final "
        "code, in one ```asp block.")
EMPTY = ("Your answer was empty: everything stayed in your reasoning. Answer now with how your code works in <how> ... "
         "</how> and your final code, in one ```asp block.")


def talk(llm: LLM, system: str, text: str, preload: list[str], local: dict | None = None,
         history: list[dict] | None = None, mcp: bool = True, last: str = LAST, empty: str = EMPTY,
         latest: bool = False) -> tuple[str, dict]:
    """The final answer and the exchange to record, as call() gives. history (without the system message) is
    continued in place; the reasoning of earlier turns is dropped."""
    earlier = (written if latest else kept)(list(history or []))
    if mcp:
        answer, messages = asyncio.run(with_mcp_solver(llm, system, text, [p for p in preload if p.strip()], local or {}, earlier, latest))
    else:
        messages = [{"role": "system", "content": system}, *earlier, {"role": "user", "content": text}]
        tools = [local_tool(name, *entry[:1], *entry[2:]) for name, entry in (local or {}).items()]
        answer = asyncio.run(turns(llm, lambda name, args: use(None, name, args, local or {}), messages, tools, last, empty, latest))
    start = len(earlier) + 1
    if history is not None:
        history[:] = [{k: v for k, v in m.items() if k != "thinking"} for m in messages[1:]]
    return answer, {"system": system, "sent": messages[start]["content"], "answer": transcript(llm, messages[start + 1:]), "result": []}


def kept(history: list[dict]) -> list[dict]:
    """What a role keeps before a new turn: with CONVERSATION=last its first message and its last turn; with all,
    everything."""
    starts = [i for i, m in enumerate(history) if m.get("role") == "user"]
    if env("CONVERSATION", "last") == "all" or len(starts) <= 2:  # last: a role keeps its task and last turn; all: everything
        return history
    return history[:1] + history[starts[-1]:]


def written(history: list[dict]) -> list[dict]:
    """What a writer keeps before a new turn: its first message, the last one it got and its last answer."""
    starts = [i for i, m in enumerate(history) if m.get("role") == "user"]
    if env("CONVERSATION", "last") == "all" or not starts:
        return history
    answers = [m for m in history[starts[-1]:] if m.get("role") == "assistant" and not m.get("tool_calls")]
    keep = [0] if starts[-1] == 0 else [0, starts[-1]]
    return [history[i] for i in keep] + answers[-1:]


def latest_call(messages: list[dict], start: int) -> None:
    """Inside a turn begun at start, drop every tool call but the last one, in place."""
    calls = [i for i in range(start, len(messages)) if messages[i].get("role") == "assistant" and messages[i].get("tool_calls")]
    if len(calls) > 1:
        del messages[start:calls[-1]]


REJECTED = ("Your last tool call could not be read, so nothing ran ({why}). Call the "
            "tool again with complete, valid arguments (inside a string, write a newline as \\n and a quote as \\\"), or "
            "answer now. Do not repeat the tool calls that already ran, and do not start the task again.")
PLAIN_EMPTY = "Your answer was empty: everything stayed in your reasoning. Answer now, in the required format."


def converse(ask, llm, system: str, history: list[dict], text: str, local: dict | None = None, last: str = LAST,
             empty: str = PLAIN_EMPTY) -> tuple[str, dict]:
    """One turn of a role: the answer and the exchange to record; history is continued in place. A chat LLM gets the
    earlier turns as messages; a plain ask (the fakes of the tests) gets them in one message."""
    if llm is not None and hasattr(llm, "chat"):
        return talk(llm, system, text, [], local or {}, history, mcp=False, last=last, empty=empty)
    history[:] = kept(history)
    answer, exchange = call(ask, system, earlier(history) + text)
    history += [{"role": "user", "content": text}, {"role": "assistant", "content": strip_think(answer).strip()}]
    return answer, exchange


# ---------------------------------------------------------------- the MCP solver (--mcp, unused by the agent)


def server() -> StdioServerParameters:
    """How to start mcp-solver-asp."""
    args = [a.strip() for a in env("MCP_SOLVER_ARGS", "").split(",") if a.strip()]  # mcp-solver-asp arguments, comma separated (--mcp, unused)
    return StdioServerParameters(command=env("MCP_SOLVER_COMMAND", "env"), args=args)  # mcp-solver-asp command (--mcp, unused)


async def with_mcp_solver(llm: LLM, system: str, text: str, preload: list[str], local: dict,
                       earlier: list[dict] | None = None, latest: bool = False) -> tuple[str, list[dict]]:
    """The final answer and every message, with a new mcp-solver-asp server holding the preload items."""
    with open(os.devnull, "w") as quiet:
        async with stdio_client(server(), errlog=quiet) as (read, write), ClientSession(read, write) as session:
            await session.initialize()
            given = await load(session, preload)
            again = "\n\nThe model of the solver was reset: it holds only the given items again." if earlier else ""
            messages = [{"role": "system", "content": system}, *(earlier or []), {"role": "user", "content": text + (again or given)}]
            tools = await tools_of(session) + [local_tool(name, *entry[:1], *entry[2:]) for name, entry in local.items()]
            return await turns(llm, lambda name, args: use(session, name, args, local), messages, tools, latest=latest), messages


async def load(session: ClientSession, preload: list[str]) -> str:
    """Add the preload items to the model; what the LLM is told about them."""
    for index, item in enumerate(preload):
        await session.call_tool("add_item", {"index": index, "content": item})
    model = await use(session, "get_model", {}, {})
    return f"\n\nThe solver model already holds {len(preload)} given items (do not change them):\n{model}"


async def tools_of(session: ClientSession) -> list[dict]:
    """The tools of the server the LLM may call, in the format of the chat APIs."""
    listed = (await session.list_tools()).tools
    return [{"type": "function", "function": {"name": t.name, "description": t.description, "parameters": t.inputSchema}}
            for t in listed if t.name in TOOLS]


def local_tool(name: str, description: str, argument: str = "code") -> dict:
    """A local tool in the format of the chat APIs: one string argument (code, unless named)."""
    parameters = {"type": "object", "properties": {argument: {"type": "string"}}, "required": [argument]}
    return {"type": "function", "function": {"name": name, "description": description, "parameters": parameters}}


async def turns(llm: LLM, run_tool, messages: list[dict], tools: list[dict], last: str = LAST, empty: str = EMPTY,
                latest: bool = False, think: str | None = None) -> str:
    """Ask and run the tools the LLM calls until it answers without one; after TOOL_CALLS turns, last is sent and it
    answers without tools. latest: keep only the last tool call of the turn. think: the reasoning of every call (None:
    as THINK says)."""
    start = len(messages)
    for turn in range(1, int(env("TOOL_CALLS", "12")) + 1):
        if latest and env("CONVERSATION", "last") != "all":
            latest_call(messages, start)
        message = await asked(llm, messages, tools, turn, planned(latest, turn) or think)
        if why := message.pop("repaired", None):
            progress.step("activity", f"a tool call the server could not read ({why}) was repaired and run")
        if why := message.pop("rejected", None):
            progress.step("activity", f"a tool call the server could not read ({why}): the LLM is asked to call it again")
            messages += ([message] if (message.get("content") or "").strip() else []) + [{"role": "user", "content": REJECTED.format(why=why)}]
            continue
        messages.append(message)
        if not (calls := llm.tool_calls(message)):
            return strip_think(message.get("content") or "") or await not_empty(llm, messages, message, empty)
        for i, name, args in calls:
            progress.step("tool", f"{name}: {args.get('code', '') or args.get('keywords', '') or json.dumps(args)}", tool=name)
            result = await run_tool(name, args)
            result, kept = result if isinstance(result, tuple) else (result, {})  # kept: fields saved, not sent (the reasoning of think)
            progress.step("result", f"{name}: {result}", tool=name)
            messages.append(llm.tool_reply(i, name, result) | kept)
    messages.append({"role": "user", "content": last})
    messages.append(await asked(llm, messages, [], "last (no tools)", planned(latest, 2) or think))
    return strip_think(messages[-1].get("content") or "") or await not_empty(llm, messages, messages[-1], empty)


def planned(latest: bool, turn: int) -> str | None:
    """The reasoning of a writer's call with WRITER_THINK=plan: only at the first call of its turn; None otherwise."""
    return "false" if latest and turn > 1 and env("WRITER_THINK", "all") == "plan" else None  # plan: writers reason only at a turn's first call (unused)


async def not_empty(llm: LLM, messages: list[dict], message: dict, empty: str = EMPTY) -> str:
    """A final answer without text, asked once more without tools and reasoning; its text ("" when still empty)."""
    thinking = message.get("thinking") or message.get("reasoning_content") or ""
    progress.step("activity", f"empty final answer ({len(thinking)} characters of reasoning): asked again without reasoning")
    messages.append({"role": "user", "content": empty})
    messages.append(await asked(llm, messages, [], "again (no reasoning)", think="false"))
    return strip_think(messages[-1].get("content") or "")


async def asked(llm: LLM, messages: list[dict], tools: list[dict], turn, think: str | None = None) -> dict:
    """One turn of the LLM, with the progress events: waiting, then answered (tokens, seconds, tool calls)."""
    progress.step("llm", f"turn {turn}: waiting for the LLM", status="waiting", turn=turn)
    progress.bind()  # the events of the streamed answer (core/llm.py), in the thread of to_thread, are of this run
    start, tokens = time.time(), getattr(llm, "tokens", 0)
    message = await asyncio.to_thread(llm.chat, messages, tools, think) if think else await asyncio.to_thread(llm.chat, messages, tools)
    called = ", ".join(name for _, name, _ in llm.tool_calls(message)) or "final answer"
    progress.step("llm", f"turn {turn}: answered ({called})", status="answered", turn=turn,
                  tokens=getattr(llm, "tokens", 0) - tokens, seconds=progress.since(start))
    return message


async def use(session: ClientSession, name: str, args: dict, local: dict) -> str:
    """The text result of one tool call, local or of the server, cut at RESULT_CHARS; errors are results too."""
    known = (TOOLS if session else ()) + tuple(local)
    if name not in known:
        return f"unknown tool {name}: use one of {', '.join(known)}"
    try:
        text = local[name][1](str(args.get((local[name][2:] or ("code",))[0], ""))) if name in local else server_text(await session.call_tool(name, args))
    except Exception as e:  # noqa: BLE001 - the LLM gets the error and goes on
        return f"tool error: {e}"
    return text if len(text) <= RESULT_CHARS else text[:RESULT_CHARS] + "\n... (cut)"


def server_text(result) -> str:
    """The text of a result of the server."""
    return "\n".join(c.text for c in result.content if hasattr(c, "text"))


def transcript(llm: LLM, messages: list[dict]) -> str:
    """The conversation after the first message, for llm_calls.txt: tool calls, their results, the answers."""
    lines = []
    for m in messages:
        if m["role"] == "tool":
            lines.append(f"<<< {m.get('tool_name', 'result')}:\n{m['content']}")
        else:
            lines += [f">>> {name} {json.dumps(args)}" for _, name, args in llm.tool_calls(m)] + [strip_think(m.get("content") or "")]
            if not (m.get("content") or "").strip() and not llm.tool_calls(m):  # an empty answer: the end of its reasoning
                lines.append(f"(empty answer; the end of its reasoning: ...{(m.get('thinking') or m.get('reasoning_content') or '')[-1500:]})")
    return "\n".join(line for line in lines if line.strip())
