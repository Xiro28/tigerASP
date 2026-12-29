"""The LLM client: settings, the server's checks, and a turn on a scripted stream (Pydantic AI's FunctionModel), with
what tiger watches in it: an answer that loops, reasoning past its budget, the deadline."""

import asyncio
import json
import time
from functools import cached_property

import pytest
from pydantic_ai import Agent
from pydantic_ai.messages import ModelRequest, ModelResponse, TextPart, ToolCallPart, UserPromptPart
from pydantic_ai.models.function import DeltaThinkingPart, DeltaToolCall, FunctionModel

from tiger import llm
from tiger.llm import Client, Conversation, Cut, LLMError, Settings, TimeUp


def test_repeating():
    assert llm.repeating("intro line that is long enough\n" + "the same long line again\n" * 6) == "the same long line again"
    assert llm.repeating("".join(f"a different long line {i}\n" for i in range(20))) == ""


def test_a_loop_without_line_breaks_is_caught():
    passage = "Now the aggregate counts each node once, so the bound is right and the constraint holds. "
    assert llm.repeating("intro " * 100 + passage * 60).startswith("Now the aggregate") or llm.repeating(
        "intro " * 100 + passage * 60)
    assert llm.repeating("".join(f"word{i} " for i in range(2000))) == ""


@pytest.mark.parametrize("value, think", [("", None), ("default", None), ("ON", True), ("no", False),
                                          ("medium", "medium")])
def test_think_values(value, think):
    assert llm._think(value) == think


def test_settings_from_the_environment(monkeypatch):
    for name, value in {"TIGER_MODEL": "qwen", "TIGER_TOP_P": "0.9", "TIGER_TOP_K": "20", "TIGER_SEED": "7",
                        "TIGER_THINK": "low", "TIGER_NUM_CTX": "32768"}.items():
        monkeypatch.setenv(name, value)
    s = Settings.from_env()
    assert (s.model, s.top_p, s.top_k, s.seed, s.think, s.num_ctx, s.num_ctx_given) == (
        "qwen", 0.9, 20, 7, "low", 32768, True)


def test_the_settings_of_a_request():
    client = Client(Settings(model="m", url="u", top_p=0.9, top_k=20, seed=7, think="low", max_tokens=0))
    found = client.model_settings(calls=2)
    assert found == {"temperature": 0.6, "timeout": 900.0, "top_p": 0.9, "seed": 9,
                     "extra_body": {"top_k": 20, "reasoning_effort": "low"}}
    again = client.model_settings(penalty=1.5, think=False)  # asked again: against a loop, without reasoning
    assert again["presence_penalty"] == 1.5 and again["extra_body"]["reasoning_effort"] == "none"
    assert again["seed"] == 7
    other = Client(Settings(model="m", url="u", provider="openai", think=True))
    assert other.model_settings(think=False)["extra_body"] == {"reasoning_effort": "low"}
    assert "extra_body" not in other.model_settings() and other.model_settings()["max_tokens"] == 32768


def test_each_provider_has_its_model():
    from pydantic_ai.models.ollama import OllamaModel
    from pydantic_ai.models.openai import OpenAIChatModel
    ollama = Client(Settings(model="qwen", url="http://x:11434")).model
    assert isinstance(ollama, OllamaModel) and ollama.base_url.rstrip("/") == "http://x:11434/v1"
    other = Client(Settings(model="m", url="https://h/v1", provider="openai")).model
    assert isinstance(other, OpenAIChatModel) and not isinstance(other, OllamaModel)
    assert other.base_url.rstrip("/") == "https://h/v1"


class Answer:
    def __init__(self, data):
        self.data = data

    def raise_for_status(self):
        pass

    def json(self):
        return self.data


def test_check(monkeypatch):
    def down(*args, **kwargs):
        raise llm.httpx.ConnectError("refused")
    ollama = Client(Settings(model="qwen", url="http://x"))
    monkeypatch.setattr(llm.httpx, "get", down)
    assert "does not answer: refused" in ollama.check()
    monkeypatch.setattr(llm.httpx, "get", lambda url, **k: Answer({"models": [{"name": "other:7b"}]}))
    assert ollama.check() == "the server at http://x has no model qwen"
    monkeypatch.setattr(llm.httpx, "get", lambda url, **k: Answer({"models": [{"name": "qwen:latest"}]}))
    assert ollama.check() == ""
    monkeypatch.setattr(llm.httpx, "get", lambda url, **k: Answer({"data": [{"id": "m"}]}))
    assert Client(Settings(model="m", url="https://h/v1", provider="openai")).check() == ""
    assert "has no model x" in Client(Settings(model="x", url="https://h/v1", provider="openai")).check()


def test_each_provider_is_checked_on_its_own_terms(monkeypatch):
    monkeypatch.setattr(llm.httpx, "get", lambda *a, **k: pytest.fail("no call to a server given wrong"))
    assert "TIGER_PROVIDER=ollama or" in Client(Settings(model="m", url="u", provider="vllm")).check()
    assert "without /v1" in Client(Settings(model="m", url="https://api.example.org/v1")).check()
    assert "with its /v1" in Client(Settings(model="m", url="https://h", provider="openai")).check()


def test_the_context_loaded_on_the_server_is_adopted(monkeypatch):
    """Without TIGER_NUM_CTX, the window (for compaction) is the context the server has the model loaded with."""
    loaded = {"models": [{"name": "m:latest", "model": "m:latest", "context_length": 262144}]}
    monkeypatch.setattr(llm.httpx, "get", lambda url, **kw: Answer(loaded if url.endswith("/api/ps") else
                                                                    {"models": [{"name": "m:latest"}]}))
    ollama = Client(Settings(model="m", url="u"))
    assert ollama.check() == "" and ollama.settings.num_ctx == 262144
    given = Client(Settings(model="m", url="u", num_ctx=32768, num_ctx_given=True))
    assert given.check() == "" and given.settings.num_ctx == 262144  # the server's, which a request cannot change
    loaded["models"][0]["context_length"] = 4096  # too small to be true: the default stays, unless one is given
    small = Client(Settings(model="m", url="u"))
    assert small.check() == "" and small.settings.num_ctx == 65536
    told = Client(Settings(model="m", url="u", num_ctx=32768, num_ctx_given=True))
    assert told.check() == "" and told.settings.num_ctx == 4096
    loaded["models"] = []  # not loaded
    assert ollama.loaded_context() == 0


# ---------------------------------------------------------------- a turn, on a scripted stream

class Streamed(Client):
    """A client whose model streams the next of answers: each a list of pieces, ("thinking", text), ("text", text)
    or ("call", name, arguments); it notes the settings of each request."""

    def __init__(self, *answers, **settings):
        super().__init__(Settings(model="m", url="u", **settings))
        self.answers = list(answers)
        self.asked: list[dict] = []
        self.prompts: list[str] = []

    @cached_property
    def model(self):
        return FunctionModel(stream_function=self._stream, model_name="m")

    async def _stream(self, messages, info):
        self.asked.append(dict(info.model_settings or {}))
        last = messages[-1]
        self.prompts.append("\n\n".join(str(p.content) for p in last.parts if isinstance(p, UserPromptPart)))
        for i, piece in enumerate(self.answers.pop(0)):
            if piece[0] == "thinking":
                yield {0: DeltaThinkingPart(content=piece[1])}
            elif piece[0] == "text":
                yield piece[1]
            else:
                yield {i + 1: DeltaToolCall(name=piece[1], json_args=json.dumps(piece[2]), tool_call_id=f"c{i}")}


def read(program: str) -> str:
    """Reads."""
    return f"read {program}"


def turn(client: Client, conversation: Conversation | None = None, text: str | None = "q", **kwargs) -> llm.Turn:
    agent = Agent(client.model, tools=[read], output_type=str)
    return asyncio.run(client.turn(agent, conversation if conversation is not None else Conversation(), text, None,
                                   **kwargs))


def test_a_turn_with_a_tool_call_then_one_with_text():
    client = Streamed([("thinking", "hm"), ("call", "read", {"program": "a."})], [("text", "an answer")])
    conversation, seen, answered = Conversation(), [], []
    first = turn(client, conversation, progress=lambda *a: seen.append(a[:2]), answered=answered.append)
    assert [c.tool_name for c in first.calls] == ["read"] and not first.text_only
    assert seen == [("thinking", "hm")] and answered == [{"content": "", "thinking": "hm", "tool_calls": [
        {"name": "read", "arguments": {"program": "a."}}], "tokens": 5}]
    assert [m.kind for m in conversation.messages] == ["request", "response", "request"]  # the result: sent next
    assert conversation.messages[-1].parts[0].content == "read a."
    second = turn(client, conversation, None)  # it goes on from the tool's result
    assert second.text_only and conversation.last_text() == "an answer" and len(conversation.calls) == 2
    assert client.prompts == ["q", ""]


def test_the_seed_changes_with_each_call():
    client = Streamed([("text", "a")], [("text", "b")], seed=7)
    conversation = Conversation()
    turn(client, conversation)
    turn(client, conversation, "again")
    assert [a["seed"] for a in client.asked] == [7, 8]


LOOP = [("thinking", "Let me recall the syntax of the aggregates, again.\n")] * 400


def test_a_loop_is_stopped_and_asked_again_with_a_penalty():
    client = Streamed(LOOP, [("text", "fine")], talk_chars=0)
    conversation = Conversation()
    assert turn(client, conversation).text_only and conversation.last_text() == "fine"
    assert "presence_penalty" not in client.asked[0] and client.asked[1]["presence_penalty"] == llm.PENALTY
    assert conversation.stopped[0]["stopped"] == "repeating" and conversation.calls[0]["done_reason"] == "repeating"
    assert [m.kind for m in conversation.messages] == ["request", "response"]  # the stopped answer is not sent


def test_a_second_loop_fails():
    with pytest.raises(llm.Repeating, match="repeats itself after 200"):
        turn(Streamed(LOOP, LOOP))


def test_reasoning_past_the_budget_is_cut_and_asked_again_without_reasoning():
    long = [("thinking", f"step {i} ") for i in range(120)]
    client = Streamed(long, [("call", "read", {"program": "a."})], think_tokens=100)
    conversation = Conversation()
    assert not turn(client, conversation).text_only
    assert client.asked[1]["extra_body"] == {"reasoning_effort": "none"} and "reasoned until it was cut" in client.prompts[1]
    assert client.prompts[1].startswith("q\n\n")  # the question again, with the reminder
    assert conversation.stopped[0]["stopped"] == "reasoning"


def test_an_answer_that_acts_is_not_cut_by_the_budget():
    acting = [("call", "read", {"program": "a."})] + [("text", f"w{i} ") for i in range(120)]
    client = Streamed(acting, think_tokens=100)
    assert not turn(client).text_only and len(client.asked) == 1


def test_a_cut_answer_is_asked_again_twice_then_an_error():
    class Cutting(Streamed):
        async def _turn(self, *args, **kwargs):
            self.answers.pop(0)
            raise Cut("cut at the cap")
    with pytest.raises(Cut, match="cut at the cap"):
        turn(Cutting([], [], []))

    class Window(Cutting):
        async def _turn(self, *args, **kwargs):
            raise Cut("cut by the window", window=True)
    with pytest.raises(Cut):  # the window: asking again cannot help
        turn(Window())


def test_an_answer_past_the_deadline_is_stopped():
    client = Streamed([("thinking", f"step {i} ") for i in range(60)])
    client.deadline = time.monotonic() - 1
    conversation = Conversation()
    with pytest.raises(TimeUp):
        turn(client, conversation)
    assert conversation.stopped[0]["stopped"] == "time" and not conversation.messages


def test_an_answer_too_slow_is_an_error():
    with pytest.raises(LLMError, match="no answer within"):
        turn(Streamed([("text", "a")], timeout=-1))


def test_a_server_error_is_an_llm_error(monkeypatch):
    monkeypatch.setattr(llm, "SERVER_WAITS", (0,) * len(llm.SERVER_WAITS))  # minutes, else
    class Failing(Streamed):
        async def _stream(self, messages, info):
            from pydantic_ai.exceptions import ModelHTTPError
            raise ModelHTTPError(500, "m", "the server says no")
            yield ""
    with pytest.raises(LLMError, match="the server says no"):
        turn(Failing())


# ---------------------------------------------------------------- conversations

def test_a_conversation_is_saved_as_readable_yaml_and_loaded_again(tmp_path):
    conversation = Conversation(messages=[ModelRequest(parts=[UserPromptPart("line one  \nline two\n")]),
                                          ModelResponse(parts=[TextPart("ok"), ToolCallPart(
                                              "run", {"program": "a.\nb :- a."}, tool_call_id="c1")])],
                                calls=[{"seconds": 1.5}], system="You are tiger.")
    conversation.save(tmp_path / "c.yaml", "turns")
    text = (tmp_path / "c.yaml").read_text()
    assert "content: |\n      line one\n      line two\n" in text and "null" not in text
    assert text.index("calls:") < text.index("messages:")
    saved = llm.load_conversation(tmp_path / "c.yaml")
    assert saved["ended"] == "turns" and saved["system"] == "You are tiger." and saved["calls"] == [{"seconds": 1.5}]
    again = Conversation.load(tmp_path / "c.yaml")  # as it was, but the spaces at the end of a line in a block
    assert again.messages[0].parts[0].content == "line one\nline two\n"
    assert again.messages[1].parts == conversation.messages[1].parts
    assert [c.tool_name for c in again.pending_calls()] == ["run"]
    assert again.close_calls("stopped") == 1 and not again.pending_calls()
    assert llm.tool_calls_in(saved) == ["run"]


def test_a_conversation_saved_before_is_read_but_not_resumed(tmp_path):
    old = {"messages": [{"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "write"}}]}],
           "calls": [{"tokens": 3}]}
    (tmp_path / "old.json").write_text(json.dumps(old))
    assert llm.load_conversation(tmp_path / "old.json")["calls"] == [{"tokens": 3}]
    assert llm.tool_calls_in(old) == ["write"]  # the bench still counts its calls
    with pytest.raises(LLMError, match="saved by an older tiger"):
        Conversation.load(tmp_path / "old.json")


TRACE = [("thinking", f"then cell({i},{j}) holds. ") for i in range(1, 8) for j in range(1, 8)]


def test_reasoning_that_traces_the_program_by_hand_is_cut_and_told_to_run_it():
    client = Streamed(TRACE, TRACE + [("call", "read", {"program": "a."})], trace_atoms=40)
    conversation = Conversation()
    assert not turn(client, conversation).text_only
    assert conversation.stopped[0]["stopped"] == "tracing"
    assert "working out ground atoms by hand" in client.prompts[1] and "cell(1,1)" in client.prompts[1]
    assert client.asked[1]["extra_body"] == {"reasoning_effort": "none"}  # asked again: not cut for it again


def test_designing_with_variables_is_not_tracing():
    design = [("thinking", f"idea {i}: cell(R,C) :- row(R), col(C), size(N). ") for i in range(80)]
    client = Streamed(design + [("call", "read", {"program": "a."})], trace_atoms=40)
    assert not turn(client).text_only and len(client.asked) == 1


def test_traced_finds_distinct_ground_atoms():
    assert llm.traced("p(1, 2) and p(1,2), q(a), r(X,1), s(f(1))") == ["p(1,2)", "q(a)", "f(1)"]


def test_atoms_the_conversation_showed_are_not_computed_by_hand():
    quoted = [("text", f"the result says cell({i},{j}) ") for i in range(1, 6) for j in range(1, 6)] * 2
    client = Streamed(quoted + [("call", "read", {"program": "a."})], trace_atoms=12)
    shown = " ".join(f"cell({i},{j})." for i in range(1, 6) for j in range(1, 6))
    assert not turn(client, text=f"the facts: {shown}").text_only and len(client.asked) == 1


def test_going_over_shown_facts_one_by_one_is_computing_by_hand():
    shown = " ".join(f"cell({i},{j})." for i in range(1, 7) for j in range(1, 7))  # 36 atoms: weight 12
    over = [("text", f"so cell({i},{j}) ") for i in range(1, 7) for j in range(1, 7)] * 2  # a check each 50 pieces
    client = Streamed(over, [("call", "read", {"program": "a."})], trace_atoms=12)
    conversation = Conversation()
    turn(client, conversation, text=f"the facts: {shown}")
    assert conversation.stopped[0]["stopped"] == "tracing"


ARGUING = [("text", f"Maybe the count is wrong, or the example is, let me think again about step {i}. ")
           for i in range(60)]  # ~4500 characters of words, no atoms


def test_an_answer_that_talks_at_length_before_acting_is_cut_and_told_to_act():
    client = Streamed(ARGUING, [("text", "Running it."), ("call", "read", {"program": "a."})], talk_chars=1500)
    conversation = Conversation()
    assert not turn(client, conversation).text_only
    assert conversation.stopped[0]["stopped"] == "talking"
    assert "without calling a tool" in client.prompts[1] and "Maybe the count is wrong" in client.prompts[1]
    assert client.asked[1]["extra_body"] == {"reasoning_effort": "none"}


def test_a_short_word_then_a_call_is_not_talking_nor_is_reasoning_counted_whole():
    short = [("text", "The row rule misses the column: I add it.")]
    client = Streamed(short + [("call", "read", {"program": "a."})], talk_chars=1500)
    assert not turn(client).text_only and len(client.asked) == 1
    thinking = [("thinking", f"step {i} of the idea, in words only. ") for i in range(120)]  # ~4000: counts 1000
    client = Streamed(thinking + [("call", "read", {"program": "a."})], talk_chars=1500)
    assert not turn(client).text_only and len(client.asked) == 1
    client = Streamed(ARGUING + [("call", "read", {"program": "a."})], talk_chars=0)  # off
    assert not turn(client).text_only and len(client.asked) == 1


def test_an_answer_waited_for_past_the_deadline_is_stopped(monkeypatch):
    # in a bench of 5, one answer came after 568s (the server's queue): the deadline is no check between tokens alone
    import asyncio

    class Queued(Streamed):
        async def _stream(self, messages, info):
            await asyncio.sleep(30)
            yield "late"
    client = Queued([])
    client.deadline = time.monotonic() + 0.2
    monkeypatch.setattr("tiger.llm.LEAST_WAIT", 0.1)
    conversation = Conversation()
    begun = time.monotonic()
    with pytest.raises(TimeUp):
        turn(client, conversation)
    assert time.monotonic() - begun < 5 and conversation.stopped[0]["stopped"] == "time"


def test_openai_from_the_environment(monkeypatch):
    """No URL and TIGER_PROVIDER=openai: OpenAI itself, with OPENAI_API_KEY; a URL with /v1: openai by default."""
    monkeypatch.setattr(llm, "load_dotenv", lambda *a, **k: None)  # the repository's .env stays out
    for name in ("TIGER_PROVIDER", "PROVIDER", "TIGER_OLLAMA_URL", "TIGER_BASE_URL", "PROVIDER_BASE_URL",
                 "TIGER_OLLAMA_KEY", "TIGER_API_KEY", "PROVIDER_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    assert (Settings.from_env().provider, Settings.from_env().url) == ("ollama", "http://localhost:11434")
    monkeypatch.setenv("TIGER_PROVIDER", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-1")
    s = Settings.from_env()
    assert (s.provider, s.url, s.key) == ("openai", "https://api.openai.com/v1", "sk-1")
    monkeypatch.delenv("TIGER_PROVIDER")
    monkeypatch.setenv("PROVIDER_BASE_URL", "https://h/lb/v1/")
    s = Settings.from_env()
    assert (s.provider, s.url, s.key) == ("openai", "https://h/lb/v1", "sk-1")
    monkeypatch.setenv("PROVIDER_BASE_URL", "https://h/lb")  # an Ollama server: OPENAI_API_KEY is not its key
    assert (Settings.from_env().provider, Settings.from_env().key) == ("ollama", "")


def test_on_openai_itself_the_profile_decides_reasoning_and_sampling():
    official = Client(Settings(model="gpt-5", url="https://api.openai.com/v1", provider="openai", think="low",
                               top_k=20, top_p=0.9))
    found = official.model_settings()
    assert found["thinking"] == "low" and "extra_body" not in found and found["top_p"] == 0.9
    assert official.model_settings(think=False)["thinking"] is False
    assert "thinking" not in Client(Settings(model="gpt-4.1", url="https://api.openai.com/v1",
                                             provider="openai")).model_settings()
    other = Client(Settings(model="m", url="https://h/v1", provider="openai", think="low", top_k=20))
    assert other.model_settings()["extra_body"] == {"top_k": 20, "reasoning_effort": "low"}  # as before


def test_embeddings_from_an_openai_compatible_endpoint(monkeypatch):
    from tiger import semantic
    monkeypatch.setattr(llm, "load_dotenv", lambda *a, **k: None)
    monkeypatch.setenv("TIGER_PROVIDER", "openai")
    monkeypatch.setenv("TIGER_BASE_URL", "https://h/v1")
    asked = []

    def post(url, json=None, **kwargs):
        asked.append((url, json["model"], json["input"]))
        data = [{"index": i, "embedding": [float(i), 1.0]} for i in range(len(json["input"]))]
        return Answer({"data": list(reversed(data))})  # in any order: by index
    monkeypatch.setattr(semantic.httpx, "post", post)
    assert semantic._embed("emb", ["a", "b"]) == [[0.0, 1.0], [1.0, 1.0]]
    assert asked == [("https://h/v1/embeddings", "emb", ["a", "b"])]
    monkeypatch.delenv("TIGER_EMBED_MODEL", raising=False)
    assert semantic.model_from_env() == semantic.EMBED_MODEL  # an endpoint of our own: the usual model
    monkeypatch.setenv("TIGER_BASE_URL", "https://api.openai.com/v1")
    assert semantic.model_from_env() == semantic.OPENAI_EMBED_MODEL


def test_embeddings_from_a_server_of_their_own(monkeypatch):
    import httpx
    from tiger import semantic
    asked = {}

    def post(url, headers=None, timeout=None, json=None):
        asked.update(url=url, headers=headers)
        return httpx.Response(200, json={"embeddings": [[1.0, 0.0]] * len(json["input"])},
                              request=httpx.Request("POST", url))

    monkeypatch.setenv("TIGER_EMBED_URL", "https://embed.example/lb")
    monkeypatch.setenv("TIGER_EMBED_KEY", "k2")
    monkeypatch.setattr(httpx, "post", post)
    assert semantic._embed("m", ["a"]) == [[1.0, 0.0]]
    assert asked == {"url": "https://embed.example/lb/api/embed", "headers": {"Authorization": "Bearer k2"}}


def test_a_turn_the_server_fails_is_asked_again_a_few_times(monkeypatch):
    from tiger import llm
    monkeypatch.setattr(llm, "SERVER_WAITS", (0, 0))
    asked = []

    async def failing(self, *args, **kwargs):
        asked.append(1)
        if len(asked) <= failures:
            raise llm.ServerError("the server at x: status_code: 500")
        return "answered"

    monkeypatch.setattr(llm.Client, "_turn", failing)
    client = llm.Client.__new__(llm.Client)
    failures = 2
    assert asyncio.run(client.turn(None, llm.Conversation(), "hi", None)) == "answered" and len(asked) == 3
    asked.clear()
    failures = 5
    with pytest.raises(llm.ServerError):
        asyncio.run(client.turn(None, llm.Conversation(), "hi", None))
    assert len(asked) == 3  # the first time, and once for each wait


def test_a_call_the_server_cannot_parse_is_asked_again_at_once(monkeypatch):
    from tiger import llm
    asked, said = [], []

    async def garbled(self, agent, conversation, text, deps, progress, answered, penalty, think, watch):
        asked.append(penalty)
        if len(asked) <= failures:
            raise llm.Malformed("the server at x: invalid character '}' after array element")
        return "answered"

    monkeypatch.setattr(llm.Client, "_turn", garbled)
    client = llm.Client.__new__(llm.Client)
    failures = 2
    progress = lambda kind, piece, tokens, seconds: said.append(piece)  # noqa: E731
    assert asyncio.run(client.turn(None, llm.Conversation(), "hi", None, progress)) == "answered"
    assert asked == [None, None, llm.PENALTY]  # the second time again: away from the same answer
    assert "could not parse the model's answer" in said[0]
    asked.clear()
    failures = 5
    with pytest.raises(llm.LLMError):
        asyncio.run(client.turn(None, llm.Conversation(), "hi", None))
    assert len(asked) == 3
    assert llm.MALFORMED.search("invalid character '}' after array element")
    assert not llm.MALFORMED.search("status_code: 500, model not found")


def test_an_answer_cut_for_reasoning_is_given_back_where_it_got():
    from tiger import llm
    planning = "I will write the encoding.\n```asp\n" + "\n".join(f"rule{i}(X) :- base(X)." for i in range(10))
    kept = llm.kept_of_cut(planning)  # a code block not closed: the cut came while it was written
    assert "rule9(X) :- base(X)." in kept and "put it in the call now" in kept
    kept = llm.kept_of_cut("first a long thought " * 100 + "so the program counter moves at each step")
    assert kept.endswith("you can edit it after") and "program counter moves at each step" in kept
    assert len(kept) < llm.KEPT_END + 300
    reminder = llm.TALK_REMINDER.format(chars=9000, start="I will...", kept=llm.kept_of_cut(planning))
    assert "rule0(X)" in reminder and reminder.rstrip().endswith("</system-reminder>")


def test_an_answer_cut_again_gets_where_it_got_and_acts(monkeypatch):
    from tiger import llm
    texts = []

    async def cutting(self, agent, conversation, text, deps, progress, answered, penalty, think, watch):
        texts.append((text, think))
        if len(texts) <= 2:  # the server reasons even when asked not to: cut twice
            conversation.stopped.append({"stopped": "reasoning", "content": "",
                                         "thinking": "the moves need a horizon; I will bound the heights"})
            raise llm.Cut("the answer reasoned 8000 tokens without acting")
        return "acted"

    monkeypatch.setattr(llm.Client, "_turn", cutting)
    client = llm.Client.__new__(llm.Client)
    assert asyncio.run(client.turn(None, llm.Conversation(), "q", None)) == "acted"
    assert texts[1][1] is False and "reasoned until it was cut" in texts[1][0]
    assert "cut again before any tool call" in texts[2][0] and "bound the heights" in texts[2][0]


def test_a_call_to_a_tool_not_offered_is_asked_again_with_the_tools_offered(monkeypatch):
    from tiger import llm
    texts = []

    async def unknown(self, agent, conversation, text, deps, progress, answered, penalty, think, watch):
        texts.append(text)
        if len(texts) <= failures:
            raise llm.UnknownTool("the server at x: tool 'plan' not found", "plan")
        return "answered"

    class Deps:
        only = None

        def offered(self, only):
            return [{"function": {"name": "write"}}, {"function": {"name": "edit"}}]

    monkeypatch.setattr(llm.Client, "_turn", unknown)
    client = llm.Client.__new__(llm.Client)
    failures = 1
    assert asyncio.run(client.turn(None, llm.Conversation(), None, Deps())) == "answered"
    assert texts[0] is None and "plan is not a tool offered now: call one of write, edit" in texts[1]
    texts.clear()
    failures = 5
    with pytest.raises(llm.LLMError):
        asyncio.run(client.turn(None, llm.Conversation(), None, Deps()))
    assert len(texts) == llm.MALFORMED_TRIES + 1
    assert llm.UNKNOWN_TOOL.search("status_code: 500, tool 'plan' not found").group(1) == "plan"


def test_an_answer_cut_inside_a_tool_call_is_a_cut_not_an_error():
    said = "status_code: 500, model_name: m, body: {'message': 'nemochonk: the response ended inside a tool call'}"
    assert llm.CUT_IN_CALL.search(said) and not llm.MALFORMED.search(said)
