"""The recording proxy, in front of a fake Anthropic Messages server."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest

from tiger.proxy import Recorder, anthropic_conversation, stream_message

EVENTS = [
    {"type": "message_start", "message": {"model": "m", "usage": {"input_tokens": 12}}},
    {"type": "content_block_start", "index": 0, "content_block": {"type": "thinking", "thinking": ""}},
    {"type": "content_block_delta", "index": 0, "delta": {"type": "thinking_delta", "thinking": "run it"}},
    {"type": "content_block_delta", "index": 0, "delta": {"type": "signature_delta", "signature": "x"}},
    {"type": "content_block_start", "index": 1, "content_block": {"type": "tool_use", "id": "t1", "name": "Bash",
                                                                  "input": {}}},
    {"type": "content_block_delta", "index": 1, "delta": {"type": "input_json_delta", "partial_json": '{"comm'}},
    {"type": "content_block_delta", "index": 1, "delta": {"type": "input_json_delta", "partial_json": 'and": "ls"}'}},
    {"type": "message_delta", "delta": {"stop_reason": "tool_use"}, "usage": {"output_tokens": 7}},
]
SSE = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in EVENTS)


@pytest.fixture
def upstream():
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            seen.append((self.path, self.headers.get("x-api-key"),
                         json.loads(self.rfile.read(int(self.headers["content-length"])))))
            self.send_response(200)
            self.send_header("content-type", "text/event-stream")
            self.end_headers()
            self.wfile.write(SSE.encode())

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}", seen
    server.shutdown()


def test_the_proxy_forwards_and_records(upstream):
    url, seen = upstream
    request = {"model": "m", "system": [{"type": "text", "text": "You are Claude Code."}],
               "tools": [{"name": "Bash", "description": "Run a command", "input_schema": {}}],
               "messages": [{"role": "user", "content": [{"type": "text", "text": "solve it",
                                                           "cache_control": {"type": "ephemeral"}}]}]}
    with Recorder(url) as proxy:
        answer = httpx.post(proxy.url + "/v1/messages?beta=true", json=request, headers={"x-api-key": "k"})
        httpx.post(proxy.url + "/v1/messages/count_tokens", json={"messages": []})
    assert answer.text == SSE and seen[0][:2] == ("/v1/messages?beta=true", "k")  # as it was, both ways
    conversation = anthropic_conversation(proxy.exchanges)
    assert conversation["calls"][0] | {"seconds": 0} == {"seconds": 0, "status": 200, "prompt_tokens": 12, "tokens": 7,
                                                         "done_reason": "tool_use", "messages": 1, "tools": 1}
    assert conversation["other requests"][0]["path"] == "/v1/messages/count_tokens"
    assert conversation["tools"] == [{"name": "Bash", "description": "Run a command"}]
    system, user, assistant = conversation["messages"]
    assert system == {"role": "system", "content": "You are Claude Code."}
    assert user["content"] == [{"type": "text", "text": "solve it"}]  # no cache marker
    assert assistant["content"] == [{"type": "thinking", "thinking": "run it"},
                                    {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "ls"}}]


def test_an_answer_that_is_not_streamed():
    assert stream_message('{"role": "assistant", "content": []}') == {"role": "assistant", "content": []}
