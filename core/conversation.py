"""The conversations of the decomposer, its checker and the test generator: converse (one turn of a role, with or
without local tools), turns (the LLM calls tools until it answers without one), and what a role keeps of its
conversation (kept)."""

import asyncio
import json
import time

from support import progress
from core.asp import strip_think
from core.llm import LLM, call, earlier, env

RESULT_CHARS = 4000  # a tool result longer than this is cut
LAST = "You reached the limit of tool calls: answer now, in the required format."
EMPTY = "Your answer was empty: everything stayed in your reasoning. Answer now, in the required format."
REJECTED = ("Your last tool call could not be read, so nothing ran ({why}). Call the "
            "tool again with complete, valid arguments (inside a string, write a newline as \\n and a quote as \\\"), or "
            "answer now. Do not repeat the tool calls that already ran, and do not start the task again.")


def converse(ask, llm, system: str, history: list[dict], text: str, local: dict | None = None, last: str = LAST,
             empty: str = EMPTY) -> tuple[str, dict]:
    """One turn of a role: the answer and the exchange to record; history is continued in place. A chat LLM gets the
    earlier turns as messages, with the local tools {name: (description, function[, argument])}; a plain ask (the
    fakes of the tests) gets them in one message."""
    if llm is not None and hasattr(llm, "chat"):
        return talk(llm, system, text, local or {}, history, last, empty)
    history[:] = kept(history)
    answer, exchange = call(ask, system, earlier(history) + text)
    history += [{"role": "user", "content": text}, {"role": "assistant", "content": strip_think(answer).strip()}]
    return answer, exchange


def talk(llm: LLM, system: str, text: str, local: dict, history: list[dict], last: str = LAST,
         empty: str = EMPTY) -> tuple[str, dict]:
    """A turn with tools: the final answer and the exchange to record, as call() gives. history (without the system
    message) is continued in place; the reasoning of earlier turns is dropped."""
    before = kept(list(history))
    messages = [{"role": "system", "content": system}, *before, {"role": "user", "content": text}]
    tools = [local_tool(name, *entry[:1], *entry[2:]) for name, entry in local.items()]
    answer = asyncio.run(turns(llm, lambda name, args: use(name, args, local), messages, tools, last, empty))
    start = len(before) + 1
    history[:] = [{k: v for k, v in m.items() if k != "thinking"} for m in messages[1:]]
    return answer, {"system": system, "sent": messages[start]["content"], "answer": transcript(llm, messages[start + 1:]), "result": []}


def kept(history: list[dict]) -> list[dict]:
    """What a role keeps before a new turn: with CONVERSATION=last its first message and its last turn; with all,
    everything."""
    starts = [i for i, m in enumerate(history) if m.get("role") == "user"]
    if env("CONVERSATION", "last") == "all" or len(starts) <= 2:  # last: a role keeps its task and last turn; all: everything
        return history
    return history[:1] + history[starts[-1]:]


def local_tool(name: str, description: str, argument: str = "code") -> dict:
    """A local tool in the format of the chat APIs: one string argument (code, unless named)."""
    parameters = {"type": "object", "properties": {argument: {"type": "string"}}, "required": [argument]}
    return {"type": "function", "function": {"name": name, "description": description, "parameters": parameters}}


async def turns(llm: LLM, run_tool, messages: list[dict], tools: list[dict], last: str = LAST, empty: str = EMPTY,
                think: str | None = None) -> str:
    """Ask and run the tools the LLM calls until it answers without one; after TOOL_CALLS turns, last is sent and it
    answers without tools. think: the reasoning of every call (None: as THINK says)."""
    for turn in range(1, int(env("TOOL_CALLS", "12")) + 1):
        message = await asked(llm, messages, tools, turn, think)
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
    messages.append(await asked(llm, messages, [], "last (no tools)", think))
    return strip_think(messages[-1].get("content") or "") or await not_empty(llm, messages, messages[-1], empty)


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


def use(name: str, args: dict, local: dict) -> str:
    """The text result of one local tool call, cut at RESULT_CHARS; errors are results too."""
    if name not in local:
        return f"unknown tool {name}: use one of {', '.join(local)}"
    try:
        text = local[name][1](str(args.get((local[name][2:] or ("code",))[0], "")))
    except Exception as e:  # noqa: BLE001 - the LLM gets the error and goes on
        return f"tool error: {e}"
    return text if len(text) <= RESULT_CHARS else text[:RESULT_CHARS] + "\n... (cut)"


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
