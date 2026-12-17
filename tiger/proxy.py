"""A recording proxy in front of an LLM server: what a client (Claude Code, in tiger bench) sends and receives, kept
to be read. Each request is forwarded as it is, and the answer streamed back as it comes; both are recorded.

    with Recorder("http://server:11434") as proxy:   # proxy.url: give it to the client as its server
        ...
    proxy.exchanges                                   # [{"method", "path", "request", "status", "response", "seconds"}]

`anthropic_conversation` turns the exchanges of an Anthropic Messages client into a conversation as tiger saves its
own (llm.Conversation): the calls (tokens, seconds, stop reason), then the system prompt, the tools offered and
every message of the longest exchange, with the last answer, rebuilt from its stream.
"""

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx

FORWARDED = ("content-type", "authorization", "x-api-key", "anthropic-version", "anthropic-beta", "accept")


class Recorder:
    def __init__(self, upstream: str):
        self.upstream = upstream.rstrip("/")
        self.exchanges: list[dict] = []
        self._lock = threading.Lock()
        self._server: ThreadingHTTPServer | None = None

    @property
    def url(self) -> str:
        host, port = self._server.server_address[:2]
        return f"http://{host}:{port}"

    def __enter__(self) -> "Recorder":
        recorder = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):  # quiet
                pass

            def _forward(self):
                length = int(self.headers.get("content-length") or 0)
                body = self.rfile.read(length) if length else b""
                headers = {k: v for k, v in self.headers.items() if k.lower() in FORWARDED}
                start, chunks, status = time.monotonic(), [], 502
                try:
                    with httpx.stream(self.command, recorder.upstream + self.path, content=body, headers=headers,
                                      timeout=httpx.Timeout(None, connect=10)) as response:
                        status = response.status_code
                        self.send_response(status)
                        for k, v in response.headers.items():
                            if k.lower() in ("content-type", "request-id", "x-request-id"):
                                self.send_header(k, v)
                        self.end_headers()  # no length: the body ends when the connection closes (HTTP/1.0)
                        for chunk in response.iter_raw():
                            chunks.append(chunk)
                            self.wfile.write(chunk)
                            self.wfile.flush()
                except (httpx.HTTPError, OSError) as e:
                    chunks.append(f"proxy error: {e}".encode())
                    if status == 502:
                        self.send_error(502, str(e))
                recorder._record(self.command, self.path, body, status, b"".join(chunks), time.monotonic() - start)

            do_POST = do_GET = do_PUT = do_DELETE = _forward

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self._server.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *exc) -> None:
        self._server.shutdown()
        self._server.server_close()

    def _record(self, method: str, path: str, body: bytes, status: int, response: bytes, seconds: float) -> None:
        try:
            request = json.loads(body) if body else None
        except ValueError:
            request = body.decode(errors="replace")
        with self._lock:
            self.exchanges.append({"method": method, "path": path, "request": request, "status": status,
                                   "response": response.decode(errors="replace"), "seconds": round(seconds, 1)})


def stream_message(text: str) -> dict:
    """The message of an Anthropic Messages answer, streamed (server-sent events) or not: role, content blocks
    (thinking, text, tool_use with its input), stop reason and usage."""
    text = text.strip()
    if text.startswith("{"):
        try:
            return json.loads(text)
        except ValueError:
            return {"role": "assistant", "content": [{"type": "text", "text": text}]}
    message, blocks, partial = {"role": "assistant", "content": []}, {}, {}
    for line in text.splitlines():
        if not line.startswith("data:"):
            continue
        try:
            event = json.loads(line[5:])
        except ValueError:
            continue
        kind = event.get("type")
        if kind == "message_start":
            started = event.get("message", {})
            message["model"] = started.get("model")
            message["usage"] = dict(started.get("usage") or {})
        elif kind == "content_block_start":
            blocks[event["index"]] = dict(event.get("content_block") or {})
        elif kind == "content_block_delta":
            block, delta = blocks.setdefault(event["index"], {}), event.get("delta", {})
            for key, field in (("text_delta", "text"), ("thinking_delta", "thinking")):
                if delta.get("type") == key:
                    block[field] = block.get(field, "") + delta.get(field, "")
            if delta.get("type") == "input_json_delta":
                partial[event["index"]] = partial.get(event["index"], "") + delta.get("partial_json", "")
        elif kind == "message_delta":
            message["stop_reason"] = event.get("delta", {}).get("stop_reason")
            message.setdefault("usage", {}).update(event.get("usage") or {})
    for index, raw in partial.items():
        try:
            blocks[index]["input"] = json.loads(raw) if raw.strip() else {}
        except ValueError:
            blocks[index]["input"] = raw
    message["content"] = [blocks[i] for i in sorted(blocks)]
    return message


def _clean(value):
    """Without what a reader does not need: signatures, cache markers."""
    if isinstance(value, dict):
        return {k: _clean(v) for k, v in value.items() if k not in ("signature", "cache_control")}
    if isinstance(value, list):
        return [_clean(v) for v in value]
    return value


def anthropic_conversation(exchanges: list[dict]) -> dict:
    """The exchanges of an Anthropic Messages client as one conversation, as tiger saves its own: its calls, then
    the system prompt, the tools (name and description) and the messages of the longest request, followed by the
    answer to it. Requests outside it (a title, a count of tokens) are listed under "other requests"."""
    calls, main, others = [], None, []
    for e in exchanges:
        request = e.get("request")
        if not (e["path"].split("?")[0].endswith("/messages") and isinstance(request, dict)):
            others.append({"path": e["path"], "status": e["status"], "seconds": e["seconds"]})
            continue
        answer = stream_message(e["response"])
        usage = answer.get("usage") or {}
        calls.append({"seconds": e["seconds"], "status": e["status"], "prompt_tokens": usage.get("input_tokens"),
                      "tokens": usage.get("output_tokens"), "done_reason": answer.get("stop_reason"),
                      "messages": len(request.get("messages") or []),
                      "tools": len(request.get("tools") or [])})
        if main is None or len(request.get("messages") or []) >= len(main[0].get("messages") or []):
            main = (request, answer)
    if main is None:
        return {"calls": calls, "other requests": others, "messages": []}
    request, answer = main
    system = request.get("system")
    if isinstance(system, list):
        system = "\n\n".join(b.get("text", "") for b in system if isinstance(b, dict))
    messages = ([{"role": "system", "content": system}] if system else []) + list(request.get("messages") or [])
    messages.append({"role": "assistant", "content": answer.get("content", [])})
    tools = [{"name": t.get("name"), "description": t.get("description")} for t in request.get("tools") or []]
    return {"calls": calls, "other requests": others, "model": request.get("model"),
            "tools": tools, "messages": _clean(messages)}
