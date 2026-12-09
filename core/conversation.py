"""The conversations of the roles: converse (one turn of a role, with or without tools), talk (a turn with tools:
the LLM calls them, gets their results and ends with an answer without tool calls), turns (that loop), and what a role
keeps of its conversation (kept; a writer keeps less, written).

Writer: the most of its tokens were the attempts it ran with run_code inside one turn, each sent again with every
later call. With latest (the writers) only its last tool call and result stay in the turn (the code it ran last and
what the checks said of it), and between its turns it keeps its subtask (the first message), the last message it
got and its last answer, without the tool calls of that turn (written). With WRITER_THINK=plan a writer reasons only
at the first call of each turn (the strategy); its calls after a tool result go without reasoning (planned): in the
cache of 2026-12-01 the calls after a run_code were 56% of the writers' time, and the longest one reasoned 90k tokens.

The rest of this text is about the tools of a writer:

Every writer has local tools, run here: run_code (core/agent.py: the checks, the test of the subtask and the
example on its code), and expand_template for a writer that applies a template. With mcp (--mcp) it also has the
tools of mcp-solver-asp (MCP server over stdio): talk(llm, system, text, preload, local, mcp=True) starts the server (MCP_SOLVER_COMMAND and MCP_SOLVER_ARGS, as in
agentic-asp-solver), adds the preload items to its model (the example facts and the code of the earlier subtasks),
gives the LLM the tools and runs the conversation: the LLM calls tools, gets their results and ends with an answer
without tool calls. local: tools run here and not by the server, {name: (description, function of a "code"
string)}, e.g. expand_template for a writer that applies a template; (description, function, argument) names the string
argument otherwise (search_templates of the decomposer: keywords). After TOOL_CALLS turns with tool calls it is asked for its final answer without tools.
One server per conversation, so parallel runs share nothing. The answer is read as the answer of a plain call
(core/llm.py call); the exchange records every tool call and result.
"""

import asyncio
import json
import os
import time

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from core import progress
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
    """The final answer of the LLM and the exchange to record {system, sent, answer, result}, as call() gives.
    history: the conversation so far (without the system message), continued with text and updated in place; the
    reasoning of the earlier turns is dropped (it would fill the context), their answers and tool calls are kept."""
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
    """What a role keeps of its conversation before a new turn (CONVERSATION): "last" (default): its first message (the
    task: the problem, the subtask, the program) and its last turn (the last message sent, with the tool calls and the
    answer that followed), the turns between dropped; "all": every turn (until v50)."""
    starts = [i for i, m in enumerate(history) if m.get("role") == "user"]
    if env("CONVERSATION", "last") == "all" or len(starts) <= 2:
        return history
    return history[:1] + history[starts[-1]:]


def written(history: list[dict]) -> list[dict]:
    """What a writer keeps of its conversation before a new turn (CONVERSATION=last): its subtask (the first message),
    the last message it got and its last answer (its code), without the tool calls between; all of it with
    CONVERSATION=all."""
    starts = [i for i, m in enumerate(history) if m.get("role") == "user"]
    if env("CONVERSATION", "last") == "all" or not starts:
        return history
    answers = [m for m in history[starts[-1]:] if m.get("role") == "assistant" and not m.get("tool_calls")]
    keep = [0] if starts[-1] == 0 else [0, starts[-1]]
    return [history[i] for i in keep] + answers[-1:]


def latest_call(messages: list[dict], start: int) -> None:
    """Inside a turn begun at start (the writer's message), only the last tool call and its results stay: the earlier
    calls of the turn (code it ran before, and what the checks said of it) are dropped, in place."""
    calls = [i for i in range(start, len(messages)) if messages[i].get("role") == "assistant" and messages[i].get("tool_calls")]
    if len(calls) > 1:
        del messages[start:calls[-1]]


REJECTED = ("Your last tool call could not be read, so nothing ran: its arguments are not valid JSON ({why}). Call the "
            "tool again with complete, valid JSON arguments (inside a string, write a newline as \\n and a quote as \\\"), or "
            "answer now. Do not repeat the tool calls that already ran, and do not start the task again.")
PLAIN_EMPTY = "Your answer was empty: everything stayed in your reasoning. Answer now, in the required format."


def converse(ask, llm, system: str, history: list[dict], text: str, local: dict | None = None, last: str = LAST,
             empty: str = PLAIN_EMPTY) -> tuple[str, dict]:
    """One turn of a role's conversation: the answer to text and the exchange to record; history (the conversation
    so far, without the system message) is continued with this turn, in place. With an LLM that chats (llm) the
    earlier turns are sent as they were, as messages, with the local tools if any; with a plain ask(system, user) (the
    fake LLMs of the tests) they are written in one message (llm.earlier)."""
    if llm is not None and hasattr(llm, "chat"):
        return talk(llm, system, text, [], local or {}, history, mcp=False, last=last, empty=empty)
    history[:] = kept(history)
    answer, exchange = call(ask, system, earlier(history) + text)
    history += [{"role": "user", "content": text}, {"role": "assistant", "content": strip_think(answer).strip()}]
    return answer, exchange


# ---------------------------------------------------------------- the MCP solver (only with --mcp, off in the benchmarks)


def server() -> StdioServerParameters:
    """How to start mcp-solver-asp."""
    args = [a.strip() for a in env("MCP_SOLVER_ARGS", "").split(",") if a.strip()]
    return StdioServerParameters(command=env("MCP_SOLVER_COMMAND", "env"), args=args)


async def with_mcp_solver(llm: LLM, system: str, text: str, preload: list[str], local: dict,
                       earlier: list[dict] | None = None, latest: bool = False) -> tuple[str, list[dict]]:
    """The final answer and every message, with a new server whose model holds the preload items; earlier: the
    conversation so far, continued (the model of the solver starts again from the preload items)."""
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
    """Ask, run the tools the LLM calls and give it their results, until it answers without tool calls (at most
    TOOL_CALLS turns with tool calls; then last is sent and it answers without tools). latest (the writers, with
    CONVERSATION=last): before each call only the last tool call of this turn and its results are kept. think: the
    reasoning of every call ("false" for the agent of v2, which reasons only with its think tool; None: as THINK says).
    last and empty None (a step of the agent that writes code, which then asks its answer in the form of a JSON
    schema): at the limit of tool calls, or on an empty answer, "" without asking again."""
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
            text = strip_think(message.get("content") or "")
            return text or (await not_empty(llm, messages, message, empty) if empty is not None else "")
        for i, name, args in calls:
            progress.step("tool", f"{name}: {args.get('code', '') or args.get('keywords', '') or json.dumps(args)}", tool=name)
            result = await run_tool(name, args)
            result, kept = result if isinstance(result, tuple) else (result, {})  # kept: fields saved, not sent (the reasoning of think)
            progress.step("result", f"{name}: {result}", tool=name)
            messages.append(llm.tool_reply(i, name, result) | kept)
    if last is None:
        return ""
    messages.append({"role": "user", "content": last})
    messages.append(await asked(llm, messages, [], "last (no tools)", planned(latest, 2) or think))
    return strip_think(messages[-1].get("content") or "") or await not_empty(llm, messages, messages[-1], empty)


def planned(latest: bool, turn: int) -> str | None:
    """The reasoning of a call of a writer (latest) with WRITER_THINK=plan: it reasons only at the first call of its
    turn (its task, what the checks found, the composer's problems: the strategy), and answers without reasoning after a
    tool result (it writes and fixes code from the strategy it inferred); None: as THINK says (WRITER_THINK=all, the
    default, and every other role)."""
    return "false" if latest and turn > 1 and env("WRITER_THINK", "all") == "plan" else None


async def not_empty(llm: LLM, messages: list[dict], message: dict, empty: str = EMPTY) -> str:
    """A final answer without text (qwen with reasoning can leave all of it, code included, in its reasoning): asked
    once more, without tools and without reasoning; its text ("" when still empty)."""
    thinking = message.get("thinking") or message.get("reasoning_content") or ""
    progress.step("activity", f"empty final answer ({len(thinking)} characters of reasoning): asked again without reasoning")
    messages.append({"role": "user", "content": empty})
    messages.append(await asked(llm, messages, [], "again (no reasoning)", think="false"))
    return strip_think(messages[-1].get("content") or "")


async def asked(llm: LLM, messages: list[dict], tools: list[dict], turn, think: str | None = None, schema: dict | None = None) -> dict:
    """One turn of the LLM, with the progress events: waiting, then answered (tokens, seconds, tool calls); schema:
    the JSON schema the answer must follow (a turn without tools)."""
    progress.step("llm", f"turn {turn}: waiting for the LLM", status="waiting", turn=turn)
    progress.bind()  # the events of the streamed answer (core/llm.py), in the thread of to_thread, are of this run
    start, tokens = time.time(), getattr(llm, "tokens", 0)
    if schema:
        message = await asyncio.to_thread(llm.chat, messages, tools, think, schema)
    else:
        message = await asyncio.to_thread(llm.chat, messages, tools, think) if think else await asyncio.to_thread(llm.chat, messages, tools)
    called = ", ".join(name for _, name, _ in llm.tool_calls(message)) or "final answer"
    progress.step("llm", f"turn {turn}: answered ({called})", status="answered", turn=turn,
                  tokens=getattr(llm, "tokens", 0) - tokens, seconds=progress.since(start))
    return message


async def use(session: ClientSession, name: str, args: dict, local: dict) -> str:
    """The text result of one tool call, local or of the server (cut at RESULT_CHARS); errors are results too."""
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
