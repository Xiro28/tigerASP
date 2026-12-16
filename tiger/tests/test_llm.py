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
    parts = [{"message": {"thinking": "hmm"}}, {"message": {"content": '{"a": 1}'}},
             {"done": True, "done_reason": "stop", "prompt_eval_count": 10, "eval_count": 5}]
    monkeypatch.setattr(llm.httpx, "stream", fake_stream(parts, sent))
    conversation = Conversation()
    settings = Settings(model="m", url="u", think=False, max_tokens=100, num_ctx=1000)
    assert Ollama(settings).ask(conversation, "q", {"type": "object"}, system="s") == {"a": 1}
    assert sent[0]["options"]["num_predict"] == 100 and sent[0]["options"]["num_ctx"] == 1000 and sent[0]["think"] is False
    assert conversation.messages[-1] == {"role": "assistant", "content": '{"a": 1}', "thinking": "hmm"}
    assert conversation.calls[0]["done_reason"] == "stop"


@pytest.mark.parametrize("prompt, tokens, limit", [(10, 100, "TIGER_MAX_TOKENS"), (900, 100, "TIGER_NUM_CTX")])
def test_a_cut_answer_is_not_asked_again(monkeypatch, prompt, tokens, limit):
    sent = []
    parts = [{"message": {"thinking": "a long thought"}},
             {"done": True, "done_reason": "length", "prompt_eval_count": prompt, "eval_count": tokens}]
    monkeypatch.setattr(llm.httpx, "stream", fake_stream(parts, sent))
    conversation = Conversation()
    with pytest.raises(LLMError, match=f"cut after {tokens} tokens of reasoning: .*{limit}"):
        Ollama(Settings(model="m", url="u", max_tokens=100, num_ctx=1000)).ask(conversation, "q", {})
    assert len(sent) == 1 and conversation.messages[-1]["thinking"] == "a long thought"
    json.dumps(conversation.dump())  # still saved as it is


def test_a_loop_is_stopped_and_asked_again_with_a_penalty(monkeypatch):
    sent = []
    loop = [{"message": {"thinking": "Let me recall the syntax of the aggregates, again.\n"}}] * 400
    answer = [{"message": {"content": '{"a": 2}'}}, {"done": True, "done_reason": "stop"}]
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
    assert Ollama(Settings(model="m", url="u")).ask(conversation, "q", {}) == {"a": 2}
    assert "presence_penalty" not in sent[0]["options"] and sent[1]["options"]["presence_penalty"] == 1.5
    assert [m["role"] for m in sent[1]["messages"]] == ["user"]  # the stopped answer is not sent back
    assert conversation.calls[0]["done_reason"] == "repeating" and conversation.calls[0]["tokens"] == 200


def test_repeating():
    assert llm.repeating("intro line that is long enough\n" + "the same long line again\n" * 6) == "the same long line again"
    assert llm.repeating("".join(f"a different long line {i}\n" for i in range(20))) == ""


def test_thinking_per_action(monkeypatch):
    monkeypatch.setenv("TIGER_THINK", "true")
    monkeypatch.setenv("TIGER_THINK_DECIDE", "false")
    monkeypatch.setattr(llm, "load_dotenv", lambda *a, **k: None)
    s = Settings.from_env()
    assert s.think_for("decide") is False and s.think_for("encode") is True and s.think_for(None) is True
    sent = []
    monkeypatch.setattr(llm.httpx, "stream", fake_stream([{"message": {"content": "{}"}}, {"done": True}], sent))
    Ollama(s).ask(Conversation(), "q", {}, action="decide")
    assert sent[0]["think"] is False


def test_decisions_do_not_reason_by_default(monkeypatch):
    monkeypatch.setenv("TIGER_THINK", "true")
    monkeypatch.delenv("TIGER_THINK_DECIDE", raising=False)
    monkeypatch.setattr(llm, "load_dotenv", lambda *a, **k: None)
    s = Settings.from_env()
    assert s.think_for("decide") is False and s.think_for("encode") is True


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


def ask(monkeypatch, *answers, settings=None, **kwargs):
    monkeypatch.setattr(llm.httpx, "stream", streams(*answers, **kwargs))
    return Ollama(settings or Settings(model="m", url="u")).ask(Conversation(), "q", {})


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
        ask(monkeypatch, loop, loop)


def test_an_answer_that_is_not_json_is_asked_again_once(monkeypatch):
    assert ask(monkeypatch, answer("not json"), answer('{"a": 1}')) == {"a": 1}
    with pytest.raises(LLMError, match="did not answer with a JSON object"):
        ask(monkeypatch, answer("[1, 2]"), answer("still not"))


def test_the_seed_changes_with_each_call(monkeypatch):
    sent = []
    monkeypatch.setattr(llm.httpx, "stream", streams(answer('{"a": 1}'), answer('{"a": 2}'), sent=sent))
    ollama, conversation = Ollama(Settings(model="m", url="u", seed=7)), Conversation()
    ollama.ask(conversation, "q", {})
    ollama.ask(conversation, "q", {})
    assert [s["options"]["seed"] for s in sent] == [7, 8]


def test_server_errors(monkeypatch):
    with pytest.raises(LLMError, match="Ollama answered 500: the server says no"):
        ask(monkeypatch, [], status=500)
    with pytest.raises(LLMError, match="Ollama: model not found"):
        ask(monkeypatch, ["", {"error": "model not found"}])
    with pytest.raises(LLMError, match="the Ollama server at u: refused"):
        ask(monkeypatch, llm.httpx.ConnectError("refused"))
    with pytest.raises(LLMError, match="no answer within"):
        ask(monkeypatch, answer('{"a": 1}'), settings=Settings(model="m", url="u", timeout=-1))


def test_progress(monkeypatch):
    seen = []
    monkeypatch.setattr(llm.httpx, "stream", streams([{"message": {"thinking": "hm"}}, *answer('{"a": 1}')]))
    Ollama(Settings(model="m", url="u", max_tokens=50)).ask(Conversation(), "q", {}, progress=seen.append)
    assert seen[0].startswith("m: thinking, 1 of 50 tokens") and seen[1].startswith("m: writing, 2 of 50 tokens")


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
        {"choices": [{"delta": {"content": '{"a":'}}]},
        {"choices": [{"delta": {"content": ' 1}'}, "finish_reason": "stop"}]},
        {"choices": [], "usage": {"prompt_tokens": 10, "completion_tokens": 3}}), sent=sent))
    settings = Settings(model="m", url="https://h/v1", provider="openai", think="low", seed=5)
    conversation = Conversation(sample=1)
    assert llm.OpenAI(settings).ask(conversation, "q", {"type": "object"}, system="s") == {"a": 1}
    body = sent[0]
    assert body["response_format"]["json_schema"]["schema"] == {"type": "object"}
    assert body["reasoning_effort"] == "low" and body["seed"] == 1005 and body["messages"][0]["role"] == "system"
    assert conversation.calls[0]["tokens"] == 3 and conversation.messages[-1]["thinking"] == "hm"


def test_a_cut_openai_answer_is_an_error(monkeypatch):
    monkeypatch.setattr(llm.httpx, "stream", streams(sse(
        {"choices": [{"delta": {"content": '{"a":'}, "finish_reason": "length"}]})))
    with pytest.raises(LLMError, match="cut"):
        llm.OpenAI(Settings(model="m", url="https://h/v1", provider="openai")).ask(Conversation(), "q", {})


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
    monkeypatch.setattr(llm.httpx, "stream", streams(answer('{"a": 1}'), answer('{"a": 1}'), sent=sent))
    Ollama(s).ask(Conversation(), "q", {})
    Ollama(Settings(model="m", url="u")).ask(Conversation(), "q", {})
    assert (sent[0]["options"]["top_p"], sent[0]["options"]["top_k"]) == (0.95, 20)
    assert "top_p" not in sent[1]["options"] and "top_k" not in sent[1]["options"]


def test_a_loop_without_line_breaks_is_caught():
    passage = "Node3 pred=4, node4 pred=3, node1 pred=2? Then succ 1->2, 2->3, 3->4, 4->3: node3 has two preds. "
    assert llm.repeating("We need to decide. " * 3 + passage * 60)
    assert not llm.repeating("".join(f"step {i}: the value of cell {i} is {i * 7 % 13}. " for i in range(400)))


def test_an_answer_put_in_the_reasoning_is_taken(monkeypatch):
    parts = [{"message": {"thinking": '{"reason": "one structure",'}}, {"message": {"thinking": ' "subproblems": []}'}},
             {"done": True, "done_reason": "stop"}]
    sent = []
    monkeypatch.setattr(llm.httpx, "stream", streams(parts, sent=sent))
    assert Ollama(Settings(model="m", url="u")).ask(Conversation(), "q", {}) == {"reason": "one structure",
                                                                               "subproblems": []}
    assert len(sent) == 1  # not asked again
    assert llm.answer_of({"content": "", "thinking": "let me think {not json}"}) is None
    assert llm.answer_of({"content": '{"a": 1}', "thinking": '{"b": 2}'}) == {"a": 1}
