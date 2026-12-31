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
        def _send(self, url, body, most=0, until=None):
            return {"message": {"role": "assistant", "content": "" if self.calls else "ok"}, "done_reason": "length" if self.calls else "stop",
                    "prompt_eval_count": 700, "eval_count": 30}

        def _stream(self, url, body, most=0, until=None):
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
    served = {"models": [{"name": "qwen3.8:27b"}, {"name": "qwen3-embedding:8b"}]}

    def answering(url, headers, timeout):
        asked.append(url)
        return httpx.Response(200, json=served, request=httpx.Request("GET", url))
    asked = []
    monkeypatch.setattr(httpx, "get", answering)
    assert run.missing(Workers([LLM()])) == [] and asked == ["http://localhost:11434/api/tags"]  # asked once
    assert run.missing(Workers([LLM(model="nothing:1b")])) == [
        "the LLM: the server at http://localhost:11434 has no model nothing:1b; check PROVIDER_BASE_URL, PROVIDER and MODEL_NAME"]
    served = {"models": [{"name": "qwen3.8:27b"}]}
    assert run.missing(Workers([LLM()])) == [
        "the embedder of the template search: the server at http://localhost:11434 has no model qwen3-embedding:8b; check EMBED_URL and EMBED_MODEL"]

    def down(url, headers, timeout):
        raise httpx.ConnectError("refused")
    monkeypatch.setattr(httpx, "get", down)
    with pytest.raises(SystemExit, match="tigerASP cannot start:\n- the LLM: no server answers at http://localhost:11434"):
        run.ready(Workers([LLM()]))


def test_a_timeout_keeps_the_reasoning_streamed_until_then(monkeypatch):
    import json
    from contextlib import contextmanager
    import httpx

    class Slow:
        status_code = 200

        def __init__(self, pieces):
            self.pieces = pieces

        def iter_lines(self):
            yield from (json.dumps({"message": p}) for p in self.pieces)
            raise httpx.ReadTimeout("late")

    def served(pieces):
        @contextmanager
        def stream(*args, **kwargs):
            yield Slow(pieces)
        monkeypatch.setattr(httpx, "stream", stream)
        llm = LLM(model="m")
        return llm, llm.chat([{"role": "user", "content": "x"}])

    llm, message = served([{"thinking": "one "}, {"thinking": "two"}, {"content": '{"tool": "ans'}])
    assert message == {"role": "assistant", "content": "", "thinking": 'one two\n{"tool": "ans'}
    assert llm.calls == 1 and llm.usage[0]["timeout"] is True and llm.usage[0]["generated"] == 3  # not a fault of the server
    assert served([])[1] == {"role": "assistant", "content": ""}


def test_the_reasoning_stops_at_its_limit_and_the_answer_does_not(monkeypatch):
    import json
    from contextlib import contextmanager
    import httpx
    read = []

    class Served:
        status_code = 200

        def iter_lines(self):
            for p in pieces:
                read.append(p)
                yield json.dumps({"message": p})
            yield json.dumps({"message": {}, "done": True, "done_reason": "stop", "prompt_eval_count": 7, "eval_count": len(pieces)})

    @contextmanager
    def stream(*args, **kwargs):
        yield Served()
    monkeypatch.setattr(httpx, "stream", stream)
    llm = LLM(model="m")
    pieces = [{"thinking": str(k)} for k in range(9)]
    assert llm.chat([], most=3) == {"role": "assistant", "content": "", "thinking": "012"} and len(read) == 3  # the rest is not waited for
    assert llm.cut and llm.calls == 1 and llm.tokens == 3
    assert llm.usage[0] | {"seconds": 0} == {"kind": "llm", "seconds": 0, "reasoning": True, "generated": 3, "cut": True, "empty": True}
    assert llm.chat([])["thinking"] == "012345678" and not llm.cut  # no limit
    pieces = [{"thinking": "a"}, {"thinking": "b"}] + [{"content": "x"}] * 9
    assert llm.chat([], most=3)["content"] == "x" * 9 and not llm.cut  # the answer is not counted
    pieces = [{"thinking": "a"}, {"thinking": ".\n"}, {"thinking": "b :- a.\n"}, {"thinking": "c"}]
    read.clear()
    assert llm.chat([], until=lambda reasoning: ":-" in reasoning)["thinking"] == "a.\nb :- a.\n" and len(read) == 3 and llm.cut  # until, at a line's end


def test_the_reasoning_of_a_step_stays_up_to_a_limit():
    from core.llm import with_reasoning_within
    messages = [{"role": "user", "content": "q"}]
    for k in range(3):
        messages += [{"role": "assistant", "content": f"c{k}", "thinking": str(k) * 10}, {"role": "user", "content": "r"}]
    kept = lambda limit: [m.get("thinking", "")[:1] for m in with_reasoning_within(messages, limit) if m["role"] == "assistant"]
    assert with_reasoning_within(messages, 30) == messages
    assert kept(25) == ["", "1", "2"] and kept(5) == ["", "", "2"]
    assert messages[1]["thinking"] == "0" * 10  # the conversation itself is not changed


def test_the_sampling_is_that_of_the_family_of_the_model_unless_set():
    assert LLM(model="Qwen/Qwen3.8-27B").sampling == {"temperature": 0.6, "top_p": 0.95, "top_k": 20}
    assert LLM(model="gpt-oss:20b", temperature=0.0).sampling == {"temperature": 0.0, "top_p": 1.0}
    assert LLM(model="other:7b").sampling == {}  # that of the server
    assert LLM(model="other:7b")._ollama_body([], "high")["options"].keys() == {"seed", "num_predict", "num_ctx"}


def openai_served(monkeypatch, deltas, refuses=()):
    """An OpenAI-compatible server that streams deltas, and refuses a request with any of the fields refuses; the requests, the lines read."""
    import json
    from contextlib import contextmanager
    import httpx
    bodies, read = [], []

    @contextmanager
    def stream(method, url, json=None, **kwargs):
        bodies.append(json)
        bad = [k for k in refuses if k in json]
        request = httpx.Request(method, url)
        if bad:
            yield httpx.Response(400, json={"error": {"message": f"unknown field {bad[0]}"}}, request=request)
        else:
            yield Served()

    class Served:
        status_code = 200

        def iter_lines(self):
            yield ": keep-alive"
            for d in deltas:
                read.append(d)
                yield "data: " + json.dumps({"choices": [{"delta": d}]})
                yield ""
            yield "data: " + json.dumps({"choices": [{"delta": {}, "finish_reason": "stop"}]})
            yield "data: " + json.dumps({"choices": [], "usage": {"prompt_tokens": 7, "completion_tokens": 5}})
            yield "data: [DONE]"
    monkeypatch.setattr(httpx, "stream", stream)
    return LLM(provider="openai", model="qwen", base_url="http://x/v1"), bodies, read


def test_an_openai_server_is_streamed_and_its_reasoning_stops_as_with_ollama(monkeypatch):
    for name in ("reasoning_content", "reasoning"):
        llm, bodies, read = openai_served(monkeypatch, [{name: "a.\n"}, {name: "b :- a.\n"}, {name: "c"}, {"content": "x"}])
        assert llm.chat([])["content"] == "x" and llm.counted == {"read": 7, "generated": 5, "cut": False, "empty": False} and llm.tokens == 12
        read.clear()
        assert llm.chat([], most=2)["thinking"] == "a.\nb :- a.\n" and len(read) == 2 and llm.cut
        read.clear()
        assert llm.chat([], until=lambda r: ":-" in r) == {"role": "assistant", "content": "", "thinking": "a.\nb :- a.\n"} and len(read) == 2
    llm.chat([{"role": "assistant", "content": "x", "thinking": "t"}], think="false")
    assert bodies[-1]["messages"] == [{"role": "assistant", "content": "x", "reasoning_content": "t"}]
    assert bodies[-1]["chat_template_kwargs"] == {"enable_thinking": False} and bodies[-1]["top_k"] == 20


def test_a_server_that_refuses_the_extra_fields_is_asked_without_them(monkeypatch):
    llm, bodies, _ = openai_served(monkeypatch, [{"content": "x"}], refuses=("top_k",))
    assert llm.chat([], think="false")["content"] == "x" and llm.chat([])["content"] == "x"
    assert ["top_k" in b for b in bodies] == [True, False, False] and "chat_template_kwargs" not in bodies[1]


def test_a_native_call_streamed_in_pieces_is_put_together(monkeypatch):
    pieces = [{"tool_calls": [{"index": 0, "id": "1", "function": {"name": "cat", "arguments": ""}}]},
              {"tool_calls": [{"index": 0, "function": {"arguments": '{"path": '}}]}, {"tool_calls": [{"index": 0, "function": {"arguments": '"a"}'}}]}]
    call, = openai_served(monkeypatch, pieces)[0].chat([])["tool_calls"]
    assert call["function"] == {"name": "cat", "arguments": '{"path": "a"}'}
