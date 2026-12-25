"""Ask the LLM: the Ollama native API or any OpenAI-compatible endpoint.

Usage: every call adds a record to LLM.usage (tag, tokens, seconds, cut or empty), shared by the copies of an LLM;
support/stats.py sums it.
prompt(role, part, **fill) reads core/prompts/<role>/<part>.md."""

import json
import logging
import os
import re
import time
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

import httpx

from support import progress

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
    "num_ctx": ("NUM_CTX", "131072", "context window of Ollama, in tokens"),
    "timeout": ("LLM_TIMEOUT", "600", "seconds an answer may take"),
    "max_tokens": ("MAX_TOKENS", "0", "tokens of an answer, reasoning included (0: no limit, only LLM_TIMEOUT)"),
    "think": ("THINK", "high", "reasoning: true, false, low, medium, high (empty: the model's)"),
    "seed": ("SEED", "0", "seed of the sampling"),
    "stream": ("LLM_STREAM", "1", "0: Ollama answers in one piece, without progress"),
}


REASONING_SHARE = 3 / 2  # characters of reasoning sent back, for each token of the context (about 4 characters a token: 40% of it)
STREAM_EVERY = 4  # seconds between two progress events of a streamed answer


SERVER_RETRIES = (30, 120, 300)  # seconds waited before sending a call again after a server failure


UNREADABLE = ("error parsing tool call", "XML syntax error")  # Ollama could not read a tool call: gpt-oss's JSON, qwen's XML


def unreadable(error: str) -> bool:
    """True when an error of the server says it could not read a tool call of the LLM."""
    return any(text in error for text in UNREADABLE)


class RejectedToolCall(RuntimeError):
    """The server could not read a tool call, so nothing ran: raw, the arguments as written ("" when not given); why,
    the server's reason; partial, the message streamed before. Never sent again as it is: it comes back broken."""

    def __init__(self, error: str, partial: dict):
        super().__init__(f"the LLM server answered: {error}")
        found = re.search(r"raw='(.*)', err=(.*)$", error, re.S)
        self.raw, self.why = (found.group(1), found.group(2).strip()) if found else ("", error)
        self.partial = partial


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
    """Whether the error comes from the server (connection lost or refused, 5xx, a broken stream), not the call."""
    if isinstance(error, httpx.HTTPStatusError):
        return error.response.status_code >= 500
    return isinstance(error, httpx.TransportError) or str(error).startswith("the LLM server answered")


def streaming(parts: dict, tokens: int, start: float) -> float:
    """A progress event on a streamed answer: tokens, rate, reasoning or answer, its last words; thought and wrote,
    what came since the last event. The time it was sent."""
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
    """A prompt: core/prompts/<role>/<part>.md, read at every call. {name} becomes the file <name>.md of the role when
    fill[name] is true (else nothing), fill[name] when it is text, clingo.md for {clingo}; other braces stay."""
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


def with_reasoning_within(messages: list[dict], limit: int) -> list[dict]:
    """The messages as sent: with their reasoning, from the last one back, up to limit characters in all (the server puts
    it into the prompt); the older ones go without. The last reasoning always stays."""
    sent, used = [], 0
    for m in reversed(messages):
        size = len(m.get("thinking") or m.get("reasoning_content") or "")
        if size and used and used + size > limit:
            used = limit  # none older either
            m = {k: v for k, v in m.items() if k not in ("thinking", "reasoning_content")}
        else:
            used += size
        sent.append(m)
    return sent[::-1]


def env(name: str, default: str) -> str:
    """An environment variable without its # comment, else the default."""
    return os.getenv(name, default).split("#")[0].strip() or default


@dataclass
class LLM:
    """Connection settings and the tokens used so far."""

    provider: str = "ollama"
    model: str = "gpt-oss:20b"
    base_url: str = "http://localhost:11434"
    api_key: str = "ollama"
    temperature: float = 0.6  # with top_p and top_k: the sampling Qwen advises with reasoning (greedy decoding degrades it);
    # 1.0 (the parameters of qwen3.8:27b on Ollama) was tried on 2026-12-22 and was worse (docs/pipeline.md)
    top_p: float = 0.95
    top_k: int = 20
    num_ctx: int = 131072
    timeout: float = 600.0
    max_tokens: int = 0  # tokens of an answer, reasoning included (0: no limit)
    think: str = "high"
    seed: int = 0
    stream: str = "1"  # "0" (LLM_STREAM=0, --no-stream): Ollama answers in one piece, without progress events while it comes
    tokens: int = 0
    calls: int = 0
    cut: bool = False  # the last answer was cut: by MAX_TOKENS or by the server, reasoning included, or its reasoning by most or until (chat)
    tag: dict = field(default_factory=dict)  # what the calls are for now ({"where": "direct", "state": "WRITE"}), in their usage
    usage: list = field(default_factory=list)  # a record per call and per timed work (note), shared by the copies
    counted: dict = field(default_factory=dict)  # the tokens of the last answer, read and generated (_message)

    @classmethod
    def from_env(cls) -> "LLM":
        """Settings from the environment (ENV: field -> variable, default, meaning)."""
        return cls(**{name: type(getattr(cls, name))(env(var, default)) for name, (var, default, _) in ENV.items()})

    def chat(self, messages: list[dict], think: str | None = None, schema: dict | None = None, most: int = 0,
             until: Callable[[str], object] | None = None) -> dict:
        """One turn: the assistant message; without content on a timeout, with the reasoning streamed until then. think overrides THINK; schema: the JSON schema the
        answer follows; most: the tokens of reasoning after which it is stopped, without content (0: no limit); until: the same, once it is true of the reasoning so far, asked at every new
        line (both only streamed from Ollama)."""
        think = self.think if think is None else think
        messages = with_reasoning_within(messages, REASONING_SHARE * (self.num_ctx or 131072))
        self.cut = False
        start = time.time()
        self.counted = {"timeout": True}
        try:
            data = self._send(self._url("/api/chat", "/chat/completions"), self._body(messages, think) | self._format(schema), most, until)
        except RejectedToolCall as e:
            self.note("llm", time.time() - start, reasoning=think not in ("", "false"), rejected=True)
            return self._rejected(e)
        if data and "timed_out" in data:
            message = data["timed_out"]
        elif data and "stopped" in data:
            message, self.cut = data["stopped"], True
            self.tokens += data["tokens"]
            self.counted = {"generated": data["tokens"], "cut": True, "empty": True}  # the server does not say what it read
        else:
            message = self._message(data) if data else {"role": "assistant", "content": ""}
        self.note("llm", time.time() - start, reasoning=think not in ("", "false"), **self.counted)
        return message

    def _rejected(self, error: RejectedToolCall) -> dict:
        """The turn whose tool call the server could not read: the message without it ("rejected": the LLM is asked
        again)."""
        self.calls += 1
        log.warning("a tool call the server could not read (%s): the LLM is asked again", error.why[:200])
        return error.partial | {"rejected": error.why}

    def _format(self, schema: dict | None) -> dict:
        """The part of a request that asks for an answer in the form of a JSON schema (none without schema)."""
        if not schema:
            return {}
        if self.provider == "ollama":
            return {"format": schema}
        return {"response_format": {"type": "json_schema", "json_schema": {"name": "answer", "schema": schema}}}

    def _body(self, messages: list[dict], think: str) -> dict:
        """The request, for the API of the provider."""
        if self.provider == "ollama":
            return self._ollama_body(messages, think)
        return self._openai_body(messages, think)

    def _ollama_body(self, messages: list[dict], think: str) -> dict:
        """The request for the Ollama native API; think: false/true, or low/medium/high (gpt-oss cannot turn it off)."""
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

    def _send(self, url: str, body: dict, most: int = 0, until: Callable[[str], object] | None = None) -> dict | None:
        """The JSON answer of the server, streamed from Ollama; None on a timeout. A server failure is retried after each
        wait of SERVER_RETRIES, then raised."""
        for wait in (*SERVER_RETRIES, None):
            try:
                return self._stream(url, body, most, until) if self.provider == "ollama" and self.stream != "0" else self._post(url, body)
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

    def _stream(self, url: str, body: dict, most: int = 0, until: Callable[[str], object] | None = None) -> dict | None:
        """The streamed answer of Ollama, put together as one; a progress event every STREAM_EVERY seconds. After the
        timeout, {"timed_out": message}: no content, and as reasoning all that was streamed (None when nothing was).
        After most tokens of reasoning with no answer begun, or once until is true of it, {"stopped": message, "tokens": those of the reasoning}, the same: closing the stream stops the server."""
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
                    thinking = not parts["content"] and not parts["tool_calls"]
                    line = "\n" in ((chunk.get("message") or {}).get("thinking") or "")
                    if thinking and (most and len(parts["thinking"]) >= most or until and line and until("".join(parts["thinking"]))):
                        streaming(parts, tokens, start)
                        self.calls += 1
                        return {"stopped": {"role": "assistant", "content": "", "thinking": "".join(parts["thinking"])},
                                "tokens": len(parts["thinking"])}
                    if time.time() - start > self.timeout:
                        raise httpx.ReadTimeout("over the timeout in all")
            streaming(parts, tokens, start)  # the text that came after the last event
        except httpx.TimeoutException:
            self._timed_out()
            thought = "\n".join(t for t in ("".join(parts["thinking"]), "".join(parts["content"])) if t.strip())  # an answer cut is a thought
            return {"timed_out": {"role": "assistant", "content": "", "thinking": thought}} if thought else None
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
        """The assistant message of an answer; counts its tokens and warns when it is empty."""
        ollama = self.provider == "ollama"
        used = data.get("usage") or {}
        read, generated = (data.get("prompt_eval_count", 0), data.get("eval_count", 0)) if ollama else (used.get("prompt_tokens", 0), used.get("completion_tokens", 0))
        self.tokens += read + generated if ollama else used.get("total_tokens", read + generated)
        message, reason = (data["message"], data.get("done_reason")) if ollama else (data["choices"][0]["message"], data["choices"][0].get("finish_reason"))
        self.cut = reason == "length"
        empty = not (message.get("content") or "").strip() and not message.get("tool_calls")
        self.counted = {"read": read, "generated": generated, "cut": self.cut, "empty": empty}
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

    def _url(self, ollama_path: str, openai_path: str) -> str:
        """The URL of an endpoint of the server: Ollama native API, else OpenAI-compatible."""
        base = self.base_url.rstrip("/")
        return base.removesuffix("/v1") + ollama_path if self.provider == "ollama" else base + openai_path

    def _headers(self) -> dict:
        """Bearer header, unless the key is the Ollama placeholder."""
        return {"Authorization": f"Bearer {self.api_key}"} if self.api_key and self.api_key != "ollama" else {}
