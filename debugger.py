"""The web page of tigerASP v2 (debugger.html) and its server: the folders of the agent, each one as a graph of what it
did and the commands run on it. It only shows: the commands are given from the console in the terminal (chat.py).

    python debugger.py [--host 0.0.0.0] [--port 8502]   serve the page (login with WEB_TOKEN of the .env, tigerASP/.env
                                                        else agentic-asp-solver/.env, else a random one printed at start)

What the page asks (behind the token):
- collections: where the folders are: the single runs (results/agent/) and every benchmark (results/bench/<time>/), with
  its summary; folders: the problem folders of a collection; live: the folders where a command runs now;
- graph: one folder as a graph: problem -> analysis -> encodings and votes -> decomposition -> subtasks -> final
  encodings, with everything the agent saved (code, runs, failures, votes, tests, measurements), and the heat of every
  encoding (support/heat.py: how many times each part of it changed in the encodings of its phase before it);
- history: the commands and actions of a folder (history.jsonl) and what its LLM is doing now (live.jsonl);
- file: a file of a folder (a conversation);
- how: how tigerASP works now (docs/come_funziona.md) and its prompts.
"""

import hmac
import json
import os
import re
import secrets
import time
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from dotenv import load_dotenv

from core.folder import Folder
from core.templater import applied_templates
from support.heat import folder_heats
from run import env_file, parser_with

ROOT = Path(__file__).parent
RESULTS = ROOT / "results"
SINGLE = RESULTS / "agent"  # the folders made from the console (chat.py: new) and by hand
BENCH = RESULTS / "bench"
PROMPTS = ROOT / "core" / "prompts"
HOW = ROOT / "docs" / "come_funziona.md"
PAGE = ROOT / "debugger.html"
EVENTS = 400  # last events of a history sent to the page
LIVE_BYTES = 3_000_000  # the end of live.jsonl read for the LLM now: the streamed pieces of a long call fit in it


def get(name: str, query: dict) -> tuple[int, object]:
    """A GET of the page: (http code, json)."""
    given = {k: (v or [""])[0] for k, v in query.items()}
    actions = {"collections": collections, "folders": folders, "live": live, "graph": graph, "history": history,
               "file": file_of, "bench": bench, "how": how, "how_file": how_file}
    return answer(lambda: actions[name](given)) if name in actions else (404, {"error": f"unknown action {name}"})



def answer(action) -> tuple[int, object]:
    """(200, the result), or (400, the error) when the request names something that does not exist."""
    try:
        return 200, action()
    except (ValueError, FileNotFoundError, KeyError) as e:
        return 400, {"error": str(e) or type(e).__name__}


# ---------------------------------------------------------------- collections and folders


def collections(_: dict) -> list[dict]:
    """The single runs, then the benchmarks, newest first: name, label, how many folders, whether one runs now."""
    found = [{"id": "agent", "label": "Esecuzioni singole", "kind": "single", "folders": len(problem_folders(SINGLE))}]
    for b in sorted((p for p in BENCH.glob("*") if p.is_dir()), reverse=True):
        rows = read_runs(b / "runs.jsonl")
        version = rows[0].get("version") if rows else None
        found.append({"id": f"bench/{b.name}", "label": f"bench {b.name}", "kind": "bench", "version": version,
                      "folders": len(problem_folders(b)), "runs": len(rows), "summary": (b / "summary.md").exists()})
    return found


def problem_folders(root: Path) -> list[Path]:
    """The problem folders under root (those with a problem.md written by the agent's framework)."""
    return sorted((p.parent for p in root.rglob("problem.md") if (p.parent / "history.jsonl").exists() or p.parent.is_relative_to(SINGLE)),
                  key=lambda p: p.stat().st_mtime, reverse=True) if root.exists() else []


def folders(given: dict) -> list[dict]:
    """The problem folders of a collection, newest first."""
    root = collection_path(given.get("collection", "agent"))
    return [folder_summary(p) for p in problem_folders(root)]


def collection_path(name: str) -> Path:
    """The folder of a collection (agent, or bench/<time>)."""
    path = (RESULTS / name).resolve()
    if not path.is_relative_to(RESULTS.resolve()) or not path.is_dir():
        raise ValueError(f"unknown collection {name}")
    return path


def folder_summary(path: Path) -> dict:
    """One folder in the list: its id, its problem, the encoding it ends with (Folder.kept) and its outcome, whether a
    command runs on it."""
    folder = Folder(path)
    found, k = folder.encodings(), folder.kept()
    run = folder.run(k) if k else None
    return {"id": str(path.relative_to(RESULTS)), "problem": problem_name(path), "encodings": len(found),
            "status": (run or {}).get("status", ""), "right": right_of(run), "running": running_of(folder),
            "modified": path.stat().st_mtime}


def problem_name(path: Path) -> str:
    """The name of the problem of a folder: results/agent/<time>-<name>, or results/bench/<time>/<name>/run<k>/agent."""
    if path.is_relative_to(BENCH):
        return path.relative_to(BENCH).parts[1]
    return re.sub(r"^\d{8}-\d{6}-", "", path.name)


def right_of(run: dict | None) -> list[int] | None:
    """[instances right, instances] of a run (None without one)."""
    if not run or run["status"] == "error":
        return None
    return [sum(not i["errors"] for i in run["instances"].values()), len(run["instances"])]


def running_of(folder: Folder) -> dict | None:
    """The command running on a folder now (None when none, or when its process is gone)."""
    found = folder.read("running.json")
    return found if found and alive(found["pid"]) else None


def alive(pid: int) -> bool:
    """Whether a process exists."""
    try:
        os.kill(pid, 0)
    except (ProcessLookupError, PermissionError):
        return False
    return True


def live(_: dict) -> list[dict]:
    """The folders where a command runs now."""
    found = [p.parent for p in RESULTS.rglob("running.json")]
    return [folder_summary(p) for p in found if running_of(Folder(p))]


def folder_of(given: dict) -> Folder:
    """The folder named by a request (a path relative to results/, with a problem.md)."""
    path = (RESULTS / given.get("folder", "")).resolve()
    if not path.is_relative_to(RESULTS.resolve()) or not (path / "problem.md").exists():
        raise ValueError(f"unknown folder {given.get('folder')}")
    return Folder(path)


# ---------------------------------------------------------------- the graph of a folder


def graph(given: dict) -> dict:
    """A folder as a graph: the chain of what the agent did (problem, analysis, encodings, votes, decomposition, final
    encodings, in the order they were made), the subtasks beside the decomposition, and the templates each final
    encoding applies."""
    folder = folder_of(given)
    decomposition = folder.decomposition()
    chain = chain_nodes(folder, decomposition)
    subtasks = subtask_nodes(folder, decomposition) if decomposition else []
    edges = [{"from": a["id"], "to": b["id"], "kind": "flow"} for a, b in zip(chain, chain[1:])]
    edges += [{"from": "decomposition", "to": s["id"], "kind": "part"} for s in subtasks]
    edges += [{"from": f"sub:{t.removeprefix('tiger/')}", "to": n["id"], "kind": "uses"} for n in chain if n["kind"] == "encoding"
              for t in n["templates"] if t.startswith("tiger/") and any(s["id"] == f"sub:{t[6:]}" for s in subtasks)]
    return {"folder": str(folder.path.relative_to(RESULTS)), "problem_name": problem_name(folder.path), "problem": folder.problem(),
            "instances": {n: {"facts": f[:20000], "expected": str(folder.expected(n))} for n, f in folder.instances().items()},
            "nodes": chain + subtasks, "edges": edges, "failures": folder.failures(), "running": running_of(folder),
            "live": live_step(folder)}


def chain_nodes(folder: Folder, decomposition) -> list[dict]:
    """The nodes of the chain, by time: problem, analysis, the encodings, the votes, the decomposition."""
    files = folder.path
    nodes = [{"id": "problem", "kind": "problem", "title": "Problema", "time": 0, "instances": list(folder.instances())}]
    if (analysis := folder.read("analysis.json")) is not None:
        nodes.append({"id": "analysis", "kind": "analysis", "title": "Analisi", "time": mtime(files / "analysis.json"), "choice": analysis,
                      "conversation": conversation_of(folder, "analyze")})
    heat = folder_heats(folder)  # how many times each part changed in the encodings of its phase (support/heat.py)
    for k in folder.encodings():
        info, run = folder.encoding_info(k), folder.run(k)
        nodes.append({"id": f"enc:{k}", "kind": "encoding", "title": f"Encoding {k}", "k": k, "time": info.get("time", 0),
                      "info": info, "code": folder.encoding(k), "run": run, "status": (run or {}).get("status", "not run"),
                      "right": right_of(run), "templates": applied_templates(folder.encoding(k)),
                      "failures": [f for f in folder.failures() if f.get("encoding") == k], "heat": heat.get(k)})
    for f in sorted((files / "votes").glob("vote_*.json")):
        vote = json.loads(f.read_text(encoding="utf-8"))
        nodes.append({"id": f"vote:{vote['vote']}", "kind": "vote", "title": f"Voto {vote['vote']}", "time": vote.get("time", 0), "vote": vote})
    if decomposition:
        nodes.append({"id": "decomposition", "kind": "decomposition", "title": "Decomposizione", "time": mtime(files / "subtasks" / "decomposition.json"),
                      "output": decomposition.output, "reviews": decomposition.reviews, "chosen": folder.read("subtasks/chosen.json"),
                      "conversation": conversation_of(folder, "decompose")})
    return sorted(nodes, key=lambda n: (n["time"], n["id"] != "problem"))


def subtask_nodes(folder: Folder, decomposition) -> list[dict]:
    """The subtasks of the decomposition: what the decomposer wrote, their template, tests, results and attempts."""
    chosen = folder.read("subtasks/chosen.json") or []
    templates = folder.templates()
    return [{"id": f"sub:{s.id}", "kind": "subtask", "title": s.id, "subtask": {"id": s.id, "goal": s.goal, "description": s.description,
             "inputs": s.inputs, "outputs": s.outputs, "templates": s.templates}, "chosen": s.id in chosen,
             "template": templates.get(f"tiger/{s.id}", ""), "report": folder.read(f"templates/{s.id}.json"), "tests": folder.tests(s.id),
             "failures": folder.failures(subtask=s.id), "conversations": conversations_of(folder, f"implement_{s.id}") + conversations_of(folder, f"tests_{s.id}")}
            for s in decomposition.subtasks]


def mtime(path: Path) -> float:
    """When a file was written (0 when missing)."""
    return path.stat().st_mtime if path.exists() else 0


def conversation_of(folder: Folder, step: str) -> str:
    """The last conversation of a step ("" when none)."""
    found = conversations_of(folder, step)
    return found[-1] if found else ""


def conversations_of(folder: Folder, step: str) -> list[str]:
    """The conversations of a step, in order (paths in the folder)."""
    return [str(f.relative_to(folder.path)) for f in sorted((folder.path / "conversations").glob(f"*_{step}.json"))]


def live_step(folder: Folder) -> dict | None:
    """The step open now (started, not answered) when a command runs: its name and since when; the state of the state
    machine each piece of code is in (direct, final, S1: ANALYZE, WRITE, FIX, DEBUG, GROUND, DONE), the last one first."""
    if not running_of(folder):
        return None
    events = read_history(folder)
    opened, states = {}, {}
    for e in events:
        if e["kind"] == "step" and (m := re.match(r"(\w+): (started|answered)", e["text"])):
            opened.pop(m[1], None) if m[2] == "answered" else opened.__setitem__(m[1], e["time"])
        if e["kind"] == "state" and e.get("where"):
            states.pop(e["where"], None)
            states[e["where"]] = {"where": e["where"], "state": e.get("state", ""), "since": e["time"]}
    return {"steps": [{"step": k, "since": v} for k, v in opened.items()], "states": list(states.values())[::-1]}


# ---------------------------------------------------------------- history, files, terminal


def history(given: dict) -> dict:
    """The commands and actions of a folder (its last EVENTS), the command running and what its LLM does now."""
    folder = folder_of(given)
    llm = [e for e in read_jsonl(folder.path / "live.jsonl", LIVE_BYTES) if e.get("kind") == "llm"]
    return {"events": read_history(folder)[-EVENTS:], "running": running_of(folder), "llm": llm_now(llm) if llm and running_of(folder) else None,
            "now": time.time()}


def llm_now(events: list[dict]) -> dict:
    """The last LLM event with the whole text of the call under way (or just ended): its reasoning and its answer, put
    together from the pieces of the streamed events (thought, wrote) since the call began: its event waiting, or the end
    (answered) of the call before (the think tool's call has no event waiting)."""
    last = len(events) - 1
    start = max((i + (e["status"] == "answered") for i, e in enumerate(events)
                 if e.get("status") == "waiting" or (e.get("status") == "answered" and i < last)), default=0)
    call = events[start:]
    return events[-1] | {"reasoning": "".join(e.get("thought", "") for e in call), "answer": "".join(e.get("wrote", "") for e in call)}


def read_history(folder: Folder) -> list[dict]:
    """The events of history.jsonl."""
    return read_jsonl(folder.path / "history.jsonl", 3_000_000)


def read_jsonl(file: Path, tail: int) -> list[dict]:
    """The json lines of a file (its last tail bytes)."""
    if not file.exists():
        return []
    size = file.stat().st_size
    with file.open("rb") as f:
        f.seek(max(0, size - tail))
        lines = f.read().decode("utf-8", errors="replace").splitlines()[1 if size > tail else 0:]
    found = []
    for line in lines:
        try:
            found.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return found


def read_runs(file: Path) -> list[dict]:
    """The records of a runs.jsonl."""
    return read_jsonl(file, 50_000_000)


def file_of(given: dict) -> dict:
    """A file of a folder (a conversation, a template...), as text."""
    folder = folder_of(given)
    path = folder.inside(given.get("path", ""))
    if not path.is_file():
        raise ValueError(f"there is no file {given.get('path')}")
    return {"path": given["path"], "text": path.read_text(encoding="utf-8", errors="replace")}


def bench(given: dict) -> dict:
    """A benchmark: its summary.md and its runs (without their instances)."""
    path = collection_path(given.get("collection", ""))
    summary = path / "summary.md"
    rows = [{k: v for k, v in r.items() if k != "instances"} for r in read_runs(path / "runs.jsonl")]
    return {"summary": summary.read_text(encoding="utf-8") if summary.exists() else "", "runs": rows}


# ---------------------------------------------------------------- how it works


def how(_: dict) -> list[dict]:
    """What the "Come funziona" tab lists: the description, then every prompt."""
    docs = [{"id": "doc:how", "group": "Descrizione", "title": "Come funziona (attuale)"},
            {"id": "doc:pipeline", "group": "Descrizione", "title": "The agent, step by step (English)"},
            {"id": "doc:spec", "group": "Descrizione", "title": "Specifica della v2"}]
    prompts = [{"id": f"prompt:{f.relative_to(PROMPTS)}", "group": "Prompt (core/prompts)", "title": str(f.relative_to(PROMPTS))}
               for f in sorted(PROMPTS.rglob("*.md"), key=lambda f: (f.parent != PROMPTS, str(f.relative_to(PROMPTS))))]
    return docs + prompts


def how_file(given: dict) -> dict:
    """The text of one item of how()."""
    files = {"doc:how": HOW, "doc:pipeline": ROOT / "docs" / "pipeline.md",
             "doc:spec": ROOT / "docs" / "pipeline_v2_finale.md"}
    files |= {f"prompt:{f.relative_to(PROMPTS)}": f for f in PROMPTS.rglob("*.md")}
    if given.get("id") not in files:
        raise ValueError(f"unknown item {given.get('id')}")
    file = files[given["id"]]
    return {"text": file.read_text(encoding="utf-8") if file.exists() else "", "path": str(file.relative_to(ROOT)),
            "prompt": given["id"].startswith("prompt:"), "svg": file.suffix == ".svg"}


# ---------------------------------------------------------------- the web server

API = "/api/"
COOKIE = "tiger_token"
LOGIN = """<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>tigerASP</title>
<style>body{font:15px system-ui;display:grid;place-items:center;height:100vh;margin:0;background:#f3f4f1}
form{background:#fff;padding:28px;border-radius:8px;box-shadow:0 1px 4px #0002;display:grid;gap:12px;width:280px}
input,button{font:inherit;padding:8px}p{color:#b00020;margin:0}</style>
<form method="post" action="/login"><b>tigerASP</b>
<input type="password" name="token" placeholder="Token" autofocus>{error}<button>Login</button></form>"""
TOKEN = ""


class Handler(BaseHTTPRequestHandler):
    """The page and its JSON API, behind the token."""

    def do_GET(self):
        path = unquote(urlparse(self.path).path)
        if path == "/login":
            return self.send(200, LOGIN.replace("{error}", ""))
        if path == "/logout":
            return self.send(303, "", headers={"Location": "/login", "Set-Cookie": f"{COOKIE}=; Path=/; Max-Age=0"})
        if not self.logged_in():
            return self.send(401, '{"error": "login required"}', "application/json") if path.startswith(API) \
                else self.send(303, "", headers={"Location": "/login"})
        if path in ("/", "/debug"):
            return self.send(200, PAGE.read_bytes())
        if path.startswith(API):
            code, found = get(path.removeprefix(API), parse_qs(urlparse(self.path).query))
            return self.send(code, json.dumps(found, default=str), "application/json")
        return self.send(404, "not found", "text/plain")

    def do_POST(self):
        path = urlparse(self.path).path
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        if path == "/login":
            given = (parse_qs(body.decode()).get("token") or [""])[0]
            if not hmac.compare_digest(given.encode(), TOKEN.encode()):
                return self.send(401, LOGIN.replace("{error}", "<p>Wrong token</p>"))
            return self.send(303, "", headers={"Location": "/", "Set-Cookie": f"{COOKIE}={given}; HttpOnly; SameSite=Lax; Path=/; Max-Age=2592000"})
        return self.send(404, "not found", "text/plain")

    def logged_in(self) -> bool:
        cookies = SimpleCookie(self.headers.get("Cookie", ""))
        return hmac.compare_digest((cookies[COOKIE].value if COOKIE in cookies else "").encode(), TOKEN.encode())

    def send(self, code: int, body: str | bytes, kind: str = "text/html; charset=utf-8", headers: dict | None = None):
        data = body.encode() if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


def main() -> None:
    """Entry point: serve the page."""
    global TOKEN
    args = parser_with(__doc__, [(("--host",), {"default": "0.0.0.0", "help": "bind address (default: 0.0.0.0)"}),
                                 (("--port",), {"type": int, "default": 8502, "help": "port (default: 8502)"})]).parse_args()
    load_dotenv(env_file())
    TOKEN = os.getenv("WEB_TOKEN") or secrets.token_urlsafe(24)
    print(f"tigerASP: http://{args.host}:{args.port}\nLogin token: {TOKEN}", flush=True)
    ThreadingHTTPServer((args.host, args.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
