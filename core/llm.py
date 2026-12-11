"""Ask the LLM: Ollama native API (context size settable) or any OpenAI-compatible endpoint.

Answers can be cached on disk (LLM_CACHE: an SQLite file, default cache/llm.sqlite; "off" turns it off): table calls, one
row per call (key, model, kind, tokens, seconds, saved, record), its key the hash of model, temperature, seed, reasoning
setting (think) and prompt (system and user message, or the messages and tools of a turn), record the whole call as
JSON. The same call with the same key returns the saved answer without asking the LLM. Empty answers (timeouts) are not
saved. To look inside: sqlite3 cache/llm.sqlite "select model, kind, tokens, seconds, saved from calls limit 10".

Usage: every call that reaches the server adds a record to LLM.usage (the tag the caller set, the tokens read and
generated, the seconds, whether it was cut or came back empty); the caller adds its own times there too (timed: the
tools and the runs of the agent). Copies of an LLM (dataclasses.replace) share the list: support/stats.py sums it.

prompt(role, part, **fill) reads a prompt of a role (core/prompts/<role>/<part>.md, one folder per role); call(ask, system, text)
asks and returns the answer with the exchange to record {system, sent, answer, result}, the format of llm_calls.txt.
"""

import hashlib
import json
import logging
import os
import re
import sqlite3
import time
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from pathlib import Path

import httpx

from support import progress
from core.asp import strip_think

log = logging.getLogger("tigerasp")
ROOT = Path(__file__).resolve().parents[1]
PROMPTS = Path(__file__).resolve().parent / "prompts"
ENV = {  # field of LLM -> (variable, default, meaning)
    "provider": ("PROVIDER", "ollama", "ollama (native API) or openai (any compatible API)"),
    "model": ("MODEL_NAME", "gpt-oss:20b", "the model"),
    "base_url": ("PROVIDER_BASE_URL", "http://localhost:11434", "the URL of the LLM server"),
    "api_key": ("PROVIDER_API_KEY", "ollama", "the key of the LLM server"),
    "temperature": ("TEMPERATURE", "0.6", "sampling temperature"),
    "top_p": ("TOP_P", "0.95", "sampling top_p"),
    "top_k": ("TOP_K", "20", "sampling top_k"),
    "num_ctx": ("NUM_CTX", "32768", "context window of Ollama, in tokens"),
    "timeout": ("LLM_TIMEOUT", "600", "seconds an answer may take"),
    "max_tokens": ("MAX_TOKENS", "8192", "tokens of an answer, reasoning included (0: no limit)"),
    "think": ("THINK", "", "reasoning: true, false, low, medium, high (empty: the model's)"),
    "seed": ("SEED", "0", "seed of the sampling"),
    "cache": ("LLM_CACHE", "cache/llm.sqlite", "SQLite file of the cached answers; off: no cache"),
    "stream": ("LLM_STREAM", "1", "0: Ollama answers in one piece, without progress"),
}


STREAM_EVERY = 4  # seconds between two progress events of a streamed answer


REPAIRS = 3  # stray characters removed, at most, from the arguments of a tool call the server could not read
SERVER_RETRIES = (30, 120, 300)  # seconds waited before sending a call again after the server failed (laia-1 went down for minutes)


UNREADABLE = ("error parsing tool call", "XML syntax error")  # Ollama could not read a tool call: gpt-oss's JSON, qwen's XML


def unreadable(error: str) -> bool:
    """True when an error of the server says it could not read a tool call of the LLM."""
    return any(text in error for text in UNREADABLE)


class RejectedToolCall(RuntimeError):
    """The server could not read a tool call of the LLM, so nothing ran (Ollama: "error parsing tool call: raw='...',
    err=..." for gpt-oss; a 500 with "XML syntax error on line 331: unexpected EOF" for qwen3.8, which wrote a call that
    never closed): raw, the arguments as the LLM wrote them ("" when the server does not give them); why, the server's
    reason; partial, the message streamed before. Never sent again as it is: the same request gives the same broken
    call (gpt-oss:120b on ball_sort, 2026-12-07: the same JSON with a stray ] in 2 of its 4 sends, then the problem
    crashed; qwen3.8:27b on ball_sort, 2026-12-09: the same XML error at each of its 4 sends)."""

    def __init__(self, error: str, partial: dict):
        super().__init__(f"the LLM server answered: {error}")
        found = re.search(r"raw='(.*)', err=(.*)$", error, re.S)
        self.raw, self.why = (found.group(1), found.group(2).strip()) if found else ("", error)
        self.partial = partial


def repaired_arguments(raw: str) -> dict | None:
    """The arguments of a tool call the server could not read, repaired when the fault is a small one: control
    characters inside a string (read as they are), text after the object, a stray ] or } or , where JSON does not allow
    it (removed, at most REPAIRS times); None when they cannot be repaired into an object."""
    text = raw.strip()
    for _ in range(REPAIRS + 1):
        try:
            found, _ = json.JSONDecoder(strict=False).raw_decode(text)
            return found if isinstance(found, dict) else None
        except json.JSONDecodeError as e:
            if e.pos >= len(text) or text[e.pos] not in "]},":
                return None
            text = text[:e.pos] + text[e.pos + 1:]
    return None


def tool_of(args: dict, tools: list[dict]) -> str | None:
    """The one tool whose parameters these arguments are (all its required ones given, none it does not have); None
    when no tool or more than one fits (the server's error gives the arguments, not the tool)."""
    fits = []
    for tool in tools:
        params = tool.get("function", {}).get("parameters", {})
        if set(params.get("required", [])) <= set(args) <= set(params.get("properties", {})):
            fits.append(tool["function"]["name"])
    return fits[0] if len(fits) == 1 else None


def unread_call(response) -> None:
    """RejectedToolCall when an error answer of the server says it could not read a tool call (not streamed)."""
    try:
        error = str(response.json().get("error", ""))
    except (ValueError, AttributeError):
        return
    if unreadable(error):
        raise RejectedToolCall(error, {"role": "assistant", "content": ""})


def server_said(error: Exception) -> str:
    """The text the server sent with an error answer (its body, at most 1000 characters); empty when there is none."""
    if not isinstance(error, httpx.HTTPStatusError):
        return ""
    try:
        return " ".join(error.response.text.split())[:1000]
    except (httpx.ResponseNotRead, UnicodeDecodeError):
        return ""


def server_failed(error: Exception) -> bool:
    """The error comes from the server, not from the call: the connection was lost or refused, the server answered
    5xx (502 from the proxy of laia-1), or it broke off its answer with an error (EOF)."""
    if isinstance(error, httpx.HTTPStatusError):
        return error.response.status_code >= 500
    return isinstance(error, httpx.TransportError) or str(error).startswith("the LLM server answered")


def streaming(parts: dict, tokens: int, start: float) -> float:
    """A progress event on a streamed answer: tokens so far, their rate, whether the LLM reasons or writes the
    answer, and its last words; thought and wrote: the reasoning and the answer that came since the last event (the
    page puts them together into the whole text of the call). The time it was sent."""
    answering = bool(parts["content"] or parts["tool_calls"])
    tail = " ".join("".join((parts["content"] if answering else parts["thinking"])[-60:]).split())[-220:]
    seconds, told = time.time() - start, parts.setdefault("told", {"thinking": 0, "content": 0})
    new = {key: "".join(parts[key][told[key]:]) for key in ("thinking", "content")}
    told |= {key: len(parts[key]) for key in ("thinking", "content")}
    progress.step("llm", f"{'writing the answer' if answering else 'reasoning'}: {tokens} tokens in {seconds:.0f} s "
                  f"({tokens / max(seconds, 1):.0f}/s) … {tail}", status="streaming", tokens=tokens, phase="answer" if answering else "reasoning",
                  thought=new["thinking"], wrote=new["content"])
    return time.time()


FIELD = re.compile(r"\{(\w+)\}")  # {name} in a prompt: another file of the role, a value given, or clingo


def prompt(role: str, part: str = "system", **fill) -> str:
    """A prompt of a role: core/prompts/<role>/<part>.md (system.md is the system prompt, the others are messages or
    pieces of it), read at every call so that it can be edited between runs. In the text, {name} becomes:
    - core/prompts/<role>/<name>.md when fill[name] is true (its own {fields} filled the same way), else nothing;
    - fill[name] when it is a value (text);
    - core/prompts/clingo.md for {clingo}.
    Other braces are left as they are."""
    folder = PROMPTS / role

    def filled(text: str) -> str:
        def one(m):
            name = m.group(1)
            if (folder / f"{name}.md").exists():
                return filled((folder / f"{name}.md").read_text(encoding="utf-8")) if fill.get(name) else ""
            if name in fill and not isinstance(fill[name], bool):
                return str(fill[name])
            if name == "clingo":
                return (PROMPTS / "clingo.md").read_text(encoding="utf-8").strip()
            return m.group(0)
        return FIELD.sub(one, text)
    return filled((folder / f"{part}.md").read_text(encoding="utf-8"))


def call(ask, system: str, text: str) -> tuple[str, dict]:
    """The answer to a message, and the exchange to record (its result is filled by the caller)."""
    answer = ask(system, text)
    return answer, {"system": system, "sent": text, "answer": answer, "result": []}


def without_old_reasoning(messages: list[dict]) -> list[dict]:
    """The messages of a conversation with tools as they are sent: the reasoning of every message but the last
    assistant turn is left out (also the reasoning kept on the result of the agent's think tool). The server puts it
    back into the prompt (Qwen keeps the reasoning of the turns after the last user message): in v39 a writer's
    conversation grew by its whole reasoning at each run_code, to 108k tokens and 11 minutes a call in 8 turns."""
    last = max((i for i, m in enumerate(messages) if m.get("role") == "assistant"), default=-1)
    return [{k: v for k, v in m.items() if k not in ("thinking", "reasoning_content")} if i != last else m
            for i, m in enumerate(messages)]


def spent(tokens: int, start: float) -> dict:
    """What a call cost, saved with its answer in the cache: tokens and seconds."""
    return {"tokens": tokens, "seconds": round(time.time() - start, 1)}


def earlier(history: list[dict]) -> str:
    """The conversation so far, in one message, for a role that works alone with one call per turn."""
    turns = [f"{'You wrote' if m['role'] == 'assistant' else 'You were told'}:\n{m['content']}" for m in history]
    return "Your earlier attempts:\n\n" + "\n\n".join(turns) + "\n\nNow:\n" if turns else ""


def env(name: str, default: str) -> str:
    """An environment variable without its # comment, else the default."""
    return os.getenv(name, default).split("#")[0].strip() or default


def arguments(given) -> dict:
    """The arguments of a tool call: a dict (Ollama) or a JSON string (OpenAI); {} when they cannot be read."""
    if isinstance(given, dict):
        return given
    try:
        return json.loads(given or "{}")
    except json.JSONDecodeError:
        return {}


@dataclass
class LLM:
    """Connection settings and the tokens used so far."""

    provider: str = "ollama"
    model: str = "gpt-oss:20b"
    base_url: str = "http://localhost:11434"
    api_key: str = "ollama"
    temperature: float = 0.6  # with top_p and top_k: the sampling Qwen advises with reasoning (greedy decoding degrades it)
    top_p: float = 0.95
    top_k: int = 20
    num_ctx: int = 32768
    timeout: float = 600.0
    max_tokens: int = 0  # tokens of an answer, reasoning included (0: no limit); MAX_TOKENS=8192 since 2026-12-09
    think: str = ""
    seed: int = 0
    cache: str = "cache/llm.sqlite"  # SQLite file of the cached answers, relative to tigerASP; "off": no cache
    stream: str = "1"  # "0" (LLM_STREAM=0, --no-stream): Ollama answers in one piece, without progress events while it comes
    tokens: int = 0
    calls: int = 0
    cached: int = 0  # answers taken from the cache (not counted in calls and tokens)
    cut: bool = False  # the last answer was cut by MAX_TOKENS (or by the server), reasoning included
    tag: dict = field(default_factory=dict)  # what the calls are for now ({"where": "direct", "state": "WRITE"}), in their usage
    usage: list = field(default_factory=list)  # a record per call and per timed work (note), shared by the copies
    counted: dict = field(default_factory=dict)  # the tokens of the last answer, read and generated (_message)

    @classmethod
    def from_env(cls) -> "LLM":
        """Settings from the environment (ENV: field -> variable, default, meaning)."""
        return cls(**{name: type(getattr(cls, name))(env(var, default)) for name, (var, default, _) in ENV.items()})

    def ask(self, system: str, user: str, think: str | None = None, schema: dict | None = None) -> str:
        """The answer text, without reasoning; "" when the LLM does not answer within the timeout.
        think overrides THINK for this call (the decomposer asked again answers without reasoning).
        schema: a JSON schema the answer must follow (structured output: the answer is that JSON).
        From the cache when the same call (model, temperature, seed, think, prompt, schema) was already answered."""
        think = self.think if think is None else think
        key = self._key({"think": think, "system": system, "user": user} | ({"schema": schema} if schema else {}))
        saved = self._load(key, "answer")
        if saved is not None:
            progress.step("llm", "answer from the cache", status="answered", cached=True)
            return saved
        tokens, start = self.tokens, time.time()
        progress.step("llm", "waiting for the LLM", status="waiting")
        self.counted = {"timeout": True}
        answer = self._ask(system, user, think, schema)
        self.note("llm", time.time() - start, reasoning=think not in ("", "false"), **self.counted)
        progress.step("llm", f"answered{'' if answer else ' (empty)'}", status="answered", tokens=self.tokens - tokens,
                      seconds=progress.since(start))
        if key and answer:
            self._save(key, "answer", {"think": think, "system": system, "user": user, "answer": answer} | spent(self.tokens - tokens, start))
        return answer

    def _key(self, call: dict) -> str:
        """The key of a call in the cache (model, temperature and seed added); "" without a cache."""
        if self.cache == "off":
            return ""
        key = json.dumps({"model": self.model, "temperature": self.temperature, "seed": self.seed} | self._sampling() | call,
                         sort_keys=True, default=str)
        return hashlib.sha256(key.encode()).hexdigest()

    def _db(self) -> sqlite3.Connection:
        """The cache: one SQLite file, shared by parallel runs (WAL; a writer waits for the other)."""
        path = ROOT / self.cache
        path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(path, timeout=300)
        db.execute("pragma journal_mode=wal")
        db.execute("create table if not exists calls (key text primary key, model text, kind text, tokens integer,"
                   " seconds real, saved text, record text)")
        return db

    def _load(self, key: str, field: str):
        """A saved answer (field "answer") or assistant message (field "message", a turn of a conversation); None when
        the call is not in the cache."""
        if not key:
            return None
        with closing(self._db()) as db:
            row = db.execute("select record from calls where key = ?", (key,)).fetchone()
        if row is None:
            return None
        self.cached += 1
        return json.loads(row[0])[field]

    def _save(self, key: str, kind: str, call: dict) -> None:
        """Save a call in the cache: kind "answer" (ask) or "message" (a turn with tools)."""
        record = {"model": self.model, "temperature": self.temperature, "seed": self.seed} | self._sampling() | call
        with closing(self._db()) as db, db:
            db.execute("insert or replace into calls values (?, ?, ?, ?, ?, datetime('now'), ?)",
                       (key, self.model, kind, call.get("tokens"), call.get("seconds"), json.dumps(record)))

    def _ask(self, system: str, user: str, think: str, schema: dict | None = None) -> str:
        """The answer of the LLM (in the form of schema, when given)."""
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        data = self._send(self._url("/api/chat", "/chat/completions"), self._body(messages, think) | self._format(schema))
        if data is None:
            return ""
        return strip_think(self._message(data)["content"] or "")

    def chat(self, messages: list[dict], tools: list[dict], think: str | None = None, schema: dict | None = None) -> dict:
        """One turn of a conversation with tools (core/conversation.py): the assistant message, in the format of the
        provider, with its tool calls if any; empty when the LLM does not answer within the timeout. think overrides
        THINK for this turn (an empty final answer is asked again without reasoning); schema: a JSON schema the answer
        must follow (a turn without tools).
        From the cache when the same turn (model, temperature, seed, think, messages, tools, schema) was already answered."""
        think = self.think if think is None else think
        messages = without_old_reasoning(messages)
        call = {"think": think, "messages": messages, "tools": tools} | ({"schema": schema} if schema else {})
        key = self._key(call)
        saved = self._load(key, "message")
        self.cut = False
        if saved is not None:
            return saved
        tokens, start = self.tokens, time.time()
        self.counted = {"timeout": True}
        try:
            data = self._send(self._url("/api/chat", "/chat/completions"), self._body(messages, think) | ({"tools": tools} if tools else {}) | self._format(schema))
        except RejectedToolCall as e:
            self.note("llm", time.time() - start, reasoning=think not in ("", "false"), rejected=True)
            return self._rejected(e, tools)
        message = self._message(data) if data else {"role": "assistant", "content": ""}
        self.note("llm", time.time() - start, reasoning=think not in ("", "false"), **self.counted)
        if key and (message.get("content") or message.get("tool_calls")):
            self._save(key, "message", call | {"message": message} | spent(self.tokens - tokens, start))
        return message

    def _rejected(self, error: RejectedToolCall, tools: list[dict]) -> dict:
        """The turn whose tool call the server could not read: the call repaired, when its arguments can be
        (repaired_arguments) and they fit one tool (tool_of), with "repaired" saying why it was broken; else the
        message without it, with "rejected" (core/conversation.py turns tells the LLM to call it again)."""
        self.calls += 1
        args = repaired_arguments(error.raw)
        name = tool_of(args, tools) if args is not None else None
        if name:
            log.warning("a tool call the server could not read (%s) was repaired: %s", error.why[:200], name)
            return error.partial | {"tool_calls": [{"function": {"name": name, "arguments": args}}], "repaired": error.why}
        log.warning("a tool call the server could not read (%s) cannot be repaired: the LLM is asked again", error.why[:200])
        return error.partial | {"rejected": error.why}

    def tool_calls(self, message: dict) -> list[tuple[str, str, dict]]:
        """(id, name, arguments) of the tool calls of an assistant message."""
        calls = message.get("tool_calls") or []
        return [(c.get("id", ""), c["function"]["name"], arguments(c["function"].get("arguments"))) for c in calls]

    def tool_reply(self, call_id: str, name: str, text: str) -> dict:
        """The message that gives the LLM the result of one of its tool calls."""
        reply = {"role": "tool", "content": text}
        return reply | ({"tool_name": name} if self.provider == "ollama" else {"tool_call_id": call_id})

    def _format(self, schema: dict | None) -> dict:
        """The part of a request that asks for an answer in the form of a JSON schema (none without schema)."""
        if not schema:
            return {}
        if self.provider == "ollama":
            return {"format": schema}
        return {"response_format": {"type": "json_schema", "json_schema": {"name": "answer", "schema": schema}}}

    def _body(self, messages: list[dict], think: str) -> dict:
        """The request, for the API of the provider."""
        return self._ollama_body(messages, think) if self.provider == "ollama" else self._openai_body(messages, think)

    def _ollama_body(self, messages: list[dict], think: str) -> dict:
        """The request for the Ollama native API; think: false/true, or low/medium/high for gpt-oss (which cannot
        turn reasoning off: low is the least)."""
        options = {"temperature": self.temperature, "seed": self.seed, "num_predict": self.max_tokens or -1,
                   "top_p": self.top_p, "top_k": self.top_k}
        options |= {"num_ctx": self.num_ctx} if self.num_ctx else {}  # NUM_CTX=0: the server's default (Ollama 0.40.11: the model's maximum)
        body = {"model": self.model, "messages": messages, "stream": False, "options": options}
        return body | ({"think": {"false": False, "true": True}.get(think, think)} if think else {})

    def _openai_body(self, messages: list[dict], think: str) -> dict:
        """The request for an OpenAI-compatible API."""
        body = {"model": self.model, "messages": messages, "temperature": self.temperature, "seed": self.seed, "top_p": self.top_p}
        body |= {"max_tokens": self.max_tokens} if self.max_tokens else {}
        return body | ({"reasoning_effort": think} if think in ("low", "medium", "high") else {})

    def _send(self, url: str, body: dict) -> dict | None:
        """The JSON answer of the server: streamed from Ollama (the same answer, with progress events while it comes),
        in one piece from an OpenAI-compatible server; None when it does not answer within the timeout. When the server
        fails (server_failed: the connection lost, a 5xx answer, an error in the stream) the call is sent again after
        each wait of SERVER_RETRIES; then the error is raised (the run crashes)."""
        for wait in (*SERVER_RETRIES, None):
            try:
                return self._stream(url, body) if self.provider == "ollama" and self.stream != "0" else self._post(url, body)
            except RejectedToolCall:
                raise  # not a fault of the server: sent again, the same call comes back broken
            except (httpx.TransportError, httpx.HTTPStatusError, RuntimeError) as e:
                said = server_said(e)
                if wait is None or not server_failed(e):
                    if said:
                        log.error("the LLM server failed, it said: %s", said)
                    raise
                log.warning("the LLM server failed (%s)%s: asked again in %d s", str(e)[:200], f", it said: {said}" if said else "", wait)
                progress.step("llm", f"the LLM server failed ({str(e)[:120]}){f', it said: {said[:300]}' if said else ''}: asked again in {wait} s", status="waiting")
                time.sleep(wait)

    def _stream(self, url: str, body: dict) -> dict | None:
        """The answer of the Ollama native API, streamed and put together as the API gives it in one piece ({message,
        done_reason, prompt_eval_count, eval_count}); every STREAM_EVERY seconds a progress event says how far the
        LLM is (tokens so far, reasoning or answer, its last words). None after self.timeout seconds in all."""
        start, parts = time.time(), {"content": [], "thinking": [], "tool_calls": []}
        told, tokens, last = start, 0, {}
        try:
            with httpx.stream("POST", url, json=body | {"stream": True}, headers=self._headers(), timeout=self.timeout) as response:
                if response.status_code >= 400:
                    response.read()
                    unread_call(response)
                    response.raise_for_status()
                for line in response.iter_lines():
                    chunk = json.loads(line) if line.strip() else {}
                    if "error" in chunk and unreadable(str(chunk["error"])):
                        partial = {"role": "assistant", "content": "".join(parts["content"])}
                        raise RejectedToolCall(str(chunk["error"]), partial | ({"thinking": "".join(parts["thinking"])} if parts["thinking"] else {}))
                    if "error" in chunk:
                        raise RuntimeError(f"the LLM server answered: {chunk['error']}")
                    tokens += self._take(chunk.get("message") or {}, parts, tokens == 0, start)
                    last = chunk if chunk.get("done") else last
                    if time.time() - told >= STREAM_EVERY:
                        told = streaming(parts, tokens, start)
                    if time.time() - start > self.timeout:
                        raise httpx.ReadTimeout("over the timeout in all")
            streaming(parts, tokens, start)  # the text that came after the last event
        except httpx.TimeoutException:
            return self._timed_out()
        self.calls += 1
        message = {"role": "assistant", "content": "".join(parts["content"])}
        message |= {"thinking": "".join(parts["thinking"])} if parts["thinking"] else {}
        return last | {"message": message | ({"tool_calls": parts["tool_calls"]} if parts["tool_calls"] else {})}

    @staticmethod
    def _take(part: dict, parts: dict, first: bool, start: float) -> int:
        """Add a streamed piece of the message to parts; 1 when it holds a token (the first one is told)."""
        for key in ("content", "thinking"):
            if part.get(key):
                parts[key].append(part[key])
        parts["tool_calls"] += part.get("tool_calls") or []
        found = bool(part.get("content") or part.get("thinking") or part.get("tool_calls"))
        if found and first:
            progress.step("llm", f"the LLM started answering after {progress.since(start)} s (queue and reading of the prompt)",
                          status="streaming", tokens=0)
        return int(found)

    def _post(self, url: str, body: dict) -> dict | None:
        """The JSON answer of the server; None when it does not answer within the timeout (the call counts)."""
        try:
            response = httpx.post(url, json=body, headers=self._headers(), timeout=self.timeout)
        except httpx.TimeoutException:
            return self._timed_out()
        unread_call(response)
        response.raise_for_status()
        self.calls += 1
        return response.json()

    def _timed_out(self) -> None:
        """A call without answer: it counts, as an empty answer."""
        log.warning("the LLM did not answer within %.0f s: the call counts as an empty answer", self.timeout)
        self.calls += 1

    def _message(self, data: dict) -> dict:
        """The assistant message of an answer; counts its tokens and warns when it was cut."""
        ollama = self.provider == "ollama"
        used = data.get("usage") or {}
        read, generated = (data.get("prompt_eval_count", 0), data.get("eval_count", 0)) if ollama else (used.get("prompt_tokens", 0), used.get("completion_tokens", 0))
        self.tokens += read + generated if ollama else used.get("total_tokens", read + generated)
        message, reason = (data["message"], data.get("done_reason")) if ollama else (data["choices"][0]["message"], data["choices"][0].get("finish_reason"))
        self.cut = reason == "length"
        empty = not (message.get("content") or "").strip() and not message.get("tool_calls")
        self.counted = {"read": read, "generated": generated, "cut": self.cut, "empty": empty}
        if self.cut:
            limit = f"MAX_TOKENS={self.max_tokens}" if self.max_tokens else "the server limit or a full context (NUM_CTX)"
            log.warning("the LLM answer was cut by %s, reasoning included", limit)
        if empty:
            log.warning("empty LLM answer: done_reason %s, %s tokens generated, %s of prompt, %d characters of reasoning, "
                        "stream ended %s", reason, data.get("eval_count"), data.get("prompt_eval_count"),
                        len(message.get("thinking") or message.get("reasoning_content") or ""), "with done" if data.get("done") else "without done")
        return message

    def note(self, kind: str, seconds: float, **found) -> None:
        """A record of usage: a call of the LLM (kind llm) or work the caller timed (a tool, a run), with the tag."""
        self.usage.append(self.tag | {"kind": kind, "seconds": round(seconds, 2)} | found)

    @contextmanager
    def timed(self, kind: str, **found):
        """Time a piece of work of the caller (note) under the tag of now."""
        start = time.time()
        try:
            yield
        finally:
            self.note(kind, time.time() - start, **found)

    @contextmanager
    def tagged(self, **tag):
        """The calls of a while under tag (added to the tag of now), then the tag before."""
        before = self.tag
        self.tag = before | tag
        try:
            yield self
        finally:
            self.tag = before

    def _sampling(self) -> dict:
        """top_p and top_k, for the cache key and record."""
        return {"top_p": self.top_p, "top_k": self.top_k}

    def _url(self, ollama_path: str, openai_path: str) -> str:
        """The URL of an endpoint of the server: Ollama native API, else OpenAI-compatible."""
        base = self.base_url.rstrip("/")
        return base.removesuffix("/v1") + ollama_path if self.provider == "ollama" else base + openai_path

    def _headers(self) -> dict:
        """Bearer header, unless the key is the Ollama placeholder."""
        return {"Authorization": f"Bearer {self.api_key}"} if self.api_key and self.api_key != "ollama" else {}
