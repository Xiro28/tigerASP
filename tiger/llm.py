"""The LLM: an Ollama server (its native API), or an OpenAI-compatible endpoint (vLLM, llama.cpp, OpenRouter, ...),
asked for one JSON object under a schema (structured outputs).

Settings, from the environment or a .env file (the one in the current folder or above it, as for the rest of the
repository; TIGER_* first, then the names the rest of the repository uses):

    TIGER_PROVIDER / PROVIDER                     ollama (its native API, where the context size can be set), or
                                                  openai (any OpenAI-compatible endpoint, with json_schema output)
    TIGER_MODEL / MODEL_NAME                      the model (default gpt-oss:20b)
    TIGER_OLLAMA_URL / TIGER_BASE_URL / PROVIDER_BASE_URL
                                                  the server: Ollama's without /v1 (default http://localhost:11434),
                                                  an OpenAI-compatible one with it (https://host/v1)
    TIGER_OLLAMA_KEY / TIGER_API_KEY / PROVIDER_API_KEY
                                                  sent as a Bearer key, when the server wants one
    TIGER_THINK / THINK                           reasoning: true, false, low, medium, high (default: the model's);
                                                  on openai, low/medium/high is sent as reasoning_effort
    TIGER_THINK_<ACTION>                          the same, for one action only: DECIDE, ENCODE, REFINE, COMPOSE,
                                                  DECOMPOSE, EXAMPLES (default: TIGER_THINK; DECIDE: false, as a
                                                  choice among a few steps does not need reasoning, and with it a
                                                  decision took up to 9 minutes)
    TIGER_TEMPERATURE / TEMPERATURE               (default 0.6)
    TIGER_TOP_P / TOP_P, TIGER_TOP_K / TOP_K      (default: the model's)
    TIGER_NUM_CTX / NUM_CTX                       context window in tokens (default 65536)
    TIGER_MAX_TOKENS / MAX_TOKENS                 tokens of an answer, reasoning included (default 32768; 0: no cap)
    TIGER_LLM_TIMEOUT / LLM_TIMEOUT               seconds for an answer (default 900)
    TIGER_SEED / SEED                             (default: none)
    TIGER_PRESENCE_PENALTY / PRESENCE_PENALTY     against repetition (default: the model's); an answer caught
                                                  repeating itself is stopped and asked again once with 1.5
"""

import json
import os
import time
from dataclasses import dataclass, field
from typing import Callable

import httpx
from dotenv import find_dotenv, load_dotenv


def _env(*names: str, default: str = "") -> str:
    for name in names:
        value = os.environ.get(name, "").strip()
        if value:
            return value
    return default


def _think(value: str):
    lowered = value.lower()
    if lowered in ("", "default"):
        return None
    if lowered in ("true", "1", "on", "yes"):
        return True
    if lowered in ("false", "0", "off", "no"):
        return False
    return lowered  # low, medium, high


ACTIONS = ("decide", "encode", "refine", "compose", "decompose", "examples")
THINK_DEFAULTS = {"decide": False}  # when TIGER_THINK_<ACTION> is not set


class LLMError(RuntimeError):
    pass


class Repeating(LLMError):
    """The answer was caught repeating the same line: a loop it would not leave before the token cap."""


LOOP_LINES = 6  # the same line this many times among the last 12 lines: a loop
LOOP_CHECK = 200  # look every this many tokens


LOOP_TAIL, LOOP_SPAN, LOOP_TIMES = 200, 4000, 3  # or: the last 200 characters 3 times in the last 4000


def repeating(text: str) -> str:
    """The text repeated in a loop at the end of text, if any: the same line again and again, or the same passage
    again and again with no line break."""
    lines = [line.strip() for line in text.splitlines() if len(line.strip()) > 15][-2 * LOOP_LINES:]
    for line in set(lines):
        if lines.count(line) >= LOOP_LINES:
            return line
    tail = text[-LOOP_TAIL:]
    if len(text) >= LOOP_SPAN and len(set(tail)) > 10 and text[-LOOP_SPAN:].count(tail) >= LOOP_TIMES:
        return " ".join(tail.split())
    return ""


@dataclass
class Settings:
    model: str
    url: str
    key: str = ""
    provider: str = "ollama"
    think: bool | str | None = None
    temperature: float = 0.6
    top_p: float | None = None
    top_k: int | None = None
    num_ctx: int = 65536
    max_tokens: int = 32768
    timeout: float = 900.0
    seed: int | None = None
    presence_penalty: float | None = None
    think_by_action: dict[str, bool | str | None] = field(default_factory=dict)

    def think_for(self, action: str | None):
        return self.think_by_action.get(action, self.think) if action else self.think

    @classmethod
    def from_env(cls, model: str | None = None) -> "Settings":
        load_dotenv(find_dotenv(usecwd=True))
        seed = _env("TIGER_SEED", "SEED")
        penalty = _env("TIGER_PRESENCE_PENALTY", "PRESENCE_PENALTY")
        top_p, top_k = _env("TIGER_TOP_P", "TOP_P"), _env("TIGER_TOP_K", "TOP_K")
        return cls(model=model or _env("TIGER_MODEL", "MODEL_NAME", default="gpt-oss:20b"),
                   url=_env("TIGER_OLLAMA_URL", "TIGER_BASE_URL", "PROVIDER_BASE_URL",
                            default="http://localhost:11434").rstrip("/"),
                   key=_env("TIGER_OLLAMA_KEY", "TIGER_API_KEY", "PROVIDER_API_KEY"),
                   provider=_env("TIGER_PROVIDER", "PROVIDER", default="ollama").strip().lower(),
                   think=_think(_env("TIGER_THINK", "THINK")),
                   temperature=float(_env("TIGER_TEMPERATURE", "TEMPERATURE", default="0.6")),
                   top_p=float(top_p) if top_p else None,
                   top_k=int(top_k) if top_k else None,
                   num_ctx=int(_env("TIGER_NUM_CTX", "NUM_CTX", default="65536")),
                   max_tokens=int(_env("TIGER_MAX_TOKENS", "MAX_TOKENS", default="32768")),
                   timeout=float(_env("TIGER_LLM_TIMEOUT", "LLM_TIMEOUT", default="900")),
                   seed=int(seed) if seed else None,
                   presence_penalty=float(penalty) if penalty else None,
                   think_by_action=THINK_DEFAULTS | {a: _think(os.environ[f"TIGER_THINK_{a.upper()}"]) for a in ACTIONS
                                                     if os.environ.get(f"TIGER_THINK_{a.upper()}", "").strip()})


@dataclass
class Conversation:
    """The messages of one task, kept to be saved (conversations/ of the node) and continued (a fix)."""
    messages: list[dict] = field(default_factory=list)
    calls: list[dict] = field(default_factory=list)  # per call: tokens, seconds
    sample: int = 0  # the sample this conversation is, of those asked at once: its seeds differ from the others'

    def dump(self) -> dict:
        return {"messages": self.messages, "calls": self.calls}


Progress = Callable[[str], None]  # receives a short status line while the answer comes


class Client:
    """What every server does: a JSON answer under a schema, asked again once when it is not one."""

    def __init__(self, settings: Settings):
        self.settings = settings

    @property
    def headers(self) -> dict:
        return {"Authorization": f"Bearer {self.settings.key}"} if self.settings.key else {}

    def check(self) -> str:
        raise NotImplementedError

    def _chat(self, conversation: "Conversation", schema: dict, progress: "Progress | None",
              penalty: float | None = None, action: str | None = None) -> dict:
        raise NotImplementedError

    def _stopped(self, conversation: "Conversation", start: float, tokens: int, content: list[str],
                 thinking: list[str], penalty) -> None:
        """Every LOOP_CHECK tokens: a loop it would not leave is stopped (Repeating)."""
        if tokens % LOOP_CHECK == 0 and (line := repeating("".join(thinking) + "".join(content))):
            conversation.calls.append({"model": self.settings.model, "seconds": round(time.monotonic() - start, 1),
                                       "tokens": tokens, "done_reason": "repeating", "presence_penalty": penalty})
            conversation.messages.append({"role": "assistant", "content": "".join(content),
                                          "thinking": "".join(thinking), "stopped": "repeating"})
            raise Repeating(f"the model repeats itself after {tokens} tokens: {line[:120]}")

    def ask(self, conversation: "Conversation", text: str, schema: dict, progress: "Progress | None" = None,
            system: str | None = None, action: str | None = None) -> dict:
        """Adds text as a user message, asks, and returns the answer as JSON under schema. A conversation starts with
        the system prompt. An answer that is not valid JSON is asked again once."""
        if system is not None and not conversation.messages:
            conversation.messages.append({"role": "system", "content": system})
        conversation.messages.append({"role": "user", "content": text})
        penalty = None
        for retry in range(2):
            try:
                message = self._chat(conversation, schema, progress, penalty, action)
            except Repeating:
                if retry == 1:
                    raise
                penalty = 1.5  # once more, with a penalty against repetition
                continue
            conversation.messages.append(message)
            answer = answer_of(message)
            if answer is not None:
                return answer
            if retry == 0:
                conversation.messages.append({"role": "user", "content": "That was not one JSON object under the schema. "
                                                                          "Answer again, only the JSON object."})
        raise LLMError("the model did not answer with a JSON object")


class Ollama(Client):
    def check(self) -> str:
        """'' when the server answers and has the model; else what is wrong."""
        if self.settings.provider != "ollama":
            return (f"PROVIDER={self.settings.provider}: this client speaks to an Ollama server; tiger speaks to "
                    "TIGER_PROVIDER=ollama or TIGER_PROVIDER=openai (an OpenAI-compatible endpoint)")
        if self.settings.url.endswith("/v1"):
            return (f"{self.settings.url} is an OpenAI-compatible endpoint: tiger needs the Ollama server's URL, "
                    "without /v1 (TIGER_OLLAMA_URL or PROVIDER_BASE_URL)")
        try:
            response = httpx.get(f"{self.settings.url}/api/tags", headers=self.headers, timeout=10)
            response.raise_for_status()
        except httpx.HTTPError as e:
            return f"the Ollama server at {self.settings.url} does not answer: {e}"
        names = {m["name"] for m in response.json().get("models", [])}
        model = self.settings.model
        if model not in names and f"{model}:latest" not in names:
            return f"the server at {self.settings.url} has no model {model}"
        return ""

    def _chat(self, conversation: Conversation, schema: dict, progress: Progress | None,
              penalty: float | None = None, action: str | None = None) -> dict:
        s = self.settings
        options = {"temperature": s.temperature, "num_ctx": s.num_ctx}
        if s.top_p is not None:
            options["top_p"] = s.top_p
        if s.top_k is not None:
            options["top_k"] = s.top_k
        if penalty is not None or s.presence_penalty is not None:
            options["presence_penalty"] = penalty if penalty is not None else s.presence_penalty
        if s.max_tokens > 0:
            options["num_predict"] = s.max_tokens
        if s.seed is not None:
            options["seed"] = s.seed + 1000 * conversation.sample + len(conversation.calls)
        body = {"model": s.model, "messages": [_sent(m) for m in conversation.messages if "stopped" not in m], "format": schema,
                "stream": True, "options": options}
        think = s.think_for(action)
        if think is not None:
            body["think"] = think
        start = time.monotonic()
        content, thinking, tokens, last = [], [], 0, {}
        try:
            with httpx.stream("POST", f"{s.url}/api/chat", json=body, headers=self.headers,
                              timeout=httpx.Timeout(s.timeout, connect=10)) as response:
                if response.status_code != 200:
                    response.read()
                    raise LLMError(f"Ollama answered {response.status_code}: {response.text[:300]}")
                for line in response.iter_lines():
                    if not line:
                        continue
                    part = json.loads(line)
                    if "error" in part:
                        raise LLMError(f"Ollama: {part['error']}")
                    message = part.get("message", {})
                    content.append(message.get("content", ""))
                    thinking.append(message.get("thinking", ""))
                    tokens += 1
                    if progress:
                        what = "writing" if message.get("content") else "thinking"
                        cap = f" of {s.max_tokens}" if s.max_tokens > 0 else ""
                        progress(f"{s.model}: {what}, {tokens}{cap} tokens, {time.monotonic() - start:.0f}s")
                    if time.monotonic() - start > s.timeout:
                        raise LLMError(f"no answer within {s.timeout:g}s")
                    self._stopped(conversation, start, tokens, content, thinking, options.get("presence_penalty"))
                    last = part
        except httpx.HTTPError as e:
            raise LLMError(f"the Ollama server at {s.url}: {e}") from None
        conversation.calls.append({"model": s.model, "seconds": round(time.monotonic() - start, 1),
                                   "prompt_tokens": last.get("prompt_eval_count"), "tokens": last.get("eval_count"),
                                   "done_reason": last.get("done_reason"), "think": think})
        message = {"role": "assistant", "content": "".join(content)}
        if any(thinking):
            message["thinking"] = "".join(thinking)
        if last.get("done_reason") == "length":  # cut: asking again would most likely be cut again
            conversation.messages.append(message)
            used = (last.get("prompt_eval_count") or 0) + (last.get("eval_count") or 0)
            limit = (f"the context window ({s.num_ctx} tokens, TIGER_NUM_CTX)" if used >= s.num_ctx
                     else f"the cap on an answer ({s.max_tokens} tokens, TIGER_MAX_TOKENS)")
            raise LLMError(f"the answer was cut after {last.get('eval_count')} tokens"
                           f"{' of reasoning' if not ''.join(content) else ''}: it reached {limit}")
        return message


class OpenAI(Client):
    """An OpenAI-compatible endpoint (/v1/chat/completions, streamed), with response_format json_schema."""

    def check(self) -> str:
        if not self.settings.url.rstrip("/").endswith("/v1"):
            return (f"{self.settings.url}: an OpenAI-compatible endpoint is given with its /v1 "
                    "(TIGER_BASE_URL or PROVIDER_BASE_URL)")
        try:
            response = httpx.get(f"{self.settings.url}/models", headers=self.headers, timeout=10)
            response.raise_for_status()
        except httpx.HTTPError as e:
            return f"the server at {self.settings.url} does not answer: {e}"
        names = {m.get("id") for m in response.json().get("data", [])}
        if names and self.settings.model not in names:
            return f"the server at {self.settings.url} has no model {self.settings.model}"
        return ""

    def body(self, conversation: "Conversation", schema: dict, penalty: float | None, action: str | None) -> dict:
        s = self.settings
        body = {"model": s.model, "messages": [_sent(m) for m in conversation.messages if "stopped" not in m],
                "stream": True, "stream_options": {"include_usage": True}, "temperature": s.temperature,
                "response_format": {"type": "json_schema", "json_schema": {"name": "answer", "schema": schema}}}
        if s.top_p is not None:
            body["top_p"] = s.top_p
        if s.max_tokens > 0:
            body["max_tokens"] = s.max_tokens
        if s.seed is not None:
            body["seed"] = s.seed + 1000 * conversation.sample + len(conversation.calls)
        if penalty is not None or s.presence_penalty is not None:
            body["presence_penalty"] = penalty if penalty is not None else s.presence_penalty
        think = s.think_for(action)
        if isinstance(think, str):
            body["reasoning_effort"] = think
        return body

    def _chat(self, conversation: "Conversation", schema: dict, progress: "Progress | None",
              penalty: float | None = None, action: str | None = None) -> dict:
        s = self.settings
        body = self.body(conversation, schema, penalty, action)
        start = time.monotonic()
        content, thinking, tokens, finish, usage = [], [], 0, None, {}
        try:
            with httpx.stream("POST", f"{s.url}/chat/completions", json=body, headers=self.headers,
                              timeout=httpx.Timeout(s.timeout, connect=10)) as response:
                if response.status_code != 200:
                    response.read()
                    raise LLMError(f"the server answered {response.status_code}: {response.text[:300]}")
                for line in response.iter_lines():
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    part = json.loads(data)
                    if "error" in part:
                        raise LLMError(f"the server: {part['error']}")
                    usage = part.get("usage") or usage
                    for choice in part.get("choices", []):
                        delta = choice.get("delta", {})
                        content.append(delta.get("content") or "")
                        thinking.append(delta.get("reasoning_content") or delta.get("reasoning") or "")
                        finish = choice.get("finish_reason") or finish
                        tokens += 1
                    if progress:
                        what = "writing" if content and content[-1] else "thinking"
                        progress(f"{s.model}: {what}, {tokens} tokens, {time.monotonic() - start:.0f}s")
                    if time.monotonic() - start > s.timeout:
                        raise LLMError(f"no answer within {s.timeout:g}s")
                    self._stopped(conversation, start, tokens, content, thinking, body.get("presence_penalty"))
        except httpx.HTTPError as e:
            raise LLMError(f"the server at {s.url}: {e}") from None
        conversation.calls.append({"model": s.model, "seconds": round(time.monotonic() - start, 1),
                                   "prompt_tokens": usage.get("prompt_tokens"), "tokens": usage.get("completion_tokens"),
                                   "done_reason": finish, "think": s.think_for(action)})
        message = {"role": "assistant", "content": "".join(content)}
        if any(thinking):
            message["thinking"] = "".join(thinking)
        if finish == "length":
            conversation.messages.append(message)
            raise LLMError(f"the answer was cut after {usage.get('completion_tokens', tokens)} tokens: it reached the "
                           f"cap on an answer ({s.max_tokens} tokens, TIGER_MAX_TOKENS) or the context window")
        return message


def client(settings: Settings) -> Client:
    """The client of the provider of settings (TIGER_PROVIDER): Ollama's native API, or OpenAI-compatible."""
    return OpenAI(settings) if settings.provider == "openai" else Ollama(settings)


def answer_of(message: dict) -> dict | None:
    """The JSON object a message answers with: its content, or, when the content is empty, its reasoning if that is
    one JSON object (the server sometimes puts the whole answer there: seen with qwen4 on Ollama 0.40)."""
    content = message.get("content", "").strip()
    for text in (content,) if content else (message.get("thinking", "").strip(),):
        try:
            answer = json.loads(text)
        except json.JSONDecodeError:
            return None
        return answer if isinstance(answer, dict) else None
    return None


def _sent(message: dict) -> dict:
    """A message as sent: earlier reasoning is not sent back."""
    return {k: v for k, v in message.items() if k not in ("thinking", "stopped")}
