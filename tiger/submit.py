"""Submissions: solution.lp judged on the instances that the agent does not see, as in a contest (29 Dec 2026).

The process that starts the agent serves them (serve) and keeps the instances; tiger's MCP server, a child of the
agent, sends the program there (send) when Submit.ENV gives the address, and has the tool `submit` only then. The answer
has the verdict and the seconds for each instance and what the problem's judge says of a wrong answer: never the
instance, nor the answer expected. Every submission is kept in a log. Instances used so measure the work on them, not
what the program does on new ones: for that, others must be kept out of the submissions."""
import json
import os
import shutil
import sys
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


LOG = "submissions.jsonl"


class Submit:
    ENV = "TIGER_SUBMIT_URL"
    ON = "TIGER_SUBMIT"  # 1: tiger bench gives the agents submissions
    SECONDS = 180  # for one instance, as in the scoring (bench.HOLDOUT_TIMEOUT)
    AT_ONCE = 4
    UNFINISHED = f"right, but the search did not finish in {SECONDS} seconds, so it does not count"
    NOTE = """

The command `submit` has solution.lp judged on hidden instances, like those that score it, with 180 seconds for each, as in the \
scoring. It answers with the verdict and the seconds on each, and what the judge says of a wrong answer, but not with the \
instance. Submit as soon as the examples and one or two small inputs of your own come out right, before you work on speed, \
and again after a change that matters. It can take more than 3 minutes: give the command a time limit of 600 seconds."""


def on() -> bool:
    return os.environ.get(Submit.ON, "").strip().lower() in ("1", "true", "yes", "on")


def given(root) -> list[str]:
    """The hidden instances of root that submissions are judged on: every other one, from the first. The others score."""
    return [e.name for e in root.holdout][0::2]


def copy(root, folder: Path, names: list[str]):
    """root's tree in folder, with only these hidden instances: the service's own."""
    from tiger.node import HOLDOUT, Node
    shutil.copytree(root.path, folder)
    for f in (folder / HOLDOUT).iterdir():
        if f.name.split(".")[0] not in names:
            f.unlink()
    return Node(folder)


def command(folder: Path, env: dict) -> None:
    """`submit` for an agent that has a shell and not tiger's tools: folder is put first on the PATH of env."""
    folder.mkdir(parents=True)
    (folder / "send.py").write_text(f"""import os, sys, urllib.request
try:
    program = open("solution.lp").read()
except OSError:
    sys.exit("there is no solution.lp in this folder")
if not program.strip():
    sys.exit("Nothing to submit: solution.lp is empty.")
try:
    print(urllib.request.urlopen(urllib.request.Request(os.environ["{Submit.ENV}"], program.encode()), timeout=580)
          .read().decode())
except OSError as e:
    sys.exit(f"The submission got no answer: {{e}}")
""")
    (folder / "submit").write_text(f"#!/bin/sh\nexec '{os.path.realpath(sys.executable)}' -I '{folder / 'send.py'}'\n")
    (folder / "submit").chmod(0o755)
    env["PATH"] = f"{folder}{os.pathsep}{env['PATH']}"


def _said(outcome) -> str:
    """Why an instance did not pass, without the answer it expects."""
    from tiger import checks
    if "not as good as the best known" in outcome.reason:  # the costs would tell the best one
        return f"valid, but not the best answer (in {Submit.SECONDS} seconds)"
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
        return {"instance": number, "name": example.name, "status": o.status if o.proven else "not finished",
                "ok": o.ok and o.proven, "right": o.ok,
                "seconds": round(time.monotonic() - start, 1), "said": Submit.UNFINISHED if o.ok and not o.proven else "" if o.ok else _said(o)}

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
