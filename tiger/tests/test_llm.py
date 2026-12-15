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
