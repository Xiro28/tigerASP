"""The LLM, through Pydantic AI: an Ollama server (its OpenAI-compatible API), OpenAI, or any OpenAI-compatible
endpoint (vLLM, llama.cpp, OpenRouter, an Ollama server's /v1, ...). A session asks it turn by turn (`Client.turn`): one request of the model, streamed
(tiger watches it: the deadline, a budget on reasoning, an answer that loops), then the tools it calls, run by
Pydantic AI on the session's Workbench (tiger/tools.py).

Settings, from the environment or a .env file (the one in the current folder or above it, as for the rest of the
repository; TIGER_* first, then the names the rest of the repository uses):

    TIGER_PROVIDER / PROVIDER                     ollama, or openai (OpenAI, or any OpenAI-compatible endpoint with
                                                  tool calls); default: openai when the URL ends with /v1, else ollama
    TIGER_MODEL / MODEL_NAME                      the model (default gpt-oss:20b)
    TIGER_OLLAMA_URL / TIGER_BASE_URL / PROVIDER_BASE_URL
                                                  the server: Ollama's without /v1 (default http://localhost:11434),
                                                  an OpenAI-compatible one with it (default for openai:
                                                  https://api.openai.com/v1)
    TIGER_OLLAMA_KEY / TIGER_API_KEY / PROVIDER_API_KEY / OPENAI_API_KEY (openai only)
                                                  sent as a Bearer key, when the server wants one
    On OpenAI itself (api.openai.com), think goes to Pydantic AI as its unified `thinking` setting: the model's
    profile decides the reasoning_effort it takes and drops the sampling settings a reasoning model refuses
    (temperature, top_p, presence_penalty); top_k is not sent.
    TIGER_THINK / THINK                           reasoning: true, false, low, medium, high (default: the model's),
                                                  sent as reasoning_effort (false: none on Ollama, low elsewhere)
    TIGER_TEMPERATURE / TEMPERATURE               (default 0.6)
    TIGER_TOP_P / TOP_P, TIGER_TOP_K / TOP_K      (default: the model's; top_k is not read by Ollama's /v1)
    TIGER_NUM_CTX / NUM_CTX                       the context window in tokens, for compaction, when the server does
                                                  not have the model loaded (default 65536): Ollama's OpenAI-compatible
                                                  API cannot set it, the server does (OLLAMA_CONTEXT_LENGTH), and the
                                                  context it has the model loaded with is the window
    TIGER_MAX_TOKENS / MAX_TOKENS                 tokens of an answer, reasoning included (default 32768; 0: no cap)
    TIGER_THINK_TOKENS / THINK_TOKENS             reasoning with no text and no tool call past this is cut, and asked
                                                  again without reasoning (default 8000; 0: no budget)
    TIGER_TRACE_ATOMS                             an answer with this many ground atoms that no prompt or result
                                                  showed, before its first tool call, computes an output by hand: cut,
                                                  and asked again without reasoning, told to run the draft or a
                                                  scratch encoding (default 12; 0: off)
    TIGER_TALK                                    characters an answer writes before its first tool call (reasoning
                                                  counts a quarter): past them it is cut, and asked again without
                                                  reasoning, told to act and let a run decide (default 1500; 0: off)
    TIGER_LLM_TIMEOUT / LLM_TIMEOUT               seconds for an answer (default 900)
    TIGER_SEED / SEED                             (default: none)
    TIGER_PRESENCE_PENALTY / PRESENCE_PENALTY     against repetition (default: the model's); an answer caught
                                                  repeating itself is stopped and asked again once with 1.5
"""

import asyncio
import warnings
import copy
import json
import os
import re
import time
from dataclasses import dataclass, field
from functools import cached_property
from typing import Callable

import httpx
import yaml
from dotenv import find_dotenv, load_dotenv

from pydantic_ai import Agent
from pydantic_ai.exceptions import AgentRunError, ModelAPIError, ModelHTTPError, UnexpectedModelBehavior, UserError
from pydantic_ai.messages import (ModelMessage, ModelMessagesTypeAdapter, ModelRequest, ModelResponse,
                                  PartDeltaEvent, PartStartEvent, TextPart, TextPartDelta, ThinkingPart,
                                  ThinkingPartDelta, ToolCallPart, ToolCallPartDelta, ToolReturnPart)
from pydantic_ai.models import Model
from pydantic_ai.settings import ModelSettings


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


class ServerError(LLMError):
    """The server failed for a while (a 5xx status, or too many requests): the turn is asked again after a wait."""


class UnknownTool(LLMError):
    """The model called a tool that is not offered now, and the server failed the request for it (Ollama checks the
    name on its side): asked again at once, told which tools are offered."""

    def __init__(self, message: str, name: str):
        super().__init__(message)
        self.name = name


class Malformed(LLMError):
    """The server could not parse the model's answer (Ollama parses a tool call's JSON on its side, and fails the
    whole request when the model writes it wrong): a mistake of the model, the turn asked again at once."""


MALFORMED = re.compile(r"invalid character|after (?:array element|object key|top-level value)|unexpected end of JSON|"
                       r"looking for beginning of|error parsing tool call|cannot unmarshal|failed to parse",
                       re.IGNORECASE)
MALFORMED_TRIES = 2  # a turn the server could not parse, asked again at most this many times
CUT_IN_CALL = re.compile(r"ended inside a tool call", re.IGNORECASE)  # Ollama fails the request when the cap on an
# answer cuts it in the middle of a tool call: an answer cut, as vLLM tells it (asked again, as one)
UNKNOWN_TOOL = re.compile(r"tool '([^']+)' not found")  # Ollama fails the request on a call to a tool not sent
CUT_TRIES = 2  # an answer cut (reasoning, talking, tracing), asked again at most this many times
CUT_AGAIN = ("<system-reminder>\nYour answer was cut again before any tool call{kept}. Do not reason further: call "
             "a tool now with what you have (write or edit the draft, run a part, check), and let the result show "
             "what to change.\n</system-reminder>")


SERVER_WAITS = (10, 30, 60)  # seconds before asking again a turn the server failed, each time
WAITING = "waiting"  # the kind of a progress event that is no text of the model: why the turn waits


class TimeUp(LLMError):
    """The session's time ran out while the model was answering: the answer is dropped."""


class Cut(LLMError):
    """The answer reached the cap on an answer (window: the context window, which asking again cannot help)."""

    def __init__(self, text: str, window: bool = False, reminder: str = ""):
        super().__init__(text)
        self.window = window
        self.reminder = reminder  # what the model is told when asked again (CUT_REMINDER when empty)


class Repeating(LLMError):
    """The answer was caught repeating the same line: a loop it would not leave before the token cap."""


LEAST_WAIT = 1.0  # seconds an answer may take when the deadline is about to pass
LIMIT_CHECK = 50  # stream events between two checks of the deadline and of the budget on reasoning
LOOP_CHECK = 200  # stream events between two looks for a loop
CUT_REMINDER = ("<system-reminder>\nYour last answer reasoned until it was cut, without calling a tool. Do not work out "
                "the whole program first: call a tool now (write a first draft, or run a part), and let the results "
                "show what to change.\n</system-reminder>")
TRACE_REMINDER = ("<system-reminder>\nYour last answer was stopped: it was working out ground atoms by hand (e.g. "
                  "{sample}). Never compute an output in your head, neither what the "
                  "draft derives nor what an example should expect. Write the rules and let clingo compute it: to "
                  "see what the draft does, edit it or check it, or run it on a small input with show; to know "
                  "what an output should be, write a scratch encoding, the text said as directly as you can (brute "
                  "force is fine), and run it alone (run with draft false and the rules) on that input. Call a tool "
                  "now; reason only about what a result shows.\n</system-reminder>")
TALK_REMINDER = ("<system-reminder>\nYour last answer was stopped: {chars} characters of reasoning without calling a "
                 "tool. Work as a programmer at a terminal: a sentence or two on what you will try, then the call: "
                 "write or edit the draft, run it on a small input with show, run a scratch encoding (draft false), "
                 "check. Let the result tell you what is wrong; do not argue it out in words first. You had begun: "
                 "\"{start}\"{kept}. Call a tool now.\n</system-reminder>")
KEPT_CODE = 1500  # of the code an answer cut was writing, given back in the reminder (that it need not plan it again)
KEPT_END = 500  # else: the end of its reasoning, where it had got


def kept_of_cut(text: str) -> str:
    """What an answer cut for reasoning too long had got to, for its reminder: the program it was writing (its last
    code block, closed or not), else the end of its reasoning; so that the next answer writes it down instead of
    planning it again from the start."""
    blocks = re.findall(r"```[a-z]*\n(.*?)(?:```|\Z)", text, re.DOTALL)
    code = blocks[-1].strip() if blocks else ""
    if len(code) > 80:
        code = code if len(code) <= KEPT_CODE else code[:KEPT_CODE] + "\n..."
        return (". You had got as far as writing this (put it in the call now, unfinished as it is: you can edit "
                f"it after):\n```\n{code}\n```\n")
    end = " ".join(text.split())[-KEPT_END:]
    return (f", and had got to: \"...{end}\". Write down what you had planned now (a draft, a scratch encoding, "
            "or the call's arguments), unfinished as it is: you can edit it after") if end else ""
THINKING_WEIGHT = 0.25  # a character of reasoning (thinking on) against the cap on talk: a quarter of one of text
GROUND_ATOM = re.compile(r"\b[a-z][A-Za-z0-9_']*\(\s*(?:-?\d+|[a-z][A-Za-z0-9_]*)(?:\s*,\s*(?:-?\d+|[a-z][A-Za-z0-9_]*))*\s*\)")
LOOP_LINES = 6  # the same line this many times among the last 12 lines: a loop
LOOP_TAIL, LOOP_SPAN, LOOP_TIMES = 200, 4000, 3  # or: the last 200 characters 3 times in the last 4000
PENALTY = 1.5  # the presence penalty of an answer asked again because it looped


KNOWN_WEIGHT = 1 / 3  # an atom the conversation showed, listed again: quoting, or going over an input by hand


def traced(text: str) -> list[str]:
    """The distinct ground atoms in text (`cell(1,2)`, `in(a,3)`)."""
    return list(dict.fromkeys(m.group(0).replace(" ", "") for m in GROUND_ATOM.finditer(text)))


def by_hand(text: str, known: set[str]) -> tuple[float, list[str]]:
    """How much text computes ground atoms by hand, and the atoms it invented: each new atom counts 1, each one the
    conversation showed (a result, an example) KNOWN_WEIGHT. Many of them in an answer before any tool call mean
    the model computes an output (what the program derives, what an example should expect) instead of having clingo
    compute it; going over an example's facts one by one is the same work, though they were shown."""
    atoms = traced(text)
    new = [a for a in atoms if a not in known]
    return len(new) + KNOWN_WEIGHT * (len(atoms) - len(new)), new or atoms


def shown_atoms(messages: list) -> set[str]:
    """The ground atoms the conversation gave the model: in its prompts and in the results of its tools."""
    said = [str(getattr(p, "content", "")) for m in messages if isinstance(m, ModelRequest) for p in m.parts]
    return set(traced("\n".join(said)))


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


# On OpenAI itself, a reasoning model's profile drops temperature and top_p, as tiger means: no warning per request
warnings.filterwarnings("ignore", message=r"Sampling parameters .* are not supported when reasoning is enabled")

OPENAI_HOST = "api.openai.com"
OPENAI_URL = f"https://{OPENAI_HOST}/v1"  # TIGER_PROVIDER=openai with no URL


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
    trace_atoms: int = 12  # new ground atoms in an answer before its first tool call: computed by hand, cut
    talk_chars: int = 1500  # characters of an answer before its first tool call (reasoning counts a quarter): cut
    timeout: float = 900.0
    seed: int | None = None
    presence_penalty: float | None = None

    @classmethod
    def from_env(cls, model: str | None = None) -> "Settings":
        load_dotenv(find_dotenv(usecwd=True))
        seed = _env("TIGER_SEED", "SEED")
        penalty = _env("TIGER_PRESENCE_PENALTY", "PRESENCE_PENALTY")
        top_p, top_k = _env("TIGER_TOP_P", "TOP_P"), _env("TIGER_TOP_K", "TOP_K")
        url = _env("TIGER_OLLAMA_URL", "TIGER_BASE_URL", "PROVIDER_BASE_URL").rstrip("/")
        provider = _env("TIGER_PROVIDER", "PROVIDER").strip().lower() or (
            "openai" if url.endswith("/v1") or OPENAI_HOST in url else "ollama")
        url = url or (OPENAI_URL if provider == "openai" else "http://localhost:11434")
        key = _env("TIGER_OLLAMA_KEY", "TIGER_API_KEY", "PROVIDER_API_KEY") or (
            _env("OPENAI_API_KEY") if provider == "openai" else "")
        if provider == "claude-code":  # Claude Code's own login and models; it compacts its context itself
            return cls(model=model or _env("TIGER_CLAUDE_MODEL") or "claude-code", url="", provider=provider,
                       num_ctx=0, timeout=float(_env("TIGER_LLM_TIMEOUT", "LLM_TIMEOUT", default="900")))
        return cls(model=model or _env("TIGER_MODEL", "MODEL_NAME", default="gpt-oss:20b"),
                   url=url, key=key, provider=provider,
                   think=_think(_env("TIGER_THINK", "THINK")),
                   temperature=float(_env("TIGER_TEMPERATURE", "TEMPERATURE", default="0.6")),
                   top_p=float(top_p) if top_p else None,
                   top_k=int(top_k) if top_k else None,
                   num_ctx=int(_env("TIGER_NUM_CTX", "NUM_CTX", default="65536")),
                   num_ctx_given=bool(_env("TIGER_NUM_CTX", "NUM_CTX")),
                   max_tokens=int(_env("TIGER_MAX_TOKENS", "MAX_TOKENS", default="32768")),
                   think_tokens=int(_env("TIGER_THINK_TOKENS", "THINK_TOKENS", default="8000")),
                   trace_atoms=int(_env("TIGER_TRACE_ATOMS", default="12")),
                   talk_chars=int(_env("TIGER_TALK", default="1500")),
                   timeout=float(_env("TIGER_LLM_TIMEOUT", "LLM_TIMEOUT", default="900")),
                   seed=int(seed) if seed else None,
                   presence_penalty=float(penalty) if penalty else None)


MIN_CONTEXT = 16384  # a context loaded on the server smaller than this is not adopted (TIGER_NUM_CTX decides)

# ------------------------------------------------------------------------------------------- conversations
FORMAT = 2  # conversations saved as Pydantic AI messages (1, before: the server's own messages, not resumable)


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
    """A saved conversation as it is in its file ({"ended", "calls", "messages", ...}), YAML or (older) JSON."""
    text = path.read_text()
    return (json.loads(text) if path.suffix == ".json" else yaml.safe_load(text)) or {}


@dataclass
class Conversation:
    """The messages of a session (Pydantic AI's), kept to be saved in _tiger/.trace/conversations/ of the node, and to go on with.
    system: the instructions it was asked with. stopped: the answers stopped before they ended (cut, looping, out of
    time), kept for the record and never sent."""
    messages: list[ModelMessage] = field(default_factory=list)
    calls: list[dict] = field(default_factory=list)  # per call: tokens, seconds, why it ended
    system: str = ""
    stopped: list[dict] = field(default_factory=list)

    def save(self, path, ended: str = "") -> None:
        """As YAML, for a human to read: each prompt, reasoning or program as a block, as it was. ended: how the
        session ended ('' while it runs, or when it was killed)."""
        path.write_text(to_yaml({"format": FORMAT, "ended": ended, "calls": self.calls, "system": self.system,
                                 "stopped": self.stopped,
                                 "messages": ModelMessagesTypeAdapter.dump_python(self.messages, mode="json",
                                                                                exclude_none=True)}))

    @classmethod
    def load(cls, path) -> "Conversation":
        data = load_conversation(path)
        if data.get("format") != FORMAT:
            raise LLMError(f"{path.name} was saved by an older tiger: a new session starts from the folder instead")
        return cls(messages=list(ModelMessagesTypeAdapter.validate_python(data.get("messages") or [])),
                   calls=list(data.get("calls") or []), system=str(data.get("system") or ""),
                   stopped=list(data.get("stopped") or []))

    def pending_calls(self) -> list[ToolCallPart]:
        """The tool calls of the last answer that have no result yet (a session stopped between them)."""
        if not self.messages or not isinstance(self.messages[-1], ModelResponse):
            return []
        return [p for p in self.messages[-1].parts if isinstance(p, ToolCallPart)]

    def close_calls(self, text: str) -> int:
        """Each tool call left without a result gets text as its result: the conversation can go on."""
        calls = self.pending_calls()
        if calls:
            self.messages.append(ModelRequest(parts=[ToolReturnPart(c.tool_name, text, tool_call_id=c.tool_call_id)
                                                     for c in calls]))
        return len(calls)

    def last_text(self) -> str:
        """The text of the last answer of the model."""
        last = next((m for m in reversed(self.messages) if isinstance(m, ModelResponse)), None)
        return "".join(p.content for p in last.parts if isinstance(p, TextPart)) if last else ""


def as_message(response: ModelResponse) -> dict:
    """An answer of the model in a few words: its text, reasoning and tool calls (for the display)."""
    return {"content": "".join(p.content for p in response.parts if isinstance(p, TextPart)),
            "thinking": "".join(p.content for p in response.parts if isinstance(p, ThinkingPart)),
            "tool_calls": [{"name": p.tool_name, "arguments": p.args_as_dict()} for p in response.parts
                           if isinstance(p, ToolCallPart)],
            "tokens": getattr(getattr(response, "usage", None), "output_tokens", 0) or 0}  # the server's count


def tool_calls_in(saved: dict) -> list[str]:
    """The names of the tools a saved conversation called, in order (either format: Pydantic AI's parts, or the
    server's tool_calls of the conversations saved before)."""
    found = []
    for message in saved.get("messages") or []:
        for part in message.get("parts") or []:
            if part.get("part_kind") == "tool-call":
                found.append(str(part.get("tool_name", "")))
        for call in message.get("tool_calls") or []:
            found.append(str((call.get("function") or {}).get("name", "")))
    return found


# ------------------------------------------------------------------------------------------- the client
Progress = Callable[[str, str, int, float], None]  # while the answer comes: (kind, piece, tokens, seconds), kind
# "thinking" or "text", each piece as it is streamed (tiger.display shows them)


@dataclass
class Turn:
    """A turn: the model's answer, and whether it ended the run with text (no tool call)."""
    response: ModelResponse
    text_only: bool

    @property
    def calls(self) -> list[ToolCallPart]:
        return [p for p in self.response.parts if isinstance(p, ToolCallPart)]


class Client:
    """The model of the settings (a Pydantic AI model) and what tiger asks of the server around it."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self.deadline: float | None = None  # time.monotonic() after which an answer is stopped (TimeUp)

    def fresh(self) -> "Client":
        """The same client with a model of its own: its HTTP connections belong to the event loop that uses it
        first. A call on another loop (auto mode's reviewer, on a thread of its own while the session's loop runs)
        needs one: the session's are bound to the session's loop."""
        other = copy.copy(self)
        other.__dict__.pop("model", None)  # the cached_property: made again on first use
        return other

    @property
    def headers(self) -> dict:
        return {"Authorization": f"Bearer {self.settings.key}"} if self.settings.key else {}

    @property
    def ollama(self) -> bool:
        return self.settings.provider != "openai"

    @property
    def official(self) -> bool:
        """OpenAI itself: Pydantic AI's profile of the model knows what it takes (reasoning, sampling settings)."""
        return not self.ollama and OPENAI_HOST in self.settings.url

    @cached_property
    def model(self) -> Model:
        """The Pydantic AI model: Ollama through its OpenAI-compatible API (/v1), or another such endpoint."""
        s = self.settings
        if self.ollama:
            from pydantic_ai.models.ollama import OllamaModel
            from pydantic_ai.providers.ollama import OllamaProvider
            return OllamaModel(s.model, provider=OllamaProvider(base_url=f"{s.url}/v1", api_key=s.key or "ollama"))
        from pydantic_ai.models.openai import OpenAIChatModel
        from pydantic_ai.providers.openai import OpenAIProvider
        return OpenAIChatModel(s.model, provider=OpenAIProvider(base_url=s.url, api_key=s.key or "none"))

    def model_settings(self, penalty: float | None = None, think=None, calls: int = 0) -> ModelSettings:
        """The settings of one request: penalty and think, when asked again; the seed changes with each call."""
        s = self.settings
        found: ModelSettings = {"temperature": s.temperature, "timeout": s.timeout}
        extra = {}  # in the body as they are: what Ollama's /v1 (and vLLM) read, whatever the model's profile says
        if s.top_p is not None:
            found["top_p"] = s.top_p
        if s.top_k is not None and not self.official:
            extra["top_k"] = s.top_k  # vLLM's; Ollama's /v1 has no top_k (the model's own applies); OpenAI refuses it
        if s.max_tokens > 0:
            found["max_tokens"] = s.max_tokens
        if s.seed is not None:
            found["seed"] = s.seed + calls
        if penalty is not None or s.presence_penalty is not None:
            found["presence_penalty"] = penalty if penalty is not None else s.presence_penalty
        think = s.think if think is None else think
        if self.official:  # the profile maps it to the efforts the model takes, or to none for a model with no
            if think is not None:  # reasoning, and drops what a reasoning model refuses
                found["thinking"] = think
        elif isinstance(think, str):
            extra["reasoning_effort"] = think
        elif think is False:  # Ollama: no reasoning; elsewhere the least an OpenAI-compatible endpoint takes
            extra["reasoning_effort"] = "none" if self.ollama else "low"
        elif think is True and self.ollama:
            extra["reasoning_effort"] = "medium"  # on: Ollama's level for gpt-oss, and true for the others
        if extra:
            found["extra_body"] = extra
        return found

    def tool_result(self, name: str, text: str) -> None:
        """What a tool gave, as the session hands it to the model (a hook: a scripted model records it)."""

    # ------------------------------------------------------------ the server
    def check(self) -> str:
        """'' when the server answers and has the model; else what is wrong."""
        s = self.settings
        if s.provider not in ("ollama", "openai"):
            return (f"PROVIDER={s.provider}: tiger speaks to TIGER_PROVIDER=ollama or TIGER_PROVIDER=openai (an "
                    "OpenAI-compatible endpoint)")
        if self.ollama:
            if s.url.endswith("/v1"):
                return (f"{s.url} is an OpenAI-compatible endpoint: tiger needs the Ollama server's URL, without /v1 "
                        "(TIGER_OLLAMA_URL or PROVIDER_BASE_URL)")
            try:
                response = httpx.get(f"{s.url}/api/tags", headers=self.headers, timeout=10)
                response.raise_for_status()
            except httpx.HTTPError as e:
                return f"the Ollama server at {s.url} does not answer: {e}"
            names = {m["name"] for m in response.json().get("models", [])}
            if s.model not in names and f"{s.model}:latest" not in names:
                return f"the server at {s.url} has no model {s.model}"
            self.adopt_context()
            return ""
        if not s.url.rstrip("/").endswith("/v1"):
            return f"{s.url}: an OpenAI-compatible endpoint is given with its /v1 (TIGER_BASE_URL or PROVIDER_BASE_URL)"
        try:
            response = httpx.get(f"{s.url}/models", headers=self.headers, timeout=10)
            response.raise_for_status()
        except httpx.HTTPError as e:
            return f"the server at {s.url} does not answer: {e}"
        names = {m.get("id") for m in response.json().get("data", [])}
        if names and s.model not in names and f"{s.model}:latest" not in names:  # an Ollama server's /v1
            return f"the server at {s.url} has no model {s.model}"
        return ""

    def capabilities(self) -> list[str]:
        """What an Ollama server says the model can do (completion, tools, thinking, ...); [] when it does not say."""
        if not self.ollama:
            return []
        try:
            response = httpx.post(f"{self.settings.url}/api/show", json={"model": self.settings.model},
                                  headers=self.headers, timeout=10)
            response.raise_for_status()
            return list(response.json().get("capabilities") or [])
        except (httpx.HTTPError, ValueError):
            return []

    def loaded_context(self) -> int:
        """The context an Ollama server has the model loaded with (0: not loaded, or not Ollama)."""
        if not self.ollama:
            return 0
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
        """The window is the context the server has the model loaded with, when it has it loaded: its OpenAI-compatible
        API cannot ask for another (OLLAMA_CONTEXT_LENGTH decides), and compaction must come before it is reached.
        Without the model loaded, TIGER_NUM_CTX (or 65536) stands for it."""
        loaded = self.loaded_context()
        if loaded >= MIN_CONTEXT or (loaded and self.settings.num_ctx_given):
            self.settings.num_ctx = loaded

    # ------------------------------------------------------------ a turn
    async def turn(self, agent: Agent, conversation: Conversation, text: str | None, deps,
                   progress: Progress | None = None, answered: Callable[[dict], None] | None = None) -> Turn:
        """One turn: text (when given) as a user message, the model's answer (streamed: progress), then the tools it
        calls, run on deps; the conversation gets them all. answered gets the answer before its tools run. An answer
        caught looping is asked again once, with a penalty against repetition; one that reasoned until it was cut
        (at the cap, or past the budget on reasoning, with no tool call), once, without reasoning and with a
        reminder to act. A stopped answer is kept in conversation.stopped, never sent."""
        penalty, think, retried, failed, garbled, cuts = None, None, False, 0, 0, 0
        while True:
            try:
                return await self._turn(agent, conversation, text, deps, progress, answered, penalty, think,
                                        watch=not retried)
            except UnknownTool as e:  # a call to a tool not offered now: asked again, told what is offered
                garbled += 1
                if garbled > MALFORMED_TRIES:
                    raise LLMError(str(e)) from None
                names = [d["function"]["name"] for d in (deps.offered(getattr(deps, "only", None))
                                                         if hasattr(deps, "offered") else [])]
                note = (f"<system-reminder>\n{e.name} is not a tool offered now"
                        + (f": call one of {', '.join(names)}" if names else "") + ".\n</system-reminder>")
                text = "\n\n".join(x for x in (text, note) if x)
                if progress is not None:
                    progress(WAITING, f"the model called {e.name}, not offered now: asking again, try {garbled + 1} "
                                      f"of {MALFORMED_TRIES + 1}", 0, 0.0)
            except Malformed as e:  # the model wrote a call the server could not parse: sampled again, at once
                garbled += 1
                if garbled > MALFORMED_TRIES:
                    raise LLMError(str(e)) from None
                if progress is not None:
                    said = " ".join(str(e).split())[:120]
                    progress(WAITING, f"the server could not parse the model's answer ({said}): asking again, "
                                      f"try {garbled + 1} of {MALFORMED_TRIES + 1}", 0, 0.0)
                penalty = penalty or (PENALTY if garbled > 1 else None)  # the second time: away from the same
            except ServerError as e:  # the conversation is kept only when an answer completes: asked again
                failed += 1
                if failed > len(SERVER_WAITS):
                    raise
                if progress is not None:
                    said = " ".join(str(e).split())[:120]
                    progress(WAITING, f"the server failed ({said}): asking again in {SERVER_WAITS[failed - 1]}s, "
                                      f"try {failed + 1} of {len(SERVER_WAITS) + 1}", 0, 0.0)
                await asyncio.sleep(SERVER_WAITS[failed - 1])
            except Repeating:
                if retried:
                    raise
                retried, penalty = True, PENALTY
            except Cut as e:
                cuts += 1
                if e.window or cuts > CUT_TRIES or (retried and cuts == 1):
                    raise
                if cuts == 1:
                    retried, think = True, False
                    text = "\n\n".join(x for x in (text, e.reminder or CUT_REMINDER) if x)
                else:  # cut again (a server that reasons when asked not to): where it had got, given back
                    last = conversation.stopped[-1] if conversation.stopped else {}
                    kept = kept_of_cut((last.get("thinking") or "") + "\n" + (last.get("content") or ""))
                    text = "\n\n".join(x for x in (text, CUT_AGAIN.format(kept=kept)) if x)

    async def _turn(self, agent: Agent, conversation: Conversation, text: str | None, deps, progress, answered,
                    penalty, think, watch: bool = True) -> Turn:
        s = self.settings
        if text is None and (not conversation.messages or isinstance(conversation.messages[-1], ModelResponse)):
            text = "Go on."  # nothing for the model to answer: the conversation ended with its own answer
        settings = self.model_settings(penalty, think, len(conversation.calls))
        start = time.monotonic()
        content, thinking, tokens, acting = [], [], 0, False
        # an output computed by hand is looked for once: an answer asked again is not cut for it (that would end
        # the session)
        trace = s.trace_atoms if watch else 0
        talk = s.talk_chars if watch else 0
        known = shown_atoms(conversation.messages) | set(traced(text or "")) if trace else set()

        def stop(reason: str) -> None:
            conversation.calls.append({"model": s.model, "tokens": tokens, "done_reason": reason,
                                       "seconds": round(time.monotonic() - start, 1), "presence_penalty": penalty})
            conversation.stopped.append({"stopped": reason, "content": "".join(content),
                                         "thinking": "".join(thinking)})
        try:
            async with agent.iter(text, message_history=conversation.messages, deps=deps,
                                  model_settings=settings) as run:
                node = run.next_node
                while not Agent.is_model_request_node(node):
                    node = await run.next(node)
                left = None if self.deadline is None else max(self.deadline - time.monotonic(), LEAST_WAIT)
                try:  # the answer, waited for in the server's queue too (in a bench of 5, 568s), ends at the deadline
                    async with asyncio.timeout(left):
                        async with node.stream(run.ctx) as events:
                            async for event in events:
                                kind, piece = _piece(event)
                                if kind == "tool":
                                    acting = True
                                elif kind:
                                    (content if kind == "text" else thinking).append(piece)
                                tokens += 1
                                if progress and kind in ("text", "thinking"):
                                    progress(kind, piece, tokens, time.monotonic() - start)
                                if time.monotonic() - start > s.timeout:
                                    raise LLMError(f"no answer within {s.timeout:g}s")
                                if tokens % LIMIT_CHECK == 0:
                                    if self.deadline is not None and time.monotonic() > self.deadline:
                                        stop("time")
                                        raise TimeUp(f"the session's time ran out while the model answered ({tokens} tokens)")
                                    budget = s.think_tokens
                                    if budget and tokens >= budget and not acting and not "".join(content).strip():
                                        stop("reasoning")
                                        raise Cut(f"the answer reasoned {tokens} tokens without acting: it reached the budget "
                                                  f"on reasoning ({budget} tokens, TIGER_THINK_TOKENS)")
                                    if trace and not acting and (
                                            weight := by_hand("".join(thinking) + "".join(content), known))[0] >= trace:
                                        atoms = weight[1]
                                        stop("tracing")
                                        raise Cut(f"the answer computed ground atoms by hand (weight {weight[0]:.0f}: "
                                                  f"{', '.join(atoms[:4])}, ... before any tool call, TIGER_TRACE_ATOMS)",
                                                  reminder=TRACE_REMINDER.format(sample=", ".join(atoms[:4])))
                                    said = "".join(content)
                                    if talk and not acting and len(said) + THINKING_WEIGHT * len("".join(thinking)) >= talk:
                                        stop("talking")
                                        start_ = " ".join((said or "".join(thinking)).split())[:200]
                                        raise Cut(f"the answer talked {len(said)} characters (and reasoned "
                                                  f"{len(''.join(thinking))}) before any tool call (TIGER_TALK, {talk})",
                                                  reminder=TALK_REMINDER.format(
                                                      chars=len(said) + len("".join(thinking)), start=start_ + "...",
                                                      kept=kept_of_cut("".join(thinking) + "\n" + said)))
                                if tokens % LOOP_CHECK == 0 and (line := repeating("".join(thinking) + "".join(content))):
                                    stop("repeating")
                                    raise Repeating(f"the model repeats itself after {tokens} tokens: {line[:120]}")
                except TimeoutError:
                    stop("time")
                    raise TimeUp(f"the session's time ran out while the model answered ({tokens} tokens)") from None
                tools_node = await run.next(node)
                response = tools_node.model_response
                usage = response.usage
                conversation.calls.append({"model": s.model, "seconds": round(time.monotonic() - start, 1),
                                           "prompt_tokens": usage.input_tokens, "tokens": usage.output_tokens,
                                           "done_reason": response.finish_reason,
                                           "think": (settings.get("extra_body") or {}).get("reasoning_effort")})
                if response.finish_reason == "length":  # cut: asking again would most likely be cut again
                    used = (usage.input_tokens or 0) + (usage.output_tokens or 0)
                    window = used >= s.num_ctx
                    conversation.stopped.append({"stopped": "cut", **as_message(response)})
                    limit = (f"the context window ({s.num_ctx} tokens, TIGER_NUM_CTX)" if window
                             else f"the cap on an answer ({s.max_tokens} tokens, TIGER_MAX_TOKENS)")
                    raise Cut(f"the answer was cut after {usage.output_tokens} tokens"
                              f"{'' if as_message(response)['content'] else ' of reasoning'}: it reached {limit}",
                              window=window)
                if answered:
                    answered(as_message(response))
                after = await run.next(tools_node)
                messages = list(run.all_messages())
                if Agent.is_model_request_node(after):  # the results of the tools: the next turn sends them
                    messages.append(after.request)
                conversation.messages = messages
                return Turn(response, text_only=Agent.is_end_node(after))
        except ModelHTTPError as e:
            if unknown := UNKNOWN_TOOL.search(str(e)):
                raise UnknownTool(f"the server at {s.url}: {e}", unknown.group(1)) from None
            if CUT_IN_CALL.search(str(e)):
                raise Cut(f"the answer was cut inside a tool call: it reached the cap on an answer ({s.max_tokens} "
                          f"tokens, TIGER_MAX_TOKENS) (the server at {s.url}: {e})") from None
            error = (Malformed if MALFORMED.search(str(e)) else
                     ServerError if e.status_code >= 500 or e.status_code == 429 else LLMError)
            raise error(f"the server at {s.url}: {e}") from None
        except (ModelAPIError, UnexpectedModelBehavior, UserError, AgentRunError) as e:
            if isinstance(e, ModelAPIError) and (unknown := UNKNOWN_TOOL.search(str(e))):
                raise UnknownTool(f"the server at {s.url}: {e}", unknown.group(1)) from None
            if isinstance(e, ModelAPIError) and CUT_IN_CALL.search(str(e)):
                raise Cut(f"the answer was cut inside a tool call: it reached the cap on an answer ({s.max_tokens} "
                          f"tokens, TIGER_MAX_TOKENS) (the server at {s.url}: {e})") from None
            error = Malformed if isinstance(e, ModelAPIError) and MALFORMED.search(str(e)) else LLMError
            raise error(f"the server at {s.url}: {e}") from None


def _piece(event) -> tuple[str, str]:
    """What a stream event adds: ("text" or "thinking", the piece), ("tool", "") for a tool call, ("", "")."""
    if isinstance(event, PartStartEvent):
        part = event.part
        if isinstance(part, TextPart):
            return "text", part.content
        if isinstance(part, ThinkingPart):
            return "thinking", part.content
        if isinstance(part, ToolCallPart):
            return "tool", ""
    elif isinstance(event, PartDeltaEvent):
        delta = event.delta
        if isinstance(delta, TextPartDelta):
            return "text", delta.content_delta
        if isinstance(delta, ThinkingPartDelta):
            return "thinking", delta.content_delta or ""
        if isinstance(delta, ToolCallPartDelta):
            return "tool", ""
    return "", ""


def client(settings: Settings) -> Client:
    """The client of settings (TIGER_PROVIDER: ollama, openai, or claude-code: Claude Code's runs as the model,
    tiger/claude_backend.py)."""
    if settings.provider == "claude-code":
        from tiger.claude_backend import ClaudeCodeClient
        return ClaudeCodeClient(settings)
    return Client(settings)
