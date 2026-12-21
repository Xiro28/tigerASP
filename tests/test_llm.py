"""The LLM: a tool call the server cannot read (Ollama: "error parsing tool call") is never sent again as it is; the
usage of every call; the check of the servers."""

from core.llm import LLM, RejectedToolCall


def test_a_call_the_server_cannot_read_as_xml_is_rejected():
    import httpx
    from core.llm import unread_call
    response = httpx.Response(500, json={"error": "XML syntax error on line 331: unexpected EOF"}, request=httpx.Request("POST", "http://x"))
    try:
        unread_call(response)
        assert False, "not rejected"
    except RejectedToolCall as error:
        assert error.raw == "" and error.why.startswith("the LLM server answered") is False and "XML syntax error" in error.why


def test_every_call_is_in_the_usage_with_its_tag_and_its_tokens():
    class Counting(LLM):
        def _send(self, url, body):
            return {"message": {"role": "assistant", "content": "" if self.calls else "ok"}, "done_reason": "length" if self.calls else "stop",
                    "prompt_eval_count": 700, "eval_count": 30}

        def _stream(self, url, body):
            return self._send(url, body)
    llm = Counting(max_tokens=30)
    with llm.tagged(where="direct", state="WRITE"):
        llm.chat([{"role": "user", "content": "x"}], think="false")
        llm.calls += 1
        with llm.tagged(state="FIX"), llm.timed("run"):
            llm.chat([{"role": "user", "content": "u"}], think="low")
    first, second, run = llm.usage
    assert first | {"seconds": 0} == {"where": "direct", "state": "WRITE", "kind": "llm", "seconds": 0, "reasoning": False, "read": 700,
                                      "generated": 30, "cut": False, "empty": False}
    assert second["state"] == "FIX" and second["reasoning"] and second["cut"] and second["empty"]
    assert run["kind"] == "run" and run["state"] == "FIX" and llm.tag == {} and llm.tokens == 1460


def test_tigerasp_does_not_start_without_its_server_its_model_or_its_embedder(monkeypatch):
    import httpx
    import pytest
    import run
    from support.workers import Workers
    monkeypatch.delenv("EMBED_URL", raising=False)
    monkeypatch.delenv("EMBED_MODEL", raising=False)
    served = {"models": [{"name": "gpt-oss:20b"}, {"name": "qwen3-embedding:8b"}]}

    def answering(url, headers, timeout):
        asked.append(url)
        return httpx.Response(200, json=served, request=httpx.Request("GET", url))
    asked = []
    monkeypatch.setattr(httpx, "get", answering)
    assert run.missing(Workers([LLM()])) == [] and asked == ["http://localhost:11434/api/tags"]  # asked once
    assert run.missing(Workers([LLM(model="nothing:1b")])) == [
        "the LLM: the server at http://localhost:11434 has no model nothing:1b; check PROVIDER_BASE_URL, PROVIDER and MODEL_NAME"]
    served = {"models": [{"name": "gpt-oss:20b"}]}
    assert run.missing(Workers([LLM()])) == [
        "the embedder of the template search: the server at http://localhost:11434 has no model qwen3-embedding:8b; check EMBED_URL and EMBED_MODEL"]

    def down(url, headers, timeout):
        raise httpx.ConnectError("refused")
    monkeypatch.setattr(httpx, "get", down)
    with pytest.raises(SystemExit, match="tigerASP cannot start:\n- the LLM: no server answers at http://localhost:11434"):
        run.ready(Workers([LLM()]))


def test_a_loop_is_a_sentence_of_prose_said_again_and_again_not_a_line_of_code():
    from core.llm import looping
    said = "Let me try a different approach to the horizon. "
    assert looping("First I read the bottles. " + said * 5, 6) is None
    sentence, at = looping("First I read the bottles. " + said * 6, 6)
    assert sentence == "Let me try a different approach to the horizon." and at == len("First I read the bottles. ") + len(said)
    assert looping("move(T,F,TO) :- step(T), bottle(F), bottle(TO).\n" * 9, 6) is None  # a draft of code, written again


def test_a_streamed_answer_whose_reasoning_loops_is_stopped_with_the_reasoning_before_the_loop(monkeypatch):
    import json
    from contextlib import contextmanager
    import core.llm as llm_module
    said = "I keep going in circles on the horizon. "
    chunks = [{"message": {"thinking": "Read it first. "}}] + [{"message": {"thinking": said}}] * 40 + [{"message": {"content": "never"}, "done": True}]
    sent = []

    class Response:
        status_code = 200

        def iter_lines(self):
            for chunk in chunks:
                sent.append(chunk)
                yield json.dumps(chunk)

    @contextmanager
    def stream(*args, **kwargs):
        yield Response()
    monkeypatch.setattr(llm_module.httpx, "stream", stream)
    monkeypatch.setattr(llm_module, "STREAM_EVERY", 0)
    llm = LLM(loop_repeats=6)
    message = llm.chat([{"role": "user", "content": "x"}], think="low")
    assert message["looped"] == "I keep going in circles on the horizon." and message["content"] == ""
    assert message["thinking"] == "Read it first. " + said  # up to where the sentence comes the second time
    assert len(sent) < len(chunks) and llm.usage[-1]["looped"] and llm.usage[-1]["empty"]  # stopped before its end
