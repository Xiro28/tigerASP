"""The Ollama client, on a fake stream."""

import json
from contextlib import contextmanager

import pytest

from tiger import llm
from tiger.llm import Conversation, LLMError, Ollama, Settings


def fake_stream(parts: list[dict], sent: list[dict]):
    @contextmanager
    def stream(method, url, json=None, headers=None, timeout=None):
        sent.append(json)

        class Response:
            status_code = 200

            def iter_lines(self):
                return (__import__("json").dumps(p) for p in parts)
        yield Response()
    return stream


def test_an_answer(monkeypatch):
    sent = []
    parts = [{"message": {"thinking": "hmm"}}, {"message": {"content": "an answer"}},
             {"done": True, "done_reason": "stop", "prompt_eval_count": 10, "eval_count": 5,
              "prompt_eval_duration": 250_000_000}]
    monkeypatch.setattr(llm.httpx, "stream", fake_stream(parts, sent))
    conversation = Conversation()
    settings = Settings(model="m", url="u", think=False, max_tokens=100, num_ctx=1000)
    assert Ollama(settings).turn(conversation, "q", [], system="s")["content"] == "an answer"
    assert sent[0]["options"]["num_predict"] == 100 and sent[0]["options"]["num_ctx"] == 1000 and sent[0]["think"] is False
    assert "tools" not in sent[0] and [m["role"] for m in sent[0]["messages"]] == ["system", "user"]
    assert conversation.messages[-1] == {"role": "assistant", "content": "an answer", "thinking": "hmm"}
    assert conversation.calls[0]["done_reason"] == "stop" and conversation.calls[0]["prompt_seconds"] == 0.25


def test_an_answer_cut_by_the_context_window_is_not_asked_again(monkeypatch):
    sent = []
    parts = [{"message": {"thinking": "a long thought"}},
             {"done": True, "done_reason": "length", "prompt_eval_count": 900, "eval_count": 100}]
    monkeypatch.setattr(llm.httpx, "stream", fake_stream(parts, sent))
    conversation = Conversation()
    with pytest.raises(llm.Cut, match="cut after 100 tokens of reasoning: .*TIGER_NUM_CTX"):
        Ollama(Settings(model="m", url="u", max_tokens=100, num_ctx=1000)).turn(conversation, "q", [])
    assert len(sent) == 1 and conversation.messages[-1]["thinking"] == "a long thought"
    json.dumps(conversation.dump())  # still saved as it is


def test_an_answer_cut_at_the_cap_is_asked_again_once_to_act_without_reasoning(monkeypatch):
    sent = []
    cut = [{"message": {"thinking": "planning everything"}},
           {"done": True, "done_reason": "length", "prompt_eval_count": 10, "eval_count": 100}]
    acted = [{"message": {"tool_calls": [{"function": {"name": "write", "arguments": {"program": "a."}}}]}},
             {"done": True, "done_reason": "stop"}]
    monkeypatch.setattr(llm.httpx, "stream", streams(cut, acted, sent=sent))
    conversation = Conversation()
    message = Ollama(Settings(model="m", url="u", max_tokens=100, think=True)).turn(conversation, "q", [])
    assert llm.tool_calls_of(message)[0].name == "write"
    assert sent[0]["think"] is True and sent[1]["think"] is False
    assert [m["role"] for m in sent[1]["messages"]] == ["user", "user"]  # the cut answer is not sent back
    assert "reasoned until it was cut" in sent[1]["messages"][-1]["content"]
    assert conversation.messages[1]["stopped"] == "cut" and conversation.calls[1]["think"] is False
    monkeypatch.setattr(llm.httpx, "stream", streams(cut, cut))
    with pytest.raises(llm.Cut):  # cut again: the turn fails
        Ollama(Settings(model="m", url="u", max_tokens=100)).turn(Conversation(), "q", [])


def test_a_loop_is_stopped_and_asked_again_with_a_penalty(monkeypatch):
    sent = []
    loop = [{"message": {"thinking": "Let me recall the syntax of the aggregates, again.\n"}}] * 400
    answer = [{"message": {"content": "out of the loop"}}, {"done": True, "done_reason": "stop"}]
    streams = iter([loop, answer])

    @contextmanager
    def stream(method, url, json=None, headers=None, timeout=None):
        sent.append(json)
        parts = next(streams)

        class Response:
            status_code = 200

            def iter_lines(self):
                return (__import__("json").dumps(p) for p in parts)
        yield Response()
    monkeypatch.setattr(llm.httpx, "stream", stream)
    conversation = Conversation()
    assert Ollama(Settings(model="m", url="u")).turn(conversation, "q", [])["content"] == "out of the loop"
    assert "presence_penalty" not in sent[0]["options"] and sent[1]["options"]["presence_penalty"] == 1.5
    assert [m["role"] for m in sent[1]["messages"]] == ["user"]  # the stopped answer is not sent back
    assert conversation.calls[0]["done_reason"] == "repeating" and conversation.calls[0]["tokens"] == 200


def test_repeating():
    assert llm.repeating("intro line that is long enough\n" + "the same long line again\n" * 6) == "the same long line again"
    assert llm.repeating("".join(f"a different long line {i}\n" for i in range(20))) == ""


# ---------------------------------------------------------------- the server's answers, one case each

def streams(*answers, status=200, sent=None):
    """httpx.stream answering each call with the next list of parts (raw lines when a part is a str)."""
    queue = list(answers)

    @contextmanager
    def stream(method, url, json=None, headers=None, timeout=None):
        if sent is not None:
            sent.append(json)
        parts = queue.pop(0)
        if isinstance(parts, Exception):
            raise parts

        class Response:
            status_code = status
            text = "the server says no"

            def read(self):
                return b""

            def iter_lines(self):
                return (p if isinstance(p, str) else __import__("json").dumps(p) for p in parts)
        yield Response()
    return stream


def answer(content: str) -> list:
    return [{"message": {"content": content}}, {"done": True, "done_reason": "stop"}]


def say(monkeypatch, *answers, settings=None, **kwargs) -> str:
    """The content of a turn on a server that gives these answers."""
    monkeypatch.setattr(llm.httpx, "stream", streams(*answers, **kwargs))
    return Ollama(settings or Settings(model="m", url="u")).turn(Conversation(), "q", [])["content"]


@pytest.mark.parametrize("value, think", [("", None), ("default", None), ("ON", True), ("no", False),
                                          ("medium", "medium")])
def test_think_values(value, think):
    assert llm._think(value) == think


def test_check(monkeypatch):
    class Tags:
        def __init__(self, names):
            self.names = names

        def raise_for_status(self):
            pass

        def json(self):
            return {"models": [{"name": n} for n in self.names]}

    def down(*args, **kwargs):
        raise llm.httpx.ConnectError("refused")
    ollama = Ollama(Settings(model="qwen", url="http://x"))
    monkeypatch.setattr(llm.httpx, "get", down)
    assert "does not answer: refused" in ollama.check()
    monkeypatch.setattr(llm.httpx, "get", lambda *a, **k: Tags(["other:7b"]))
    assert ollama.check() == "the server at http://x has no model qwen"
    monkeypatch.setattr(llm.httpx, "get", lambda *a, **k: Tags(["qwen:latest"]))
    assert ollama.check() == ""


def test_a_second_loop_fails(monkeypatch):
    loop = [{"message": {"thinking": "Let me recall the syntax of the aggregates, again.\n"}}] * 400
    with pytest.raises(llm.Repeating, match="repeats itself after 200 tokens"):
        say(monkeypatch, loop, loop)


def test_the_seed_changes_with_each_call(monkeypatch):
    sent = []
    monkeypatch.setattr(llm.httpx, "stream", streams(answer("a"), answer("b"), sent=sent))
    ollama, conversation = Ollama(Settings(model="m", url="u", seed=7)), Conversation()
    ollama.turn(conversation, "q", [])
    ollama.turn(conversation, "q", [])
    assert [s["options"]["seed"] for s in sent] == [7, 8]


def test_server_errors(monkeypatch):
    with pytest.raises(LLMError, match="Ollama answered 500: the server says no"):
        say(monkeypatch, [], status=500)
    with pytest.raises(LLMError, match="Ollama: model not found"):
        say(monkeypatch, ["", {"error": "model not found"}])
    with pytest.raises(LLMError, match="the Ollama server at u: refused"):
        say(monkeypatch, llm.httpx.ConnectError("refused"))
    with pytest.raises(LLMError, match="no answer within"):
        say(monkeypatch, answer("a"), settings=Settings(model="m", url="u", timeout=-1))


def test_progress(monkeypatch):
    seen = []
    monkeypatch.setattr(llm.httpx, "stream", streams([{"message": {"thinking": "hm"}}, *answer("a")]))
    Ollama(Settings(model="m", url="u", max_tokens=50)).turn(Conversation(), "q", [],
                                                             progress=lambda *a: seen.append(a[:3]))
    assert seen[0] == ("thinking", "hm", 1) and seen[1][0] == "text" and seen[1][2] == 2


def test_each_provider_has_its_client(monkeypatch):
    monkeypatch.setattr(llm.httpx, "get", lambda *a, **k: pytest.fail("no call to a server of another provider"))
    assert "this client speaks to an Ollama server" in Ollama(Settings(model="m", url="u", provider="openai")).check()
    assert "without /v1" in Ollama(Settings(model="m", url="https://api.example.org/v1")).check()
    assert isinstance(llm.client(Settings(model="m", url="u", provider="openai")), llm.OpenAI)
    assert isinstance(llm.client(Settings(model="m", url="u")), Ollama)
    assert "with its /v1" in llm.OpenAI(Settings(model="m", url="https://h", provider="openai")).check()


def sse(*chunks: dict) -> list[str]:
    return [f"data: {json.dumps(c)}" for c in chunks] + ["data: [DONE]"]


def test_an_openai_compatible_answer(monkeypatch):
    sent = []
    monkeypatch.setattr(llm.httpx, "stream", streams(sse(
        {"choices": [{"delta": {"reasoning_content": "hm"}}]},
        {"choices": [{"delta": {"content": "an "}}]},
        {"choices": [{"delta": {"content": "answer"}, "finish_reason": "stop"}]},
        {"choices": [], "usage": {"prompt_tokens": 10, "completion_tokens": 3}}), sent=sent))
    settings = Settings(model="m", url="https://h/v1", provider="openai", think="low", seed=5)
    conversation = Conversation()
    assert llm.OpenAI(settings).turn(conversation, "q", [], system="s")["content"] == "an answer"
    body = sent[0]
    assert body["reasoning_effort"] == "low" and body["seed"] == 5 and body["messages"][0]["role"] == "system"
    assert conversation.calls[0]["tokens"] == 3 and conversation.messages[-1]["thinking"] == "hm"


def test_a_cut_openai_answer_is_asked_again_once_then_an_error(monkeypatch):
    sent = []
    cut = sse({"choices": [{"delta": {"content": "a long plan"}, "finish_reason": "length"}]})
    monkeypatch.setattr(llm.httpx, "stream", streams(cut, cut, sent=sent))
    with pytest.raises(LLMError, match="cut"):
        llm.OpenAI(Settings(model="m", url="https://h/v1", provider="openai")).turn(Conversation(), "q", [])
    assert "reasoning_effort" not in sent[0] and sent[1]["reasoning_effort"] == "low"


def test_top_p_and_top_k(monkeypatch):
    for name in ("TIGER_TOP_P", "TOP_P", "TIGER_TOP_K", "TOP_K", "TIGER_PROVIDER", "PROVIDER"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(llm, "load_dotenv", lambda *a, **k: None)
    monkeypatch.setenv("TOP_P", "0.95")
    monkeypatch.setenv("TOP_K", "20")
    monkeypatch.setenv("PROVIDER", "Ollama")
    s = Settings.from_env()
    assert (s.top_p, s.top_k, s.provider) == (0.95, 20, "ollama")
    sent = []
    monkeypatch.setattr(llm.httpx, "stream", streams(answer("a"), answer("a"), sent=sent))
    Ollama(s).turn(Conversation(), "q", [])
    Ollama(Settings(model="m", url="u")).turn(Conversation(), "q", [])
    assert (sent[0]["options"]["top_p"], sent[0]["options"]["top_k"]) == (0.95, 20)
    assert "top_p" not in sent[1]["options"] and "top_k" not in sent[1]["options"]


def test_a_loop_without_line_breaks_is_caught():
    passage = "Node3 pred=4, node4 pred=3, node1 pred=2? Then succ 1->2, 2->3, 3->4, 4->3: node3 has two preds. "
    assert llm.repeating("We need to decide. " * 3 + passage * 60)
    assert not llm.repeating("".join(f"step {i}: the value of cell {i} is {i * 7 % 13}. " for i in range(400)))


TOOL = {"type": "function", "function": {"name": "run", "parameters": {"type": "object", "properties": {}}}}


def test_a_turn_with_tools_on_ollama(monkeypatch):
    sent = []
    monkeypatch.setattr(llm.httpx, "stream", streams(
        [{"message": {"thinking": "run it"}},
         {"message": {"tool_calls": [{"function": {"name": "run", "arguments": {"program": "a."}}}]}},
         {"done": True, "done_reason": "stop"}],
        answer("done"), sent=sent))
    client, conversation = Ollama(Settings(model="m", url="u")), Conversation()
    message = client.turn(conversation, "q", [TOOL], system="s")
    assert sent[0]["tools"] == [TOOL]
    [call] = llm.tool_calls_of(message)
    assert (call.name, call.arguments) == ("run", {"program": "a."})
    client.tool_result(conversation, call, "1 answer set")
    client.turn(conversation, None, [TOOL])
    assert sent[1]["messages"][-2]["tool_calls"] and "thinking" not in sent[1]["messages"][-2]
    assert sent[1]["messages"][-1] == {"role": "tool", "content": "1 answer set", "tool_name": "run"}


def test_a_turn_with_tools_on_an_openai_compatible_endpoint(monkeypatch):
    sent = []
    monkeypatch.setattr(llm.httpx, "stream", streams(sse(
        {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "c1", "function": {"name": "run", "arguments": '{"prog'}}]}}]},
        {"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": 'ram": "a."}'}}]}}]},
        {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]}), sse(
        {"choices": [{"delta": {"content": "ok"}, "finish_reason": "stop"}]}), sent=sent))
    client = llm.OpenAI(Settings(model="m", url="https://h/v1", provider="openai"))
    conversation = Conversation()
    [call] = llm.tool_calls_of(client.turn(conversation, "q", [TOOL]))
    assert (call.id, call.name, call.arguments) == ("c1", "run", {"program": "a."})
    assert sent[0]["tools"] == [TOOL]
    client.tool_result(conversation, call, "1 answer set")
    client.turn(conversation, None, [TOOL])
    assert sent[1]["messages"][-1] == {"role": "tool", "tool_call_id": "c1", "content": "1 answer set"}
    assert sent[1]["messages"][-2]["tool_calls"][0]["function"]["arguments"] == '{"program": "a."}'


def test_a_conversation_is_saved_as_readable_yaml(tmp_path):
    conversation = Conversation(messages=[{"role": "user", "content": "line one  \nline two\n"},
                                          {"role": "assistant", "content": "ok", "tool_calls": [
                                              {"function": {"name": "run", "arguments": {"program": "a.\nb :- a."}}}]}],
                                calls=[{"seconds": 1.5}])
    conversation.save(tmp_path / "c.yaml")
    text = (tmp_path / "c.yaml").read_text()
    assert "content: |\n    line one\n    line two\n" in text and "program: |-\n" in text
    assert text.index("calls:") < text.index("messages:")
    saved = llm.load_conversation(tmp_path / "c.yaml")
    assert saved["messages"][0]["content"] == "line one\nline two\n" and saved["calls"] == [{"seconds": 1.5}]
    (tmp_path / "old.json").write_text(json.dumps({"messages": [], "calls": [{"tokens": 3}]}))
    assert llm.load_conversation(tmp_path / "old.json")["calls"] == [{"tokens": 3}]


def test_the_context_loaded_on_the_server_is_adopted(monkeypatch):
    """A request with another num_ctx makes Ollama load the model again, and lose its cache of the conversation."""
    class Answer:
        def __init__(self, data):
            self.data = data

        def raise_for_status(self):
            pass

        def json(self):
            return self.data

    loaded = {"models": [{"name": "m:latest", "model": "m:latest", "context_length": 262144}]}
    monkeypatch.setattr(llm.httpx, "get", lambda url, **kw: Answer(loaded if url.endswith("/api/ps") else
                                                                    {"models": [{"name": "m:latest"}]}))
    ollama = Ollama(Settings(model="m", url="u"))
    assert ollama.check() == "" and ollama.settings.num_ctx == 262144
    given = Ollama(Settings(model="m", url="u", num_ctx=32768, num_ctx_given=True))
    assert given.check() == "" and given.settings.num_ctx == 32768  # TIGER_NUM_CTX decides
    loaded["models"][0]["context_length"] = 4096  # too small to work with: the default stays
    small = Ollama(Settings(model="m", url="u"))
    assert small.check() == "" and small.settings.num_ctx == 65536
    loaded["models"] = []  # not loaded
    assert Ollama(Settings(model="m", url="u")).check() == "" and ollama.loaded_context() == 0


def test_reasoning_past_the_budget_is_cut_and_asked_again_without_reasoning(monkeypatch):
    sent = []
    long = [{"message": {"thinking": f"step {i} "}} for i in range(200)] + [{"done": True, "done_reason": "stop"}]
    acted = [{"message": {"tool_calls": [{"function": {"name": "write", "arguments": {"program": "a."}}}]}},
             {"done": True, "done_reason": "stop"}]
    monkeypatch.setattr(llm.httpx, "stream", streams(long, acted, sent=sent))
    conversation = Conversation()
    message = Ollama(Settings(model="m", url="u", think=True, think_tokens=100)).turn(conversation, "q", [])
    assert llm.tool_calls_of(message)[0].name == "write" and sent[1]["think"] is False
    assert conversation.calls[0]["done_reason"] == "reasoning" and conversation.calls[0]["tokens"] == 100
    assert conversation.messages[1]["stopped"] == "cut"


def test_an_answer_that_writes_is_not_cut_by_the_budget(monkeypatch):
    parts = [{"message": {"thinking": "t "}}] * 20 + [{"message": {"content": "w "}}] * 200 + [{"done": True}]
    monkeypatch.setattr(llm.httpx, "stream", streams(parts))
    message = Ollama(Settings(model="m", url="u", think_tokens=100)).turn(Conversation(), "q", [])
    assert message["content"].startswith("w ")


def test_an_answer_past_the_deadline_is_stopped(monkeypatch):
    import time
    parts = [{"message": {"thinking": "t "}}] * 100 + [{"done": True}]
    monkeypatch.setattr(llm.httpx, "stream", streams(parts))
    client = Ollama(Settings(model="m", url="u", think_tokens=0))
    client.deadline = time.monotonic() - 1
    conversation = Conversation()
    with pytest.raises(llm.TimeUp):
        client.turn(conversation, "q", [])
    assert conversation.messages[-1]["stopped"] == "time"
