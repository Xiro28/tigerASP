"""The LLM: an Ollama server (its native API), or an OpenAI-compatible endpoint (vLLM, llama.cpp, OpenRouter, ...),
asked turn by turn to call tools (native tool calls: `turn`, with the calls of a message in `tool_calls_of` and
their results added by `tool_result`).

Settings, from the environment or a .env file (the one in the current folder or above it, as for the rest of the
repository; TIGER_* first, then the names the rest of the repository uses):

    TIGER_PROVIDER / PROVIDER                     ollama (its native API, where the context size can be set), or
                                                  openai (any OpenAI-compatible endpoint with tool calls)
    TIGER_MODEL / MODEL_NAME                      the model (default gpt-oss:20b)
    TIGER_OLLAMA_URL / TIGER_BASE_URL / PROVIDER_BASE_URL
                                                  the server: Ollama's without /v1 (default http://localhost:11434),
                                                  an OpenAI-compatible one with it (https://host/v1)
    TIGER_OLLAMA_KEY / TIGER_API_KEY / PROVIDER_API_KEY
                                                  sent as a Bearer key, when the server wants one
    TIGER_THINK / THINK                           reasoning: true, false, low, medium, high (default: the model's);
                                                  on openai, low/medium/high is sent as reasoning_effort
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
import yaml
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


class LLMError(RuntimeError):
    pass


class TimeUp(LLMError):
    """The session's time ran out while the model was answering: the answer is dropped."""


class Cut(LLMError):
    """The answer reached the cap on an answer (window: the context window, which asking again cannot help)."""

    def __init__(self, text: str, window: bool = False):
        super().__init__(text)
        self.window = window


LIMIT_CHECK = 50  # tokens between two checks of the deadline and of the budget on reasoning
CUT_REMINDER = ("<system-reminder>\nYour last answer reasoned until it was cut, without calling a tool. Do not work out "
                "the whole program first: call a tool now (write a first draft, or run a part), and let the results "
                "show what to change.\n</system-reminder>")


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
    num_ctx_given: bool = False  # TIGER_NUM_CTX set: else the context the server has the model loaded with
    max_tokens: int = 32768
    think_tokens: int = 8000  # reasoning with no text and no tool call past this is cut (asked again, no reasoning)
    timeout: float = 900.0
    seed: int | None = None
    presence_penalty: float | None = None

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
                   num_ctx_given=bool(_env("TIGER_NUM_CTX", "NUM_CTX")),
                   max_tokens=int(_env("TIGER_MAX_TOKENS", "MAX_TOKENS", default="32768")),
                   think_tokens=int(_env("TIGER_THINK_TOKENS", "THINK_TOKENS", default="8000")),
                   timeout=float(_env("TIGER_LLM_TIMEOUT", "LLM_TIMEOUT", default="900")),
                   seed=int(seed) if seed else None,
                   presence_penalty=float(penalty) if penalty else None)


MIN_CONTEXT = 16384  # a context loaded on the server smaller than this is not adopted (TIGER_NUM_CTX decides)


@dataclass
class Conversation:
    """The messages of a session, kept to be saved (conversations/ of the node)."""
    messages: list[dict] = field(default_factory=list)
    calls: list[dict] = field(default_factory=list)  # per call: tokens, seconds

    def dump(self) -> dict:
        return {"messages": self.messages, "calls": self.calls}

    def save(self, path, ended: str = "") -> None:
        """As YAML, for a human to read: each prompt, reasoning or program as a block, as it was. ended: how the
        session ended ('' while it runs, or when it was killed)."""
        path.write_text(to_yaml({"ended": ended, "calls": self.calls, "messages": self.messages}))

    @classmethod
    def load(cls, path) -> "Conversation":
        data = load_conversation(path)
        return cls(messages=list(data.get("messages") or []), calls=list(data.get("calls") or []))


class _Readable(yaml.SafeDumper):
    pass


def _string(dumper: yaml.SafeDumper, text: str):
    if "\n" in text:  # a block: trailing spaces would force a quoted string, so they are left out
        text = "\n".join(line.rstrip() for line in text.split("\n"))
        return dumper.represent_scalar("tag:yaml.org,2002:str", text, style="|")
    return dumper.represent_scalar("tag:yaml.org,2002:str", text)


_Readable.add_representer(str, _string)


def to_yaml(data) -> str:
    """YAML for a reader: keys in their order, multi-line strings as literal blocks."""
    return yaml.dump(data, Dumper=_Readable, sort_keys=False, allow_unicode=True, width=120)


CONVERSATION_SUFFIXES = (".yaml", ".json")  # .json: those saved before


def load_conversation(path) -> dict:
    """A saved conversation ({"calls", "messages"}), YAML or (older) JSON."""
    text = path.read_text()
    return (json.loads(text) if path.suffix == ".json" else yaml.safe_load(text)) or {}


Progress = Callable[[str, str, int, float], None]  # while the answer comes: (kind, piece, tokens, seconds), kind
# "thinking" or "text", each piece as it is streamed (tiger.display shows them)


@dataclass
class ToolCall:
    name: str
    arguments: dict
    id: str = ""


def tool_calls_of(message: dict) -> list[ToolCall]:
    """The tool calls of a message (either provider's form: arguments as an object, or as a JSON string)."""
    found = []
    for i, call in enumerate(message.get("tool_calls") or []):
        function = call.get("function") or {}
        arguments = function.get("arguments") or {}
        if isinstance(arguments, str):
            try:
                arguments = json.loads(arguments) if arguments.strip() else {}
            except json.JSONDecodeError:
                arguments = {"_unparsed": arguments}
        found.append(ToolCall(str(function.get("name", "")), arguments if isinstance(arguments, dict) else {},
                              str(call.get("id") or i)))
    return found


class Client:
    """What every server does: a turn of a conversation with tools, asked again once when it loops."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self.deadline: float | None = None  # time.monotonic() after which an answer is stopped (TimeUp)

    @property
    def headers(self) -> dict:
        return {"Authorization": f"Bearer {self.settings.key}"} if self.settings.key else {}

    def check(self) -> str:
        raise NotImplementedError

    def _chat(self, conversation: "Conversation", progress: "Progress | None", penalty: float | None = None,
              tools: list[dict] | None = None, think=None) -> dict:
        raise NotImplementedError

    def turn(self, conversation: "Conversation", text: str | None, tools: list[dict],
             progress: "Progress | None" = None, system: str | None = None) -> dict:
        """One turn with tools: text (when given) as a user message, then the model's message (content, maybe
        tool calls: tool_calls_of), added to the conversation and returned. A turn caught repeating itself is asked
        again once, with a penalty against repetition; one cut at the cap on an answer (it reasoned and never acted),
        once, with a reminder to act and no reasoning. The stopped answer stays in the conversation, not sent."""
        if system is not None and not conversation.messages:
            conversation.messages.append({"role": "system", "content": system})
        if text is not None:
            conversation.messages.append({"role": "user", "content": text})
        penalty, think, retried = None, None, False
        while True:
            try:
                message = self._chat(conversation, progress, penalty, tools, think)
            except Repeating:
                if retried:
                    raise
                retried, penalty = True, 1.5
                continue
            except Cut as e:
                if retried or e.window:
                    raise
                conversation.messages[-1]["stopped"] = "cut"
                conversation.messages.append({"role": "user", "content": CUT_REMINDER})
                retried, think = True, False
                continue
            conversation.messages.append(message)
            return message


    def tool_result(self, conversation: "Conversation", call: "ToolCall", text: str) -> None:
        """The result of a tool call, as the next message (Ollama: by the tool's name)."""
        conversation.messages.append({"role": "tool", "content": text, "tool_name": call.name})

    def _stopped(self, conversation: "Conversation", start: float, tokens: int, content: list[str],
                 thinking: list[str], penalty, acting: bool = False) -> None:
        """Every LOOP_CHECK tokens: a loop it would not leave is stopped (Repeating). Past the deadline, the answer is
        stopped (TimeUp); reasoning past the budget (think_tokens) with no text and no tool call yet, cut (Cut)."""
        if tokens % LIMIT_CHECK == 0:
            def stop(reason: str) -> None:
                conversation.calls.append({"model": self.settings.model, "tokens": tokens, "done_reason": reason,
                                           "seconds": round(time.monotonic() - start, 1)})
                conversation.messages.append({"role": "assistant", "content": "".join(content),
                                              "thinking": "".join(thinking)})
            if self.deadline is not None and time.monotonic() > self.deadline:
                stop("time")
                conversation.messages[-1]["stopped"] = "time"
                raise TimeUp(f"the session's time ran out while the model answered ({tokens} tokens)")
            budget = self.settings.think_tokens
            if budget and tokens >= budget and not acting and not "".join(content).strip():
                stop("reasoning")
                raise Cut(f"the answer reasoned {tokens} tokens without acting: it reached the budget on reasoning "
                          f"({budget} tokens, TIGER_THINK_TOKENS)")
        if tokens % LOOP_CHECK == 0 and (line := repeating("".join(thinking) + "".join(content))):
            conversation.calls.append({"model": self.settings.model, "seconds": round(time.monotonic() - start, 1),
                                       "tokens": tokens, "done_reason": "repeating", "presence_penalty": penalty})
            conversation.messages.append({"role": "assistant", "content": "".join(content),
                                          "thinking": "".join(thinking), "stopped": "repeating"})
            raise Repeating(f"the model repeats itself after {tokens} tokens: {line[:120]}")


class Ollama(Client):
    def capabilities(self) -> list[str]:
        """What the server says the model can do (completion, tools, thinking, ...); [] when it does not say."""
        try:
            response = httpx.post(f"{self.settings.url}/api/show", json={"model": self.settings.model},
                                  headers=self.headers, timeout=10)
            response.raise_for_status()
            return list(response.json().get("capabilities") or [])
        except (httpx.HTTPError, ValueError):
            return []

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
        self.adopt_context()
        return ""

    def loaded_context(self) -> int:
        """The context the server has the model loaded with (0: not loaded)."""
        try:
            response = httpx.get(f"{self.settings.url}/api/ps", headers=self.headers, timeout=10)
            response.raise_for_status()
            models = response.json().get("models", [])
        except (httpx.HTTPError, ValueError):
            return 0
        model = self.settings.model
        return next((int(m.get("context_length") or 0) for m in models
                     if m.get("name") in (model, f"{model}:latest") or m.get("model") in (model, f"{model}:latest")), 0)

    def adopt_context(self) -> None:
        """Without TIGER_NUM_CTX, tiger asks for the context the model is loaded with: a request with another one
        makes Ollama load the model again, and its cache of the conversation is lost (each turn, when another
        client, as Claude Code, uses the model at the same time)."""
        loaded = self.loaded_context()
        if not self.settings.num_ctx_given and loaded >= MIN_CONTEXT:
            self.settings.num_ctx = loaded

    def _chat(self, conversation: Conversation, progress: Progress | None, penalty: float | None = None,
              tools: list[dict] | None = None, think=None) -> dict:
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
            options["seed"] = s.seed + len(conversation.calls)
        body = {"model": s.model, "messages": [_sent(m) for m in conversation.messages if "stopped" not in m],
                "stream": True, "options": options}
        if tools:
            body["tools"] = tools
        think = s.think if think is None else think
        if think is not None:
            body["think"] = think
        start = time.monotonic()
        content, thinking, tokens, last, calls = [], [], 0, {}, []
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
                    calls += message.get("tool_calls") or []
                    tokens += 1
                    if progress:
                        piece = message.get("content") or ""
                        kind, piece = ("text", piece) if piece else ("thinking", message.get("thinking") or "")
                        progress(kind, piece, tokens, time.monotonic() - start)
                    if time.monotonic() - start > s.timeout:
                        raise LLMError(f"no answer within {s.timeout:g}s")
                    self._stopped(conversation, start, tokens, content, thinking, options.get("presence_penalty"),
                                  bool(calls))
                    last = part
        except httpx.HTTPError as e:
            raise LLMError(f"the Ollama server at {s.url}: {e}") from None
        conversation.calls.append({"model": s.model, "seconds": round(time.monotonic() - start, 1),
                                   "prompt_tokens": last.get("prompt_eval_count"), "tokens": last.get("eval_count"),
                                   # the time spent on the prompt: small when the server reused its cache of the
                                   # conversation so far (the same prefix), large when it read it all again
                                   "prompt_seconds": round((last.get("prompt_eval_duration") or 0) / 1e9, 2),
                                   # the time spent loading the model: not 0 when it was loaded again (another
                                   # context size, another model, or unloaded after keep_alive)
                                   "load_seconds": round((last.get("load_duration") or 0) / 1e9, 2),
                                   "done_reason": last.get("done_reason"), "think": think})
        message = {"role": "assistant", "content": "".join(content)}
        if any(thinking):
            message["thinking"] = "".join(thinking)
        if calls:
            message["tool_calls"] = calls
        if last.get("done_reason") == "length":  # cut: asking again would most likely be cut again
            conversation.messages.append(message)
            used = (last.get("prompt_eval_count") or 0) + (last.get("eval_count") or 0)
            limit = (f"the context window ({s.num_ctx} tokens, TIGER_NUM_CTX)" if used >= s.num_ctx
                     else f"the cap on an answer ({s.max_tokens} tokens, TIGER_MAX_TOKENS)")
            raise Cut(f"the answer was cut after {last.get('eval_count')} tokens"
                      f"{' of reasoning' if not ''.join(content) else ''}: it reached {limit}", window=used >= s.num_ctx)
        return message


class OpenAI(Client):
    """An OpenAI-compatible endpoint (/v1/chat/completions, streamed), with tool calls."""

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

    def body(self, conversation: "Conversation", penalty: float | None, tools: list[dict] | None = None,
             think=None) -> dict:
        s = self.settings
        body = {"model": s.model, "messages": [_sent_openai(m) for m in conversation.messages if "stopped" not in m],
                "stream": True, "stream_options": {"include_usage": True}, "temperature": s.temperature}
        if tools:
            body["tools"] = tools
        if s.top_p is not None:
            body["top_p"] = s.top_p
        if s.max_tokens > 0:
            body["max_tokens"] = s.max_tokens
        if s.seed is not None:
            body["seed"] = s.seed + len(conversation.calls)
        if penalty is not None or s.presence_penalty is not None:
            body["presence_penalty"] = penalty if penalty is not None else s.presence_penalty
        think = s.think if think is None else think
        if isinstance(think, str):
            body["reasoning_effort"] = think
        elif think is False:
            body["reasoning_effort"] = "low"  # the least an OpenAI-compatible endpoint takes
        return body

    def tool_result(self, conversation: "Conversation", call: ToolCall, text: str) -> None:
        conversation.messages.append({"role": "tool", "tool_call_id": call.id, "content": text,
                                      "tool_name": call.name})  # the name is kept for the record, not sent

    def _chat(self, conversation: "Conversation", progress: "Progress | None", penalty: float | None = None,
              tools: list[dict] | None = None, think=None) -> dict:
        s = self.settings
        body = self.body(conversation, penalty, tools, think)
        start = time.monotonic()
        content, thinking, tokens, finish, usage, calls = [], [], 0, None, {}, {}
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
                        for piece in delta.get("tool_calls") or []:  # streamed in pieces, by index
                            call = calls.setdefault(piece.get("index", len(calls)), {
                                "id": "", "type": "function", "function": {"name": "", "arguments": ""}})
                            call["id"] = piece.get("id") or call["id"]
                            function = piece.get("function") or {}
                            call["function"]["name"] += function.get("name") or ""
                            call["function"]["arguments"] += function.get("arguments") or ""
                        finish = choice.get("finish_reason") or finish
                        tokens += 1
                    if progress:
                        kind, piece = ("text", content[-1]) if content and content[-1] else (
                            "thinking", thinking[-1] if thinking else "")
                        progress(kind, piece, tokens, time.monotonic() - start)
                    if time.monotonic() - start > s.timeout:
                        raise LLMError(f"no answer within {s.timeout:g}s")
                    self._stopped(conversation, start, tokens, content, thinking, body.get("presence_penalty"),
                                  bool(calls))
        except httpx.HTTPError as e:
            raise LLMError(f"the server at {s.url}: {e}") from None
        conversation.calls.append({"model": s.model, "seconds": round(time.monotonic() - start, 1),
                                   "prompt_tokens": usage.get("prompt_tokens"), "tokens": usage.get("completion_tokens"),
                                   "done_reason": finish, "think": s.think})
        message = {"role": "assistant", "content": "".join(content)}
        if any(thinking):
            message["thinking"] = "".join(thinking)
        if calls:
            message["tool_calls"] = [calls[i] for i in sorted(calls)]
        if finish == "length":
            conversation.messages.append(message)
            raise Cut(f"the answer was cut after {usage.get('completion_tokens', tokens)} tokens: it reached the cap "
                      f"on an answer ({s.max_tokens} tokens, TIGER_MAX_TOKENS) or the context window")
        return message


def client(settings: Settings) -> Client:
    """The client of the provider of settings (TIGER_PROVIDER): Ollama's native API, or OpenAI-compatible."""
    return OpenAI(settings) if settings.provider == "openai" else Ollama(settings)


def _sent(message: dict) -> dict:
    """A message as sent: earlier reasoning is not sent back."""
    return {k: v for k, v in message.items() if k not in ("thinking", "stopped")}


def _sent_openai(message: dict) -> dict:
    """The same, for an OpenAI-compatible endpoint: a tool result goes by its call's id, not by the tool's name."""
    sent = _sent(message)
    if sent.get("role") == "tool":
        sent.pop("tool_name", None)
    return sent
