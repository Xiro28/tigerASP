"""Submissions: solution.lp judged on the instances that the agent does not see, as in a contest (29 Dec 2026).

The process that starts the agent serves them (serve) and keeps the instances; tiger's MCP server, a child of the
agent, sends the program there (send) when Submit.ENV gives the address, and has the tool `submit` only then. The answer
has the verdict and the seconds for each instance and what the problem's judge says of a wrong answer: never the
instance, nor the answer expected. It comes within Submit.WAIT seconds, with the verdicts known by then, and the judging
goes on: the same program sent again gets the others, another one replaces it. Every submission is kept in a log. Instances used so measure the work on them, not
what the program does on new ones: for that, others must be kept out of the submissions.

An agent without tiger's tools has also the command `check` (30 Dec 2026): the same on the problem's examples, by name
and with the whole reason, for most examples name a judge that is not in its folder."""
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote


LOG = "submissions.jsonl"
CHECKS = "checks.jsonl"  # beside it, those of the examples
EXAMPLES = "examples"  # the address of `check`, after the service's


class Submit:
    ENV = "TIGER_SUBMIT_URL"
    ON = "TIGER_SUBMIT"  # 1: tiger bench gives the agents submissions
    SECONDS = 180  # for one instance, as in the scoring (bench.HOLDOUT_TIMEOUT)
    AT_ONCE = 4
    WAIT = 10  # at most, for an answer
    UNFINISHED = f"right, but the search did not finish in {SECONDS} seconds, so it does not count"
    NOTE = """

The command `submit` has solution.lp judged on hidden instances, like those that score it, with 180 seconds for each, as in the \
scoring. It answers with the verdict and the seconds on each, and what the judge says of a wrong answer, but not with the \
instance. It answers within 10 seconds, with the verdicts known by then. Go on working, and call it again without changing \
solution.lp to get the others. A changed program replaces the one being judged. Submit as soon \
as every example passes, before you work on speed, and again after a change that matters. Stop when a submission is \
right."""


class Check:
    """The command `check`: what the agent without tiger's tools reads about it, in place of comparing by hand."""
    BY_HAND = "Running solution.lp with clingo on an example shows what it gives, to compare with what the example expects."
    NOTE = ("The command `check` says whether solution.lp passes each example, with the seconds it took "
            "and what is wrong, and it asks the checker where there is one. It answers within 10 seconds, with the verdicts known by "
            "then; call it again without changing solution.lp to get the others. `check NAME` looks at that example only.")


def on() -> bool:
    return os.environ.get(Submit.ON, "").strip().lower() in ("1", "true", "yes", "on")


def given(root) -> list[str]:
    """The hidden instances of root that submissions are judged on: every other one, from the first. The others score."""
    return [e.name for e in root.holdout][0::2]


def copy(root, folder: Path, names: list[str]):
    """root copied to folder, with only these hidden instances: the service's own."""
    from tiger.node import HOLDOUT, Node
    shutil.copytree(root.path, folder, dirs_exist_ok=True)
    for f in (folder / HOLDOUT).iterdir():
        if f.name.split(".")[0] not in names:
            f.unlink()
    return Node(folder)


def command(folder: Path, env: dict) -> None:
    """`submit` and `check` for an agent that has a shell and not tiger's tools: folder is put first on the PATH of env."""
    folder.mkdir(parents=True)
    (folder / "send.py").write_text(f"""import os, sys, urllib.parse, urllib.request
try:
    program = open("solution.lp").read()
except OSError:
    sys.exit("there is no solution.lp in this folder")
if not program.strip():
    sys.exit("solution.lp is empty.")
try:
    print(urllib.request.urlopen(urllib.request.Request(os.environ["{Submit.ENV}"] + urllib.parse.quote("/".join(sys.argv[1:])), program.encode()), timeout=60)
          .read().decode())
except OSError as e:
    sys.exit(f"no answer: {{e}}")
""")
    for name, where in (("submit", ""), ("check", EXAMPLES)):
        (folder / name).write_text(f"#!/bin/sh\nexec '{os.path.realpath(sys.executable)}' -I '{folder / 'send.py'}' {where}{' "$@"' if where else ''}\n")
        (folder / name).chmod(0o755)
    env["PATH"] = f"{folder}{os.pathsep}{env['PATH']}"


def _said(outcome) -> str:
    """Why an instance did not pass, without the answer it expects."""
    from tiger import checks
    if "not as good as the best known" in outcome.reason:  # the costs would tell the best one
        return f"valid, but not the best answer (in {Submit.SECONDS} seconds)"
    if outcome.status == checks.TIMEOUT or outcome.status == checks.ERROR or outcome.reason.startswith("the judge "):
        return outcome.reason
    return "the answer sets are not the ones expected"


def verdicts(root, program: str, tell=lambda verdict: None, examples: list[str] | None = None) -> list[dict]:
    """program (its templates not expanded) on every hidden instance of root, a copy of its own, or on these examples;
    tell: each verdict, when it is known."""
    from tiger import checks
    from tiger.node import Node
    (root.path / "solution.lp").write_text(program)
    node = Node(root.path)

    def one(numbered) -> dict:
        number, example = numbered
        start = time.monotonic()
        o = checks.check(node, example, timeout=None if examples else Submit.SECONDS, diagnose=False)
        found = {"instance": number, "name": example.name, "status": o.status if o.proven else "not finished",
                "ok": o.ok and o.proven, "right": o.ok,
                "seconds": round(time.monotonic() - start, 1),
                 "said": ("right, but the search did not finish in time" if examples else Submit.UNFINISHED) if o.ok and not o.proven
                 else "" if o.ok else o.reason if examples else _said(o)}
        tell(found)
        return found

    with ThreadPoolExecutor(Submit.AT_ONCE) as pool:
        return list(pool.map(one, enumerate([e for e in node.examples if e.name in examples] if examples else node.holdout, 1)))


def text(number: int, found: list[dict], waiting: dict[int, float] | None = None, examples: list[str] | None = None) -> str:
    """The answer to a submission: the verdicts found, and the instances not judged yet (waiting: the seconds so far).
    examples: their names, for the answer of `check`."""
    passed, waiting = sum(v["ok"] for v in found), waiting or {}
    total = len(found) + len(waiting)
    head, what = ("", "examples" if len(examples) > 1 else "example") if examples else (f"Submission {number}: ", "hidden instances")
    head += (f"right on {'all ' if passed > 1 or not examples else ''}{passed} {what}." if passed == total else f"right on {passed} of {total} {what}" + (
        f" so far, {len(waiting)} still being judged." if waiting else "."))
    lines = {v["instance"]: f"{v['status']} in {v['seconds']}s" + (f": {v['said']}" if v["said"] else "") for v in found}
    lines |= {i: f"no verdict yet, after {seconds:.0f}s" for i, seconds in waiting.items()}
    return "\n".join([head] + [f"- {examples[i - 1] if examples else f'instance {i}'}: {lines[i]}" for i in sorted(lines)])


class Judging:
    """One submission, judged by a process of its own (main), so that it can be stopped with its clingo processes."""

    def __init__(self, number: int, root, program: str, log: Path, examples: list[str] | None = None):
        self.number, self.program, self.log = number, program, log
        self.examples = examples  # their names, for `check`
        self.instances = range(1, len(self.examples if examples else root.holdout) + 1)
        self.found: list[dict] = []
        self.began, self.done, self.replaced = time.monotonic(), threading.Event(), False
        path = os.pathsep.join([str(Path(__file__).resolve().parents[1]), os.environ.get("PYTHONPATH", "")]).strip(os.pathsep)
        self.process = subprocess.Popen([sys.executable, "-m", "tiger.submit", str(root.path), *(examples or [])], stdin=subprocess.PIPE,
                                        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                                        env=os.environ | {"PYTHONPATH": path}, start_new_session=True)
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()

    def _read(self) -> None:
        try:
            self.process.stdin.write(self.program)
            self.process.stdin.close()
        except OSError:
            pass
        for line in self.process.stdout:
            self.found.append(json.loads(line))
        self.process.wait()
        with self.log.open("a") as f:
            f.write(json.dumps({"time": time.strftime("%F %T"), "submission": self.number,
                                "verdicts": sorted(self.found, key=lambda v: v["instance"]), "program": self.program}
                               | ({"replaced": True} if self.replaced else {})
                               | ({"error": f"exit code {self.process.returncode}"} if self.failed() else {})) + "\n")
        self.done.set()

    def failed(self) -> bool:
        return not self.replaced and len(self.found) < len(self.instances)

    def stop(self) -> None:
        """Ends it, if it goes on: with its clingo processes; its verdicts so far are in the log when this returns."""
        if not self.done.is_set():
            self.replaced = len(self.found) < len(self.instances)
            try:
                os.killpg(self.process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            self.reader.join(10)

    def answer(self, wait: float) -> str:
        self.done.wait(wait)
        found = list(self.found)
        if self.done.is_set() and self.failed():
            return "The examples were not judged." if self.examples else f"Submission {self.number} was not judged."
        known = {v["instance"] for v in found}
        return text(self.number, found, {i: time.monotonic() - self.began for i in self.instances if i not in known},
                    self.examples)


class Service:
    """The submissions of a run: at its address; root: a copy with its hidden instances, this service's own."""

    def __init__(self, root, log: Path):
        self.current: Judging | None = None
        self.checking: Judging | None = None  # of the examples
        service, lock, count = self, threading.Lock(), 0

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):  # the current submission as it is now (late)
                self._answer(service.current.answer(0) if service.current else "")

            def do_POST(self):
                nonlocal count
                program = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
                if self.path.strip("/").startswith(EXAMPLES):
                    known = [e.name for e in root.examples]
                    asked = [n.split(".")[0] for n in unquote(self.path).strip("/").split("/") if n != EXAMPLES]  # examples/c1.in.lp: c1
                    if unknown := [n for n in asked if n not in known]:
                        return self._answer(f"No example {unknown[0]}. The examples: {', '.join(known)}.")
                    names = [n for n in known if n in asked] or known
                    with lock:
                        if service.checking is None or (service.checking.program, service.checking.examples) != (program, names):
                            if service.checking:
                                service.checking.stop()
                            own = copy(root, root.path.with_name(f"{root.path.name}-{EXAMPLES}"), [])  # solution.lp is written there
                            service.checking = Judging(0, own, program, log.with_name(CHECKS), names)
                        judging = service.checking
                    return self._answer(judging.answer(Submit.WAIT))
                with lock:
                    if service.current is None or service.current.program != program:
                        if service.current:
                            service.current.stop()
                        count += 1
                        service.current = Judging(count, root, program, log)
                    judging = service.current
                self._answer(judging.answer(Submit.WAIT))

            def _answer(self, answer: str):
                try:
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(answer.encode())
                except (BrokenPipeError, ConnectionResetError):
                    pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.address = f"http://127.0.0.1:{server.server_port}/"

    def stop(self) -> None:
        """Ends the judging that goes on: the run is over."""
        for judging in (self.current, self.checking):
            if judging is not None:
                judging.stop()


def send(program: str) -> str:
    if not program.strip():
        return "Nothing to submit: solution.lp is empty."
    try:
        with urllib.request.urlopen(urllib.request.Request(os.environ[Submit.ENV], program.encode()), timeout=60) as r:
            return r.read().decode()
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        return f"The submission got no answer: {e}"


def missing(answer: str) -> int:
    """How many verdicts an answer still lacks."""
    return answer.count(": no verdict yet, ")


def late(before: int) -> str:
    """The last submission as it is now, when it has verdicts that an answer lacking `before` of them did not; else ''."""
    try:
        with urllib.request.urlopen(os.environ[Submit.ENV], timeout=5) as r:
            now = r.read().decode()
    except (urllib.error.URLError, TimeoutError, OSError, KeyError):
        return ""
    return now if missing(now) < before else ""


def main() -> None:
    """The process of a Judging: the program on stdin, a line of JSON on stdout for each verdict, when it is known."""
    from tiger.node import Node
    lock = threading.Lock()

    def tell(verdict: dict) -> None:
        with lock:
            print(json.dumps(verdict), flush=True)
    verdicts(Node(Path(sys.argv[1])), sys.stdin.read(), tell, sys.argv[2:])


if __name__ == "__main__":
    main()
