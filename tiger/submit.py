"""Submissions: solution.lp judged on the instances that the agent does not see, as in a contest (29 Dec 2026).

The process that starts the agent serves them (serve) and keeps the instances; tiger's MCP server, a child of the
agent, sends the program there (send) when Submit.ENV gives the address, and has the tool `submit` only then. The answer
has the verdict and the seconds for each instance and what the problem's judge says of a wrong answer: never the
instance, nor the answer expected. Every submission is kept in a log. Instances used so measure the work on them, not
what the program does on new ones: for that, others must be kept out of the submissions."""
import json
import os
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


class Submit:
    ENV = "TIGER_SUBMIT_URL"
    SECONDS = 60  # for one instance
    AT_ONCE = 3


def _said(outcome) -> str:
    """Why an instance did not pass, without the answer it expects."""
    from tiger import checks
    if outcome.status == checks.TIMEOUT or outcome.status == checks.ERROR or outcome.reason.startswith("the judge "):
        return outcome.reason
    return "the answer sets are not the ones expected"


def verdicts(root, program: str) -> list[dict]:
    """program (its templates not expanded) on every hidden instance of root, a tree of its own."""
    from tiger import checks
    from tiger.node import Node
    (root.path / "solution.lp").write_text(program)
    node = Node(root.path)

    def one(numbered) -> dict:
        number, example = numbered
        start = time.monotonic()
        o = checks.check(node, example, timeout=Submit.SECONDS, diagnose=False)
        return {"instance": number, "name": example.name, "status": o.status, "ok": o.ok,
                "seconds": round(time.monotonic() - start, 1), "said": "" if o.ok else _said(o)}

    with ThreadPoolExecutor(Submit.AT_ONCE) as pool:
        return list(pool.map(one, enumerate(node.holdout, 1)))


def text(number: int, found: list[dict]) -> str:
    passed = sum(v["ok"] for v in found)
    head = f"Submission {number}: " + (f"right on all {passed} hidden instances." if passed == len(found) else
                                       f"right on {passed} of {len(found)} hidden instances.")
    return "\n".join([head] + [f"- instance {v['instance']}: {v['status']} in {v['seconds']}s"
                               + (f": {v['said']}" if v["said"] else "") for v in found])


def serve(root, log: Path) -> str:
    """The address where submissions for root (a tree with its hidden instances, this service's own) are judged."""
    lock, count = threading.Lock(), 0

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            nonlocal count
            program = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
            with lock:  # one at a time
                count += 1
                try:
                    found = verdicts(root, program)
                    answer = text(count, found)
                except Exception as e:
                    found, answer = [], f"Submission {count} was not judged: {type(e).__name__}"
                    print_to = {"error": repr(e)}
                else:
                    print_to = {}
                with log.open("a") as f:
                    f.write(json.dumps({"time": time.strftime("%F %T"), "submission": count, "verdicts": found,
                                        "program": program} | print_to) + "\n")
            try:
                self.send_response(200)
                self.end_headers()
                self.wfile.write(answer.encode())
            except (BrokenPipeError, ConnectionResetError):
                pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{server.server_port}/"


def send(program: str) -> str:
    if not program.strip():
        return "Nothing to submit: solution.lp is empty."
    try:
        with urllib.request.urlopen(urllib.request.Request(os.environ[Submit.ENV], program.encode()), timeout=580) as r:
            return r.read().decode()
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        return f"The submission got no answer: {e}"
