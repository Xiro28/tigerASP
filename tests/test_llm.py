"""A tool call the server cannot read (Ollama: "error parsing tool call"): repaired when it can be, else the LLM is
told so and calls again; never sent again as it is."""

from core.llm import LLM, RejectedToolCall, repaired_arguments, tool_of


def spec(name: str, description: str, **params: str) -> dict:
    """A tool in the format of the chat APIs (the decomposer's native calls): string parameters, optional with a ?."""
    properties = {p.rstrip("?"): {"type": "string", "description": d} for p, d in params.items()}
    required = [p for p in params if not p.endswith("?")]
    return {"type": "function", "function": {"name": name, "description": description,
                                             "parameters": {"type": "object", "properties": properties, "required": required}}}


TOOLS = [spec("clingo", "run code", **{"code?": "code", "path?": "file", "instance?": "instance"}),
         spec("echo", "write a file", path="path", text="text"),
         spec("cat", "read a file", path="path"),
         spec("ls", "list", **{"path?": "folder"})]
STRAY = ("error parsing tool call: raw='{\"code\":\"a :- b.\\nc.\\n\"], \"instance\":\"c1\"}', "
         "err=invalid character ']' after object key:value pair")
BROKEN = "error parsing tool call: raw='{\"code\":\"a :- b.\\n, \"instance\"}', err=unexpected end of JSON input"


def test_the_arguments_of_a_rejected_call_are_repaired_when_the_fault_is_small():
    error = RejectedToolCall(STRAY, {"role": "assistant", "content": ""})
    assert error.why == "invalid character ']' after object key:value pair"
    assert repaired_arguments(error.raw) == {"code": "a :- b.\nc.\n", "instance": "c1"}
    assert repaired_arguments(RejectedToolCall(BROKEN, {}).raw) is None
    assert tool_of({"code": "x", "instance": "c1"}, TOOLS) == "clingo" and tool_of({"path": "a", "text": "b"}, TOOLS) == "echo"
    assert tool_of({"path": "a"}, TOOLS) is None  # cat or ls: not guessed


class Rejecting(LLM):
    """A server that cannot read the first tool call (error), then answers with replies."""

    def __init__(self, error, replies):
        super().__init__()
        self.errors, self.replies, self.sent = [error], list(replies), []

    def _send(self, url, body):
        self.sent.append(body["messages"])
        if self.errors:
            raise RejectedToolCall(self.errors.pop(), {"role": "assistant", "content": ""})
        return {"message": self.replies.pop(0), "done_reason": "stop"}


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
        llm.chat([{"role": "user", "content": "x"}], [], think="false")
        llm.calls += 1
        with llm.tagged(state="FIX"), llm.timed("run"):
            llm.ask("s", "u", think="low")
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
