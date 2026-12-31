"""Ask the LLM: the Ollama native API or any OpenAI-compatible endpoint.

Usage: every call adds a record to LLM.usage (tag, tokens, seconds, cut or empty), shared by the copies of an LLM;
support/stats.py sums it.
prompt(role, part, **fill) reads core/prompts/<role>/<part>.md, or core/prompts/<role>/parts/<part>.md (the small ones)."""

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
    "model": ("MODEL_NAME", "qwen3.8:27b", "the model"),
    "base_url": ("PROVIDER_BASE_URL", "http://localhost:11434", "the URL of the LLM server"),
    "api_key": ("PROVIDER_API_KEY", "ollama", "the key of the LLM server"),
    "temperature": ("TEMPERATURE", "", "sampling temperature (empty: that of the model's family, SAMPLING)"),
    "top_p": ("TOP_P", "", "sampling top_p (empty: the same)"),
    "top_k": ("TOP_K", "", "sampling top_k (empty: the same)"),
    "num_ctx": ("NUM_CTX", "131072", "context window of Ollama, in tokens"),
    "timeout": ("LLM_TIMEOUT", "600", "seconds an answer may take"),
    "max_tokens": ("MAX_TOKENS", "0", "tokens of an answer, reasoning included (0: no limit, only LLM_TIMEOUT)"),
    "think": ("THINK", "high", "reasoning: true, false, low, medium, high (empty: the model's)"),
    "think_apart": ("THINK_APART", "auto", "the reasoning of a turn under a JSON schema asked apart, without the schema, then the answer under it: auto (when a question at the start finds that the model does not reason under a schema), 1 always, 0 never"),
    "seed": ("SEED", "0", "seed of the sampling"),
    "stream": ("LLM_STREAM", "1", "0: the server answers in one piece, without progress and without limits on the reasoning"),
}

# The sampling its makers advise for each family of models, by how its name starts; a model of no family here keeps the sampling of its server.
# TEMPERATURE, TOP_P and TOP_K, when set, come first.
SAMPLING = {"qwen": {"temperature": 0.6, "top_p": 0.95, "top_k": 20}, "gpt-oss": {"temperature": 1.0, "top_p": 1.0}}
EXTRAS = ("top_k", "chat_template_kwargs", "stream_options")  # what a request to an OpenAI-compatible server has beyond the API every one takes


REASONING_SHARE = 3 / 2  # characters of reasoning sent back, for each token of the context (about 4 characters a token: 40% of it)
STREAM_EVERY = 4  # seconds between two progress events of a streamed answer


# The question asked at the start to see where the model reasons (find_reasoning): of no problem, and it needs some thought
PROBE = ('Three boxes are labelled apples, oranges and mixed, and every label is wrong. You take one fruit from the box labelled mixed: it is an apple. '
         'What does each box hold? Think it through, then answer with one JSON object: {"answer": "..."}.')
PROBE_SCHEMA = {"type": "object", "properties": {"answer": {"type": "string"}}, "required": ["answer"]}


SERVER_RETRIES = (30, 120, 300)  # seconds waited before sending a call again after a server failure


UNREADABLE = ("error parsing tool call", "XML syntax error")  # Ollama could not read a tool call, as JSON or as XML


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


FIELD = re.compile(r"\{(\w+)\}")  # {name} in a prompt: another file of the role, or a value given


def prompt(role: str, part: str = "system", **fill) -> str:
    """A prompt: core/prompts/<role>/<part>.md, or the same in its folder parts/ (the small ones), read at every call.
    {name} becomes the file <name>.md of the role when fill[name] is true (else nothing), fill[name] when it is text; other
    braces stay."""
    def file(name: str) -> Path:
        main = PROMPTS / role / f"{name}.md"
        return main if main.exists() else PROMPTS / role / "parts" / f"{name}.md"

    def filled(text: str) -> str:
        def one(m):
            name = m.group(1)
            if file(name).exists():
                return filled(file(name).read_text(encoding="utf-8")) if fill.get(name) else ""
            if name in fill and not isinstance(fill[name], bool):
                return str(fill[name])
            return m.group(0)
        return FIELD.sub(one, text)
    return filled(file(part).read_text(encoding="utf-8"))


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
    model: str = "qwen3.8:27b"
    base_url: str = "http://localhost:11434"
    api_key: str = "ollama"
    temperature: float | None = None  # with top_p and top_k: None, that of the model's family (sampling)
    top_p: float | None = None
    top_k: int | None = None
    num_ctx: int = 131072
    timeout: float = 600.0
    max_tokens: int = 0  # tokens of an answer, reasoning included (0: no limit)
    think: str = "high"
    think_apart: str = "auto"
    reasons_apart: bool = False  # it reasons only without a schema: found at the start (find_reasoning)
    apart: bool = False  # this call reasons without its schema, and stops where the answer begins
    seed: int = 0
    stream: str = "1"  # "0" (LLM_STREAM=0, --no-stream): the server answers in one piece, without progress events while it comes
    tokens: int = 0
    calls: int = 0
    cut: bool = False  # the last answer was cut: by MAX_TOKENS or by the server, reasoning included, or its reasoning by most or until (chat)
    tag: dict = field(default_factory=dict)  # what the calls are for now ({"where": "direct", "state": "WRITE"}), in their usage
    usage: list = field(default_factory=list)  # a record per call and per timed work (note), shared by the copies
    plain: bool = False  # the OpenAI-compatible server refused EXTRAS: they are no longer sent
    counted: dict = field(default_factory=dict)  # the tokens of the last answer, read and generated (_message)

    @classmethod
    def from_env(cls) -> "LLM":
        """Settings from the environment (ENV: field -> variable, default, meaning)."""
        kinds = {"temperature": float, "top_p": float, "top_k": int}
        given = {name: env(var, default) for name, (var, default, _) in ENV.items()}
        return cls(**{name: kinds.get(name, type(getattr(cls, name)))(value) for name, value in given.items() if value or name not in kinds})

    @property
    def sampling(self) -> dict:
        """The sampling of the calls: what is set, else that of the model's family (SAMPLING); what neither says is left to the server."""
        name = self.model.rsplit("/", 1)[-1].lower()
        family = next((found for start, found in SAMPLING.items() if name.startswith(start)), {})
        return family | {k: v for k in ("temperature", "top_p", "top_k") if (v := getattr(self, k)) is not None}

    def chat(self, messages: list[dict], think: str | None = None, schema: dict | None = None, most: int = 0,
             until: Callable[[str], object] | None = None) -> dict:
        """One turn: the assistant message; without content on a timeout, with the reasoning streamed until then. think overrides THINK; schema: the JSON schema the
        answer follows; most: the tokens of reasoning after which it is stopped, without content (0: no limit); until: the same, once it is true of the reasoning so far, asked at every new
        line (both only when streamed: LLM_STREAM)."""
        think = self.think if think is None else think
        self.apart = bool(schema) and self.reasons_apart and self.stream != "0" and think not in ("", "false")
        messages = with_reasoning_within(messages, REASONING_SHARE * (self.num_ctx or 131072))
        self.cut = False
        schema = None if self.apart else schema
        start = time.time()
        self.counted = {"timeout": True}
        try:
            data = self._send(self._url("/api/chat", "/chat/completions"), self._body(messages, think) | self._format(schema), most, until)
        except RejectedToolCall as e:
            self.note("llm", time.time() - start, reasoning=think not in ("", "false"), rejected=True)
            return self._rejected(e)
        if data and "timed_out" in data:
            message = data["timed_out"]
            self.tokens += data["tokens"]
            self.counted |= {"generated": data["tokens"]}
        elif data and "stopped" in data:
            message, self.cut = data["stopped"], not data.get("answering")
            self.tokens += data["tokens"]
            self.counted = {"generated": data["tokens"], "cut": self.cut, "empty": True}  # the server does not say what it read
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

    def find_reasoning(self) -> None:
        """At the start, once: does the model reason when its answer must follow a JSON schema? PROBE is asked under one; when the answer
        begins without any reasoning, it is asked without: if it reasons there, its reasoning will be asked apart (reasons_apart).
        Only the first token is waited for; nothing is counted. A server that fails here changes nothing."""
        self.reasons_apart = self.think_apart == "1"
        if self.think_apart != "auto" or self.stream == "0" or self.think == "false":
            return
        try:
            self.reasons_apart = not self._begins_reasoning(PROBE_SCHEMA) and self._begins_reasoning(None)
        except (httpx.HTTPError, RuntimeError, ValueError) as e:
            log.warning("could not find out whether %s reasons under a JSON schema (%s): asked as always", self.model, str(e)[:200])
            return
        log.info("%s %s", self.model, "does not reason under a JSON schema: its reasoning is asked apart, then the answer" if self.reasons_apart
                 else "is asked for reasoning and answer together")

    def _begins_reasoning(self, schema: dict | None) -> bool:
        """True when the first token of the answer to PROBE is of reasoning."""
        url = self._url("/api/chat", "/chat/completions")
        body = self._body([{"role": "user", "content": PROBE}], self.think or "true") | self._format(schema) | {"stream": True}
        with httpx.stream("POST", url, json=body, headers=self._headers(), timeout=self.timeout) as response:
            if response.status_code >= 400:
                response.read()
                response.raise_for_status()
            for line in response.iter_lines():
                chunk = self._chunk(line)
                if "error" in chunk:
                    raise RuntimeError(chunk["error"])
                message = chunk.get("message") or {}
                if message.get("thinking") or message.get("content") or message.get("tool_calls"):
                    return bool(message.get("thinking"))
        return False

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
        """The request for the Ollama native API; think: false/true, or low/medium/high (some models cannot turn it off)."""
        options = self.sampling | {"seed": self.seed, "num_predict": self.max_tokens or -1}
        options |= {"num_ctx": self.num_ctx} if self.num_ctx else {}  # NUM_CTX=0: the server's default (Ollama 0.40.11: the model's maximum)
        body = {"model": self.model, "messages": messages, "stream": False, "options": options}
        return body | ({"think": {"false": False, "true": True}.get(think, think)} if think else {})

    def _openai_body(self, messages: list[dict], think: str) -> dict:
        """The request for an OpenAI-compatible API. The reasoning of the messages is sent back as reasoning_content, as Ollama
        has it in thinking; think false turns the reasoning off by the chat template (vLLM, SGLang)."""
        sent = [{("reasoning_content" if k == "thinking" else k): v for k, v in m.items()} for m in messages]
        body = {"model": self.model, "messages": sent, "seed": self.seed} | self.sampling
        body |= {"chat_template_kwargs": {"enable_thinking": False}} if think == "false" else {}
        body |= {"stream_options": {"include_usage": True}} if self.stream != "0" else {}
        body = {k: v for k, v in body.items() if not (self.plain and k in EXTRAS)}
        body |= {"max_tokens": self.max_tokens} if self.max_tokens else {}
        return body | ({"reasoning_effort": think} if think in ("low", "medium", "high") else {})

    def _send(self, url: str, body: dict, most: int = 0, until: Callable[[str], object] | None = None) -> dict | None:
        """The JSON answer of the server, streamed (LLM_STREAM); None on a timeout. A server failure is retried after each
        wait of SERVER_RETRIES, then raised."""
        for wait in (*SERVER_RETRIES, None):
            try:
                return self._asked(url, body, most, until)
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

    def _asked(self, url: str, body: dict, most: int, until: Callable[[str], object] | None) -> dict | None:
        """The answer, streamed or in one piece; a request an OpenAI-compatible server refuses is sent again, once, without EXTRAS."""
        def ask(sent: dict) -> dict | None:
            return self._stream(url, sent, most, until) if self.stream != "0" else self._post(url, sent)
        try:
            return ask(body)
        except httpx.HTTPStatusError as e:
            extras = [k for k in EXTRAS if k in body]
            if self.provider == "ollama" or e.response.status_code not in (400, 422) or not extras:
                raise
            log.warning("the LLM server refused the request (%s): sent again without %s", server_said(e)[:200], ", ".join(extras))
            answer = ask({k: v for k, v in body.items() if k not in EXTRAS})
            self.plain = True  # they were the reason
            return answer

    def _chunk(self, line: str) -> dict:
        """A line of a streamed answer in the form of Ollama's: message (content, thinking, tool_calls), error, done, done_reason and
        the tokens; {} for a line that says nothing."""
        if self.provider == "ollama":
            return json.loads(line) if line.strip() else {}
        data = line.removeprefix("data:").strip()
        if not line.startswith("data:") or not data or data == "[DONE]":
            return {}
        found = json.loads(data)
        if "error" in found:
            error = found["error"]
            return {"error": error.get("message", error) if isinstance(error, dict) else error}
        choice, used = (found.get("choices") or [{}])[0], found.get("usage") or {}
        delta = choice.get("delta") or {}
        chunk = {"message": {"content": delta.get("content"), "thinking": delta.get("reasoning_content") or delta.get("reasoning"),
                             "tool_calls": delta.get("tool_calls")}}
        chunk |= {"done": True, "done_reason": choice["finish_reason"]} if choice.get("finish_reason") else {}
        return chunk | ({"done": True, "prompt_eval_count": used.get("prompt_tokens", 0), "eval_count": used.get("completion_tokens", 0)} if used else {})

    def _stream(self, url: str, body: dict, most: int = 0, until: Callable[[str], object] | None = None) -> dict | None:
        """The streamed answer, put together as one, in the form of Ollama's; a progress event every STREAM_EVERY seconds. After the
        timeout, {"timed_out": message, "tokens": those streamed}: no content, and as reasoning all that was streamed (None when nothing was).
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
                    chunk = self._chunk(line)
                    if "error" in chunk and unreadable(str(chunk["error"])):
                        partial = {"role": "assistant", "content": "".join(parts["content"])}
                        raise RejectedToolCall(str(chunk["error"]), partial | ({"thinking": "".join(parts["thinking"])} if parts["thinking"] else {}))
                    if "error" in chunk:
                        raise RuntimeError(f"the LLM server answered: {chunk['error']}")
                    tokens += self._take(chunk.get("message") or {}, parts, tokens == 0, start)
                    last = last | chunk if chunk.get("done") else last
                    if time.time() - told >= STREAM_EVERY:
                        told = streaming(parts, tokens, start)
                    thinking = not parts["content"] and not parts["tool_calls"]
                    if self.apart and not thinking:  # the reasoning is over: the answer is asked under the schema
                        self.calls += 1
                        return {"stopped": {"role": "assistant", "content": "", "thinking": "".join(parts["thinking"])},
                                "tokens": len(parts["thinking"]), "answering": True}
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
            return {"timed_out": {"role": "assistant", "content": "", "thinking": thought}, "tokens": tokens} if thought else None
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
        for call in part.get("tool_calls") or []:
            if call.get("index") is not None and "function" in call and isinstance(call["function"].get("arguments", ""), str):  # a piece of a call (OpenAI)
                same = next((c for c in parts["tool_calls"] if c.get("index") == call["index"]), None)
                if same:
                    same["function"]["arguments"] = same["function"].get("arguments", "") + call["function"].get("arguments", "")
                    continue
                call = call | {"function": dict(call["function"])}
            parts["tool_calls"].append(call)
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
        ollama = "message" in data  # Ollama's form, and that of every streamed answer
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
