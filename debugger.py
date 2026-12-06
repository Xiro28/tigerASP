"""The web page of tigerASP (debugger.html) and its server: the runs of the benchmarks, each one as a graph of its
subtasks, and what can be done on them.

    python debugger.py [--host 0.0.0.0] [--port 8502]   serve the page (login with WEB_TOKEN of the .env, tigerASP/.env
                                                        else agentic-asp-solver/.env, else a random one printed at start)
    python debugger.py --job JOB_FOLDER                 run one job (the page starts it in its own session; it goes on
                                                        when the page is closed or the server restarts)

What the page asks (get() and post(), behind the token):
- runs: every tigerASP run with a result.json (results/bench/<folder>/<problem>/run<k>/<config>/), newest first;
- graph: one run as a graph: instance inputs -> subtasks -> output predicates, with the code of every subtask;
- exchanges: the LLM conversation of one subtask (every attempt: system prompt, message, answer, what the checks found);
- test: the test of a subtask (its facts and expected result, which can be changed) on its code, with its answer sets;
- inspect: the program on an instance (or facts) with #show on the visible of one subtask: what that subtask gives;
- stats: clingo's statistics of the program on an instance, and the ground rules made by each subtask;
- jobs (rewrite): a subtask written again, in the background, and the new program scored on every instance:
    specific      the writer gets the problem text and the problem's predicate names, and is told not to generalize
                  (core/prompts/writer/specific.md): does writing neutral, reusable subtasks cost correctness?
    custom        the fields of the subtask (goal, description, in, visible, test...) and the LLM settings changed by hand
    manual        code written in the page: no LLM, only the checks, the test and the score
    specific_all  every subtask written again as in specific, one after the other
  A job never changes the run: it works on a copy, in results/debug/jobs/<time>-<kind>-<subtask>/ (job.json, log.txt,
  result.json, exit);
- problems, bench: the benchmark problems, and bench.py started from the page (one at a time: never two benches on
  one Ollama server), its log in results/debug/bench/<time>.out.
What runs now (a job, or every run of the newest benchmark) is shown live: the events of core/progress.py, written
to the progress.jsonl of the job or of the benchmark, as one lane per run (activity()): its components (decomposer,
S1..., composer) with their state, the one running now, its last events (LLM turns, tool calls, checks, scores).
"""

import ast
import hmac
import json
import os
import re
import secrets
import signal
import subprocess
import sys
import threading
import time
from dataclasses import asdict, fields
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

import yaml
from dotenv import load_dotenv

from core import progress
from core.baseline import agentic_dir
from core.asp import analyze, ground_counts, run_limited
from core.composer import LOCAL, AssemblyError, assemble, program_of, whose
from core.decomposer import Decomposition, Subtask, target, templates_of
from core.template_designer import DESIGNER
from run import env_file, parser_with

DESIGNER_PROMPT = "You write the tests of a piece"  # how core/prompts/template_designer/system.md starts

ROOT = Path(__file__).parent
BENCH = ROOT / "results" / "bench"
PROBLEMS = ROOT / "benchmarks" / "problems"
DEBUG = ROOT / "results" / "debug"
HOW = ROOT / "docs" / "come_funziona.md"  # how the pipeline works now (Italian), first in the "Come funziona" tab
PROMPTS = ROOT / "core" / "prompts"
ARCHITECTURE = ROOT / "architecture.svg"  # the diagram of the pipeline, served at /architecture.svg
STUDIES = ROOT / "studies"  # write-ups of the experiments on the pipeline (.md), shown in the Studi tab
JOBS = DEBUG / "jobs"
BENCHES = DEBUG / "bench"
WORD = re.compile(r"[\w-]+")
SUBTASK = re.compile(r"S\d+")
ENDPOINTS = {"laia-1 gpu-0": ("https://laia-1.alviano.net:11444/gpu-0", "LAIA_API_KEY"),
             "laia-3 gpu-0": ("http://127.0.0.1:11430", ""), "laia-3 gpu-1": ("http://127.0.0.1:11431", ""),
             "laia-3 gpu-2": ("http://127.0.0.1:11432", "")}
GRAPHED = ("template", "scratch")  # the frameworks of tigerASP: their runs have a decomposition (result.json) to draw
DEFAULTS = {"endpoint": "laia-1 gpu-0", "model": "qwen3.8:27b", "think": "true", "temperature": 0.0, "seed": 0,
            "num_ctx": 131072, "attempts": 3, "sized": True, "cache": False}
EDITABLE = ("goal", "description", "inputs", "outputs", "tests", "rename", "adapters")
KINDS = ("specific", "custom", "manual", "specific_all")
MODELS = 5  # answer sets shown by test and inspect
SECONDS = 60  # default limit of clingo for inspect and stats (grounding and solving each)
COUNT_SECONDS = 10  # seconds of grounding watched to count the ground rules of each subtask
SKIP_FIELDS = ("exchanges",)  # fields of a subtask the graph leaves out (sent by exchanges)
TAIL = 3_000_000  # bytes read from the end of a progress.jsonl
EVENTS = 80  # last events of a lane sent to the page


def get(name: str, query: dict) -> tuple[int, object]:
    """A GET of the page: (http code, json)."""
    given = {k: (v or [""])[0] for k, v in query.items()}
    actions = {"runs": runs, "graph": graph, "exchanges": exchanges, "jobs": jobs, "job": job, "problems": problems,
               "problem": problem_view, "bench": bench_status, "settings": settings, "history": history,
               "studies": studies, "study": study, "compare": compare, "how": how, "how_file": how_file}
    if name not in actions:
        return 404, {"error": f"unknown action {name}"}
    return answer(lambda: actions[name](given))


def post(name: str, body: dict) -> tuple[int, object]:
    """A POST of the page: (http code, json)."""
    actions = {"test": test, "inspect": inspect, "stats": stats, "rewrite": rewrite, "stop": stop, "bench": start_bench}
    if name not in actions:
        return 404, {"error": f"unknown action {name}"}
    return answer(lambda: actions[name](body))


def answer(action) -> tuple[int, object]:
    """(200, the result), or (400, the error) when the request names something that does not exist."""
    try:
        return 200, action()
    except (ValueError, FileNotFoundError, KeyError, StopIteration) as e:
        return 400, {"error": str(e) or type(e).__name__}


# ---------------------------------------------------------------- the runs


def runs(given: dict) -> list[dict]:
    """The runs of the current benchmark of each framework (config: template, scratch): the newest folder with runs of
    that framework (a result.json, a live.json, or a decomposition going on), each run with its score from
    runs.jsonl; then the problems that benchmark has not run (queued while it runs). A run is running only while
    its benchmark runs: a live.json left by a stopped benchmark is an interrupted run. Every run, of every benchmark,
    newest first, with all=1 (the older benchmarks are in the Benchmark tab)."""
    going = {b["folder"] for b in running_benches()}
    results = {p.parent: p for p in BENCH.glob("*/*/run*/*/live.json")} | {p.parent: p for p in BENCH.glob("*/*/run*/*/result.json")}
    found = []
    for result in sorted(results.values(), key=lambda p: p.parts[-5], reverse=True):
        folder, problem, run, config = result.parts[-5], result.parts[-4], result.parts[-3].removeprefix("run"), result.parts[-2]
        record = record_of({"folder": folder, "problem": problem, "run": run, "config": config}) or {}
        live = result.name == "live.json"
        found.append({"folder": folder, "problem": problem, "run": run, "config": config, "version": record.get("version"), "label": record.get("label", ""),
                      "num_ctx": record.get("num_ctx") or SERVER_DEFAULT_CTX, "default_ctx": not record.get("num_ctx"),
                      "model": record.get("model"), "correct": record.get("correct"), "total": record.get("total"),
                      "hidden_correct": record.get("hidden_correct"), "hidden_total": record.get("hidden_total"),
                      "outcome": record.get("outcome", ""), "recorded": bool(record), "running": live and folder in going,
                      "interrupted": live and folder not in going})
    found += [key | {"version": None, "model": None, "correct": None, "total": None, "outcome": "", "recorded": False,
                     "running": True, "interrupted": False} for key in decomposing()]  # begun: no graph of subtasks yet
    if given.get("all"):
        return found
    return by_version(found, {b for b in going})


VERSIONS_SHOWN = 2  # groups (version and context) of each framework in the run list; the older ones are in the Benchmark tab


def by_version(found: list[dict], going: set[str]) -> list[dict]:
    """The run list: for each framework its VERSIONS_SHOWN newest groups of runs, a group being a version with a context
    size (the newest first, by their newest folder), each with every problem it ran, from any of its folders (a rerun
    of some problems joins its group; for a problem the newest folder counts); the runs going on first ("running");
    under the newest group the problems it did not run."""
    group = lambda r: f'{r["version"]}|{r["num_ctx"]}|{r.get("label", "")}'
    newest: dict[str, dict[str, str]] = {}
    for r in found:
        if r.get("version") is not None:
            newest.setdefault(r["config"], {})
            newest[r["config"]][group(r)] = max(newest[r["config"]].get(group(r), ""), r["folder"])
    shown = {c: sorted(g, key=lambda k: g[k], reverse=True)[:VERSIONS_SHOWN] for c, g in newest.items()}
    kept, seen = [], set()
    for r in found:  # newest folder first
        if r.get("running"):
            kept.append(r | {"version": "running", "group": "running"})
        elif r.get("version") is not None and group(r) in shown.get(r["config"], []) and (key := (r["config"], group(r), r["problem"], r["run"])) not in seen:
            seen.add(key)
            kept.append(r | {"group": group(r)})
    frameworks = sorted(set(shown) | {r["config"] for r in kept} | {"template"}, key=lambda c: (c not in GRAPHED, c))
    names = sorted(f.name for f in PROBLEMS.iterdir() if f.is_dir())
    done = {(r["problem"], r["config"], r["group"]) for r in kept}
    running = {(r["problem"], r["config"]) for r in kept if r["group"] == "running"}
    first = {c: shown[c][0] for c in shown if shown[c]}
    never = [{"problem": n, "folder": "", "config": c, "group": g, "version": int(g.split("|")[0]), "num_ctx": int(g.split("|")[1]), "label": g.split("|")[2],
              "queued": False} for c, g in first.items() for n in names if (n, c, g) not in done and (n, c) not in running]
    order = {c: i for i, c in enumerate(frameworks)}
    rank = lambda r: -1 if r["group"] == "running" else shown.get(r["config"], []).index(r["group"]) if r["group"] in shown.get(r["config"], []) else 99
    return sorted(kept + never, key=lambda r: (order[r["config"]], rank(r), not r["folder"], r["problem"], r.get("run", "")))


def run_key(given: dict) -> dict:
    """folder, problem, run and config of a request, checked (ValueError when one is not a plain name)."""
    key = {k: str(given.get(k, "")) for k in ("folder", "problem", "run", "config")}
    if not all(WORD.fullmatch(v) for v in key.values()):
        raise ValueError("folder, problem, run and config are needed")
    return key


def run_folder(key: dict) -> Path:
    """The folder of a run."""
    return BENCH / key["folder"] / key["problem"] / f"run{key['run']}" / key["config"]


def read_result(key: dict) -> dict:
    """The result.json of a run; while it runs, its live.json (core/pipeline.py snapshot: outcome RUNNING)."""
    folder = run_folder(key)
    found = folder / "result.json" if (folder / "result.json").exists() else folder / "live.json"
    return json.loads(found.read_text(encoding="utf-8"))


def record_of(key: dict) -> dict | None:
    """The line of runs.jsonl of a run (its scores and LLM settings), None when the benchmark did not record it."""
    file = BENCH / key["folder"] / "runs.jsonl"
    lines = file.read_text(encoding="utf-8").splitlines() if file.exists() else []
    return next((r for r in map(json.loads, filter(str.strip, lines))
                 if r["problem"] == key["problem"] and str(r["run"]) == str(key["run"]) and r["config"] == key["config"]), None)


def decomposition_of(result: dict) -> Decomposition:
    """The decomposition of a result.json, with its subtasks (fields of older versions dropped; until version 43 one
    "template", and a "how" written by the decomposer)."""
    given, known = result["decomposition"], {f.name for f in fields(Subtask)}
    subtasks = [Subtask(**{k: v for k, v in s.items() if k in known} | {"tests": old_tests(s), "templates": templates_of(s)})
                for s in given["subtasks"]]
    return Decomposition(subtasks=subtasks, output=given.get("output", []), facts=given.get("facts", ""),
                         expected=given.get("expected", ""))


def old_tests(s: dict) -> list[dict]:
    """The tests of a subtask of a result.json; until version 40 the one test the decomposer wrote (test_facts,
    test_expect: UNSAT, SAT or atoms an answer set contains), read as a test of today when its atoms can be read."""
    if "tests" in s or not (s.get("test_facts") or s.get("test_expect")):
        return s.get("tests", [])
    from core.validate import is_unsat, read_test
    expect = s.get("test_expect", "")
    atoms = "" if is_unsat(expect) or expect.strip().upper() == "SAT" else expect
    try:
        return [read_test({"case": "the decomposer's test", "facts": s.get("test_facts", ""), "unsat": is_unsat(expect), "contains": atoms})]
    except ValueError:
        return []


def subtask_of(decomposition: Decomposition, name: str) -> Subtask:
    """One subtask by id (ValueError when there is none)."""
    if not SUBTASK.fullmatch(name or ""):
        raise ValueError("no subtask given")
    found = next((s for s in decomposition.subtasks if s.id == name), None)
    if not found:
        raise ValueError(f"no subtask {name} in this run")
    return found


def graph(given: dict) -> dict:
    """One run as a graph: nodes (instance inputs, subtasks, output predicates), edges labelled with the predicate
    they carry, the programs, the files of the run and its scores."""
    key = run_key(given)
    if not any((run_folder(key) / name).exists() for name in ("live.json", "result.json")) and key in decomposing():
        return decomposing_graph(key)
    result, folder = read_result(key), run_folder(key)
    decomposition = decomposition_of(result)
    record = record_of(key) or {}
    return {"key": key, "problem": (PROBLEMS / key["problem"] / "problem.md").read_text(encoding="utf-8"),
            "subtasks": [node(s) for s in decomposition.subtasks], "inputs": decomposition.inputs(),
            "output": decomposition.output, "edges": edges(decomposition), "outcome": result.get("outcome", ""),
            "decomposer": {k: result["decomposition"].get(k) for k in ("facts", "expected", "reviews")}
            | {"calls": len(result["decomposition"].get("exchanges") or [])},
            "program": text(folder / "program.lp"), "expanded": text(folder / "program_expanded.lp"),
            "composer": text(folder / "composer.txt"), "errors": result.get("composer_errors", []) + result.get("left_out", []),
            "files": sorted(str(p.relative_to(folder)) for p in folder.rglob("*") if p.is_file()),
            "scores": record.get("instances", {}), "record": {k: v for k, v in record.items() if k != "instances"},
            "instances": instance_names(key["problem"]), "settings": llm_defaults(record),
            "states": live_states(key) if result.get("outcome") == "RUNNING" else {},
            "earlier": [earlier_graph(r) for r in result.get("earlier_rounds") or json.loads(text(folder / "earlier_rounds.json") or "[]")]}


def earlier_graph(past: dict) -> dict:
    """A failed round of a run (result.json earlier_rounds; for runs of older versions, earlier_rounds.json put in its
    folder by replaying the round from the LLM cache): its decomposition as the graph draws it, why it failed."""
    decomposition = decomposition_of(past)
    return {"round": past["round"], "subtasks": [node(s) for s in decomposition.subtasks], "inputs": decomposition.inputs(),
            "output": decomposition.output, "edges": edges(decomposition), "errors": past.get("errors", []),
            "failing": past.get("failing", []), "program": past.get("program", "")}


def decomposing_graph(key: dict) -> dict:
    """The graph of a run whose decomposition goes on: the problem and the state of its pipeline, no subtasks yet."""
    return {"key": key, "problem": (PROBLEMS / key["problem"] / "problem.md").read_text(encoding="utf-8"), "subtasks": [],
            "inputs": [], "output": [], "edges": [], "outcome": "RUNNING", "decomposer": {"calls": 0}, "program": "",
            "expanded": "", "composer": "", "errors": [], "files": [], "scores": {}, "record": {},
            "instances": instance_names(key["problem"]), "settings": llm_defaults({}), "states": live_states(key), "earlier": []}


def live_lane(key: dict) -> dict | None:
    """The lane of a run going on, from the events of its benchmark (progress.jsonl)."""
    who = f"{key['problem']}#{key['run']}/{key['config']}"
    return next((l for l in activity(BENCH / key["folder"] / "progress.jsonl") if l["who"] == who), None)


def live_states(key: dict) -> dict[str, str]:
    """The state of each component of a run going on (pending, running, passed, failed), and under "phase" what the
    running one does now (its last activity: the round of the composer, the subtask the checker reads)."""
    lane = live_lane(key)
    return {c["node"]: c["status"] for c in lane["components"]} | {"phase": lane["phase"], "phase_of": lane["now"]} if lane else {}


def node(s: Subtask) -> dict:
    """A subtask as the graph shows it: its fields, what it reads and defines on the problem's predicates, its state."""
    from core.validate import test_text
    tests_from = "" if not s.tests else f"dumbo-asp, template {', '.join(s.templates)}" if any(t.get("template") for t in s.tests) else "template designer"
    return {k: v for k, v in asdict(s).items() if k not in SKIP_FIELDS} | {
        "reads": [target(s, i) for i in s.inputs], "defines": [target(s, o) for o in s.outputs], "ok": s.ok,
        "calls": sum(not designed(e) for e in s.exchanges), "tests_text": [test_text(t) for t in s.tests],
        "tests_from": tests_from}


def edges(decomposition: Decomposition) -> list[dict]:
    """The edges of the graph: from the subtask that defines a predicate (or from the instance input it comes from,
    through the adapters of the subtask) to each subtask that reads it, and to the output predicates."""
    producers = {target(s, o): s.id for s in decomposition.subtasks for o in s.outputs}
    inputs, found = set(decomposition.inputs()), []
    for s in decomposition.subtasks:
        adapted = analyze(s.adapters) if s.adapters.strip() else None
        for read in dict.fromkeys(target(s, i) for i in s.inputs):
            found += edges_into(s.id, read, producers, inputs, adapted)
    found += [{"from": producers[o], "to": f"out:{o}", "label": o} for o in decomposition.output if o in producers]
    return found


def edges_into(subtask: str, read: str, producers: dict, inputs: set, adapted) -> list[dict]:
    """The edges that bring one predicate a subtask reads."""
    if read in producers:
        return [{"from": producers[read], "to": subtask, "label": read}]
    if adapted and not adapted.error and read in adapted.heads:
        return [{"from": f"in:{u}", "to": subtask, "label": f"{u} → {read}", "adapter": True} for u in sorted(adapted.used) if u in inputs]
    return [{"from": f"in:{read}", "to": subtask, "label": read}] if read in inputs else []


def text(file: Path) -> str:
    """A file of a run ("" when missing)."""
    return file.read_text(encoding="utf-8") if file.exists() else ""


def instance_names(problem: str) -> list[str]:
    """The instances of a problem (example first)."""
    found = sorted(f.stem for f in (PROBLEMS / problem / "instances").glob("*.lp"))
    return sorted(found, key=lambda n: (n != "example", len(n), n))


def llm_defaults(record: dict) -> dict:
    """The LLM settings of a job: those of the run (runs.jsonl), else DEFAULTS."""
    taken = {k: record[k] for k in ("model", "think", "temperature", "seed", "num_ctx") if record.get(k) not in (None, "")}
    return DEFAULTS | taken


def settings(_: dict) -> dict:
    """What the forms of the page offer."""
    return {"endpoints": list(ENDPOINTS), "defaults": DEFAULTS, "kinds": KINDS, "editable": EDITABLE,
            "configs": ["template", "scratch", "baseline", "baseline_clingo"]}


def exchanges(given: dict) -> list[dict]:
    """The LLM conversation of one subtask (its writer), of the decomposer (subtask "decomposer": its calls and its
    checker's) or of the template designer (subtask "designer": its calls for every subtask, each with its id): every
    exchange (system, sent, answer, result)."""
    decomposition = read_result(run_key(given))["decomposition"]
    if given.get("subtask") == "decomposer":
        return decomposition.get("exchanges", [])
    if given.get("subtask") == "designer":
        return [e | {"subtask": s["id"]} for s in decomposition["subtasks"] for e in s.get("exchanges", []) if designed(e)]
    found = next((s for s in decomposition["subtasks"] if s["id"] == given.get("subtask")), None)
    if found is None:
        raise ValueError("no such subtask")
    return [e for e in found.get("exchanges", []) if not designed(e)]


def history(given: dict) -> dict:
    """The history of a run of a benchmark (its events in progress.jsonl: core/progress.py), oldest first, each with the
    node it belongs to (an LLM call or a tool belongs to the node at work when it came), seconds from the start, and
    the time it took: an LLM answer (seconds, tokens, or from the cache), a result of run_code (from its call); a node of
    an earlier round is named "<node> (giro <k>)", the last round's nodes keep their names; the LLM call still waited for, with since when. And for every node the time it took: its span, LLM time, calls, tokens,
    run_code time and calls, attempts."""
    key = run_key(given)
    file = BENCH / key["folder"] / "progress.jsonl"
    prefix = f"{key['problem']}#{key['run']}/"
    lanes = {prefix + key["config"], prefix + ("decomposer_templates" if key["config"] == "template" else "decomposer")}
    found = [e for e in map(json.loads, text(file).splitlines()) if e.get("who") in lanes] if file.exists() else []
    events, node, called, waited, round_ = [], "run", None, None, 0
    last = max((e.get("round") or 0 for e in found if e["kind"] == "round"), default=0)
    for e in found:
        if e["kind"] == "llm" and e.get("status") == "streaming":
            continue
        round_ = e.get("round") or round_ if e["kind"] == "round" else round_
        node = e.get("node") or node
        # the subtasks of an earlier round (its decomposition failed) are other subtasks with the same names
        e = e | {"node": f"{node} (giro {round_})" if round_ < last and node != "run" else node}
        if e["kind"] == "llm" and e.get("status") == "waiting":
            waited = e
            continue
        if e["kind"] == "llm":
            waited = None
        if e["kind"] == "tool":
            called = e
        elif e["kind"] == "result" and called:
            e["seconds"], called = round(e["time"] - called["time"], 1), None
        events.append(e)
    start = found[0]["time"] if found else 0
    events = [e | {"t": round(e["time"] - start, 1)} for e in events]
    return {"start": start, "events": events, "waiting": waited and waited | {"t": round(waited["time"] - start, 1)},
            "nodes": node_times(events)}


def node_times(events: list[dict]) -> list[dict]:
    """The time each node took, in the order they started: span, LLM (seconds, calls, tokens, cached answers),
    run_code (seconds, calls), attempts."""
    nodes: dict[str, dict] = {}
    for e in events:
        n = nodes.setdefault(e["node"], {"node": e["node"], "first": e["t"], "last": e["t"], "llm": 0.0, "calls": 0, "tokens": 0,
                                         "cached": 0, "tool": 0.0, "tools": 0, "attempts": 0})
        n["last"] = e["t"]
        if e["kind"] == "llm":
            n["cached"] += bool(e.get("cached"))
            n["calls"] += not e.get("cached")
            n["llm"] += e.get("seconds") or 0
            n["tokens"] += e.get("tokens") or 0
        elif e["kind"] == "result" and "seconds" in e:
            n["tool"] += e["seconds"]
            n["tools"] += 1
        elif e["kind"] == "attempt":
            n["attempts"] += 1
    return [n | {"span": round(n["last"] - n["first"], 1), "llm": round(n["llm"], 1), "tool": round(n["tool"], 1)} for n in nodes.values()]


def designed(exchange: dict) -> bool:
    """An exchange of the template designer (in subtask.exchanges with the writer's): its role, or, before it was
    written (the first runs of version 42), its system prompt."""
    return exchange.get("role") == DESIGNER or str(exchange.get("system", "")).startswith(DESIGNER_PROMPT)


# ---------------------------------------------------------------- clingo on a run


def loaded(body: dict) -> tuple[dict, Decomposition]:
    """The run of a request and its decomposition, with the code of a finished job instead when body names one."""
    key = run_key(body)
    decomposition = decomposition_of(read_result(key))
    if body.get("job"):
        done = job({"id": body["job"]})
        if done.get("result", {}).get("decomposition"):
            decomposition = decomposition_of(done["result"])
    return key, decomposition


def facts_of(key: dict, body: dict) -> str:
    """The facts of a request: an instance of the problem (body["instance"]) or facts written in the page."""
    if body.get("instance"):
        if not WORD.fullmatch(body["instance"]):
            raise ValueError("bad instance name")
        return (PROBLEMS / key["problem"] / "instances" / f"{body['instance']}.lp").read_text(encoding="utf-8")
    return body.get("facts", "")


def test(body: dict) -> dict:
    """The tests of a subtask on its code (tests, as json, and code can be changed in the page): passed or what failed,
    why some are not run, and for each test the answer sets of its code on its facts, shown on its out."""
    from core.validate import declared, run_test, runnable_tests, test_failure, test_text
    _, decomposition = loaded(body)
    s = subtask_of(decomposition, body.get("subtask", ""))
    s.tests = edited({"tests": body["tests"]})["tests"] if "tests" in body else s.tests
    s.code = body.get("code", s.code)
    failure, (tests, notes) = run_test(s), runnable_tests(s)
    shown = "".join(f"\n#show {o}." for o in s.outputs) or "\n#show."
    runs = [(t, run_limited(declared(s.inputs) + "\n" + s.code + "\n" + t["facts"] + shown, models=MODELS, timeout=10, project=True))
            for t in tests]
    return {"passed": not failure, "failure": failure, "notes": notes,
            "runs": [{"test": test_text(t), "spec": t, "failure": test_failure(s, t) if s.code.strip() else "there is no code",
                      "status": got["status"], "answers": got["answers"], "error": got["error"]} for t, got in runs]}


def inspect(body: dict) -> dict:
    """The program on an instance or facts, shown on the out of one subtask (its predicates in the program), on the
    predicates asked (body["show"]: name/arity), or on the output of the problem: what that subtask gives on it."""
    key, decomposition = loaded(body)
    asked = [p for p in body.get("show") or [] if re.fullmatch(r"[a-z_][\w']*/\d+", p)]
    shown = asked or shown_of(decomposition, body.get("subtask", ""))
    program = without_show(assemble(decomposition)) + "".join(f"\n#show {p}." for p in shown)
    seconds = limit(body)
    started = time.time()
    got = run_limited(program + "\n" + facts_of(key, body), models=int(body.get("models") or MODELS), timeout=seconds, ground_limit=seconds)
    unique = list(dict.fromkeys(tuple(sorted(a)) for a in got["answers"]))  # the same answer, once (projected on shown)
    return {"shown": shown, "status": got["status"], "answers": [list(a) for a in unique], "error": got["error"],
            "messages": got["messages"][:20], "stats": got.get("stats", ""), "seconds": round(time.time() - started, 2)}


def shown_of(decomposition: Decomposition, name: str) -> list[str]:
    """The predicates to show: the out of the subtask named, on the problem's predicates, else the output."""
    return [target(s, o) for s in [subtask_of(decomposition, name)] for o in s.outputs] if name else decomposition.output


def without_show(program: str) -> str:
    """The program without its #show directives."""
    return "\n".join(line for line in program.splitlines() if not line.strip().startswith("#show"))


def limit(body: dict) -> int:
    """The seconds of clingo asked by the page, between 1 and 600."""
    return max(1, min(600, int(body.get("seconds") or SECONDS)))


def stats(body: dict) -> dict:
    """clingo's statistics of the program on an instance (clingo --stats=2, JSON), with the times, and the ground rules
    of each subtask (counted in COUNT_SECONDS seconds of grounding, by the predicate of their head)."""
    key, decomposition = loaded(body)
    program = assemble(decomposition) + "\n" + facts_of(key, body)
    seconds = limit(body)
    found = clingo_stats(program, seconds)
    found["subtasks"] = ground_by_subtask(decomposition, program) if body.get("count", True) else {}
    return found


def clingo_stats(program: str, seconds: int) -> dict:
    """clingo on the program with --stats=2 in JSON: result, times, the sections of the statistics; stopped after
    2 x seconds (grounding has no limit of its own in clingo)."""
    command = [sys.executable, "-m", "clingo", "-", "--outf=2", "--stats=2", "-n", "1", f"--time-limit={seconds}", "-q1"]
    started = time.time()
    try:
        done = subprocess.run(command, input=program, capture_output=True, text=True, timeout=2 * seconds + 5)
    except subprocess.TimeoutExpired:
        return {"result": "STOPPED", "wall": round(time.time() - started, 2),
                "note": f"stopped after {2 * seconds + 5} s: most likely the grounding (see the ground rules by subtask)"}
    try:
        data = json.loads(done.stdout)
    except json.JSONDecodeError:
        return {"result": "ERROR", "wall": round(time.time() - started, 2), "note": done.stderr[-3000:]}
    return {"result": data.get("Result"), "models": data.get("Models"), "time": data.get("Time"), "stats": data.get("Stats", {}),
            "wall": round(time.time() - started, 2), "note": done.stderr.strip()[-2000:]}


def ground_by_subtask(decomposition: Decomposition, program: str) -> dict:
    """The ground rules clingo made in COUNT_SECONDS seconds, by subtask, then by the predicate of their head (with
    the names of the subtask's own code; constraints as ":- name"); "other": instance facts, adapters, constraints
    on the problem's predicates only."""
    counts = ground_counts(program, COUNT_SECONDS)
    by: dict[str, list] = {}
    for name, count in counts.most_common():
        owner, own = whose(decomposition, name.removeprefix(":-"), counts)
        if name.startswith(":-") and not LOCAL.match(name[2:]):
            owner = ""
        by.setdefault(owner or "other", []).append([(":- " if name.startswith(":-") else "") + (own or name.removeprefix(":-")), count])
    return {"by": by, "totals": {k: sum(c for _, c in v) for k, v in by.items()}, "all": sum(counts.values()), "seconds": COUNT_SECONDS}


# ---------------------------------------------------------------- jobs


def rewrite(body: dict) -> dict:
    """Start a job (KINDS) on a run, in its own session; its id."""
    key = run_key(body)
    kind = body.get("kind", "")
    if kind not in KINDS:
        raise ValueError(f"kind must be one of {', '.join(KINDS)}")
    if kind != "specific_all":
        subtask_of(decomposition_of(read_result(key)), body.get("subtask", ""))
    name = f"{time.strftime('%Y%m%d-%H%M%S')}-{kind}-{body.get('subtask') or 'all'}"
    folder = JOBS / name
    folder.mkdir(parents=True)
    spec = {"run": key, "kind": kind, "subtask": body.get("subtask", ""), "fields": edited(body.get("fields") or {}),
            "code": body.get("code", ""), "params": DEFAULTS | (body.get("params") or {}), "note": body.get("note", ""),
            "specific": kind in ("specific", "specific_all") or bool(body.get("specific"))}
    (folder / "job.json").write_text(json.dumps(spec, indent=2), encoding="utf-8")
    start_job(folder)
    return {"id": name}


def edited(given: dict) -> dict:
    """The fields of a subtask changed in the page (only EDITABLE ones; in/visible as lists, rename as a dict, tests from
    their json)."""
    found = {k: v for k, v in given.items() if k in EDITABLE}
    for name in ("inputs", "outputs"):
        if isinstance(found.get(name), str):
            found[name] = [p.strip() for p in found[name].replace("\n", ",").split(",") if p.strip()]
    if isinstance(found.get("tests"), str):
        from core.validate import read_test
        try:
            found["tests"] = [read_test(t) for t in json.loads(found["tests"] or "[]")]
        except (json.JSONDecodeError, AttributeError, TypeError) as e:
            raise ValueError(f"tests: a json list of tests ({e})") from e
    if isinstance(found.get("rename"), str):
        found["rename"] = dict(pair.split("=", 1) for pair in re.split(r"[\n,]+", found["rename"].replace(" ", "")) if "=" in pair)
    return found


def start_job(folder: Path) -> None:
    """Run the job in its own session (it outlives the server), its pid in pid, its exit code in exit."""
    command = '"$0" debugger.py --job "$1" > "$1/output.txt" 2>&1; echo $? > "$1/exit"'
    process = subprocess.Popen(["sh", "-c", command, sys.executable, str(folder)], cwd=ROOT, start_new_session=True)
    (folder / "pid").write_text(str(process.pid))
    threading.Thread(target=process.wait, daemon=True).start()


def jobs(given: dict) -> list[dict]:
    """Every job, newest first (only those of one run when the request names it), without their texts."""
    found = sorted((f for f in JOBS.glob("*") if f.is_dir()), reverse=True) if JOBS.exists() else []
    wanted = run_key(given) if given.get("folder") else None
    listed = [summary_of(f) for f in found]
    return [j for j in listed if not wanted or j["run"] == wanted]


def summary_of(folder: Path) -> dict:
    """One job in the list: what it does, whether it runs, its score."""
    spec = json.loads(text(folder / "job.json") or "{}")
    result = json.loads(text(folder / "result.json") or "{}")
    ended = (folder / "exit").exists()
    alive = not ended and Path(f"/proc/{text(folder / 'pid').strip() or 0}").exists()
    return {"id": folder.name, "kind": spec.get("kind"), "subtask": spec.get("subtask"), "run": spec.get("run"),
            "specific": spec.get("specific"), "note": spec.get("note", ""), "running": alive,
            "stopped": not ended and not alive,  # killed (stopped from the page, or the machine restarted) before its end
            "exit": text(folder / "exit").strip(), "correct": result.get("correct"), "total": result.get("total"),
            "before": result.get("before"), "error": result.get("error", ""),
            "started": (folder / "job.json").stat().st_mtime if (folder / "job.json").exists() else 0}


def job(given: dict) -> dict:
    """One job: what was asked, its log so far, and its result once it ended."""
    name = given.get("id", "")
    folder = JOBS / name
    if not re.fullmatch(r"[\w-]+", name) or not folder.is_dir():
        raise ValueError("no such job")
    return summary_of(folder) | {"spec": json.loads(text(folder / "job.json") or "{}"), "log": text(folder / "log.txt")[-20000:],
                                 "output": text(folder / "output.txt")[-5000:], "result": json.loads(text(folder / "result.json") or "{}"),
                                 "lanes": activity(folder / "progress.jsonl"), "now": time.time()}


def activity(file: Path) -> list[dict]:
    """The lanes of a progress.jsonl (core/progress.py), oldest first: one per thread (a run of a benchmark, its
    decomposer, a job), with its components in order and their state, the one running now, whether it waits for
    the LLM (since when) and its last events."""
    lanes: dict[str, dict] = {}
    for event in events_of(file):
        who = run_of(event["who"])
        lane = lanes.setdefault(who, {"who": who, "start": event["time"], "components": {}, "events": []})
        if event["kind"] == "round" and event.get("round", 1) > 1:  # a new decomposition: new subtasks
            lane["components"] = {k: v for k, v in lane["components"].items() if k in ("run", "decomposer")}
        if event["kind"] == "component":
            lane["components"][event["node"]] = {"label": event["text"], "status": event["status"], "time": event["time"]}
        lane["events"].append(event)
    return [described(lane) for lane in lanes.values()]


def run_of(who: str) -> str:
    """The lane of a run: the decomposition of a benchmark (its thread <problem>#<k>/decomposer_templates, or
    /decomposer without templates) belongs to the run that uses it (<problem>#<k>/template, or /scratch)."""
    return re.sub(r"/decomposer_templates$", "/template", re.sub(r"/decomposer$", "/scratch", who))


def decomposing() -> list[dict]:
    """The tigerASP runs of the running benchmarks that have begun but have no live.json yet (their decomposition goes
    on): their keys."""
    found = []
    for b in running_benches():
        for lane in activity(BENCH / b["folder"] / "progress.jsonl") if b["folder"] else []:
            m = re.fullmatch(r"(\w+)#(\d+)/(\w+)", lane["who"])
            if m and m[3] in GRAPHED and not lane["done"]:
                key = {"folder": b["folder"], "problem": m[1], "run": m[2], "config": m[3]}
                if not any((run_folder(key) / name).exists() for name in ("live.json", "result.json")):
                    found.append(key)
    return found


def events_of(file: Path) -> list[dict]:
    """The events of a progress.jsonl (its last TAIL bytes)."""
    if not file.exists():
        return []
    size = file.stat().st_size
    with file.open("rb") as f:
        f.seek(max(0, size - TAIL))
        lines = f.read().decode("utf-8", errors="replace").splitlines()[1 if size > TAIL else 0:]  # a cut first line apart
    found = []
    for line in lines:
        try:
            found.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return found


def described(lane: dict) -> dict:
    """A lane as the page shows it: the component running now, whether the run ended, the LLM it waits for."""
    components, events = lane["components"], lane["events"]
    running = [k for k, v in components.items() if v["status"] == "running" and k != "run"]
    calls = [e for e in events if e["kind"] == "llm"]
    opened = next((k for k in range(len(calls) - 1, -1, -1) if calls[k].get("status") in ("waiting", "answered")), None)
    call = calls[opened] if opened is not None and calls[opened]["status"] == "waiting" else None  # a call not answered yet
    streamed = [e for e in calls[opened + 1:] if e.get("status") == "streaming"] if call else []
    now = running[-1] if running else ""
    phases = [e["text"] for e in events if now and e["kind"] == "activity" and e["time"] >= components[now]["time"]
              and e.get("node") in (None, now)]  # what the component does now: its last activity (round 2 of 3)
    return {"who": lane["who"], "start": lane["start"], "last": events[-1]["time"], "now": now, "phase": phases[-1] if phases else "",
            "done": components.get("run", {}).get("status") in ("passed", "failed") or events[-1]["kind"] == "end"
                    or ("run" not in components and "/decomposer" in lane["who"] and components.get("decomposer", {}).get("status") in ("passed", "failed")),
            "call": call["time"] if call else None, "waiting": call["time"] if call and not streamed else None,
            "streaming": streamed[-1] if streamed else None, "components": [{"node": k} | v for k, v in components.items()],
            "events": events[-EVENTS:], "tokens": sum(e.get("tokens") or 0 for e in calls if e.get("status") == "answered")}


def stop(body: dict) -> dict:
    """Stop a running job (or the bench started from the page: body["bench"])."""
    if body.get("bench"):
        return stop_group(BENCHES / "pid")
    folder = JOBS / str(body.get("id", ""))
    if not re.fullmatch(r"[\w-]+", str(body.get("id", ""))) or not folder.is_dir():
        raise ValueError("no such job")
    return stop_group(folder / "pid")


def stop_group(pid_file: Path) -> dict:
    """Kill the process group whose leader's pid is in the file."""
    try:
        os.killpg(int(pid_file.read_text()), signal.SIGTERM)
    except (OSError, ValueError) as e:
        return {"stopped": False, "error": str(e)}
    return {"stopped": True}


# ---------------------------------------------------------------- a job, in its own process


def execute(folder: Path) -> None:
    """Run the job of folder: the subtasks written again on a copy of the run, the new program scored on every
    instance of the problem; result.json."""
    import logging
    from dotenv import load_dotenv
    from run import env_file, setup_logging
    setup_logging(folder / "log.txt", threads=False)
    progress.to_file(folder / "progress.jsonl")
    load_dotenv(env_file())
    spec = json.loads((folder / "job.json").read_text(encoding="utf-8"))
    try:
        result = performed(spec)
    except Exception as e:  # noqa: BLE001 - the page shows why a job failed
        logging.exception("job failed")
        result = {"error": f"{type(e).__name__}: {e}"}
    (folder / "result.json").write_text(json.dumps(result, indent=2, default=str), encoding="utf-8")
    progress.step("end", result.get("error") or f"{result.get('correct')}/{result.get('total')} instances correct (the run: {result.get('before')})")


def performed(spec: dict) -> dict:
    """What a job did: the subtasks rewritten, the program, its scores and those of the run before."""
    import logging
    import bench
    key = spec["run"]
    decomposition = decomposition_of(read_result(key))
    problem = bench.load_problem(PROBLEMS / key["problem"])
    decomposition.examples = list(problem["test_examples"])
    llm = make_llm(spec["params"]) if spec["kind"] != "manual" else None
    chosen = rewritten(decomposition, spec)
    for s in chosen:
        progress.step("component", f"{s.id} {s.goal}", node=s.id, status="pending")
    progress.step("component", "Score on every instance", node="score", status="pending")
    for s in chosen:
        logging.info("%s: %s%s", s.id, spec["kind"], " (specific to the problem)" if spec["specific"] else "")
        progress.step("component", f"{s.id} {s.goal}", node=s.id, status="running")
        write_again(decomposition, s, spec, llm, problem["text"])
        progress.step("component", f"{s.id} {s.goal}", node=s.id, status="passed" if s.ok else "failed")
        logging.info("%s: %s, test %s, %d attempts", s.id, "ok" if s.ok else "FAILED: " + "; ".join(s.errors), s.test_result, s.attempts)
    progress.step("component", "Score on every instance", node="score", status="running")
    found = scored(decomposition, problem, key, chosen, llm)
    progress.step("component", "Score on every instance", node="score", status="passed" if found["total"] and found["correct"] == found["total"] else "failed")
    return found


def rewritten(decomposition: Decomposition, spec: dict) -> list[Subtask]:
    """The subtasks a job writes again: one, or every one (specific_all, reuses made into subtasks of their own)."""
    if spec["kind"] == "specific_all":
        for s in [s for s in decomposition.subtasks if not s.reuse]:
            detach(decomposition, s)
        return list(decomposition.subtasks)
    chosen = subtask_of(decomposition, spec["subtask"])
    detach(decomposition, chosen)
    return [chosen]


def detach(decomposition: Decomposition, original: Subtask) -> None:
    """The subtasks that reuse the template of original keep it: each gets the template under its own name, so that
    original can change (or be made specific) without changing them."""
    for s in decomposition.subtasks:
        if s.reuse == original.id:
            s.made = original.made.replace(f'"tiger/{original.id}"', f'"tiger/{s.id}"')
            s.reuse = ""


def write_again(decomposition: Decomposition, s: Subtask, spec: dict, llm, problem_text: str) -> None:
    """One subtask written again: its fields changed, made specific to the problem, then the writer (or the code
    of the page, manual), with the checks, its test and, when asked, the grounding on the largest instance."""
    from core import agent
    from core.pipeline import size_check, tools_of
    for name, value in spec["fields"].items():
        setattr(s, name, value)
    mapping = agent.specialize(s) if spec["specific"] else {}
    s.exchanges, s.errors, s.templates = [], [], []
    if spec["kind"] == "manual":
        s.source = "manual"
        agent.take(s, spec["code"], None)
        agent.checks(s)
        return
    s.source = "debug-specific" if spec["specific"] else "debug-custom"
    size = size_check(decomposition) if spec["params"].get("sized") else None
    task = agent.specific_task(s, problem_text, mapping) if spec["specific"] else agent.message(s)
    agent.write(llm.ask, s, task, int(spec["params"]["attempts"]), None,
                tools_of(llm, False), False, [], size)


def make_llm(params: dict):
    """The LLM of a job: the endpoint and the settings of the page (cache off unless asked: a call asked again
    would get the same answer)."""
    from core.llm import LLM
    llm = LLM.from_env()
    base, key = ENDPOINTS.get(params.get("endpoint"), ENDPOINTS[DEFAULTS["endpoint"]])
    llm.provider, llm.base_url, llm.api_key = "ollama", base, os.getenv(key, "ollama") if key else "ollama"
    llm.model, llm.think = params["model"], str(params["think"])
    llm.temperature, llm.seed, llm.num_ctx = float(params["temperature"]), int(params["seed"]), int(params["num_ctx"])
    llm.timeout, llm.cache = 3600.0, "cache/llm.sqlite" if params.get("cache") else "off"
    return llm


def scored(decomposition: Decomposition, problem: dict, key: dict, chosen: list[Subtask], llm) -> dict:
    """The result of a job: the subtasks rewritten, the program and its score on every instance, with the score of the run."""
    import bench
    record = record_of(key) or {}
    try:
        program = assemble(decomposition)
    except AssemblyError as e:
        program, scores = "", {}
        error = str(e)
    else:
        scores, error = bench.score(program, problem), ""
    return {"decomposition": asdict(decomposition), "rewritten": [s.id for s in chosen], "program": program,
            "program_templates": program_of(decomposition), "scores": scores, "error": error,
            "correct": sum(s["correct"] for s in scores.values()), "total": len(scores),
            "before": record.get("correct"), "before_scores": record.get("instances", {}),
            "llm": {"calls": llm.calls, "tokens": llm.tokens} if llm else {}}


# ---------------------------------------------------------------- benchmark problems and bench.py


def problems(_: dict) -> list[dict]:
    """The benchmark problems: name, how they are scored, their instances, and their scores in every benchmark."""
    history = scores_by_problem()
    return [{"name": f.name, "score": meta_of(f).get("score", "") or "reference", "output": meta_of(f).get("output", []),
             "instances": instance_names(f.name), "checker": (f / "check.py").exists() or (f / "checker.py").exists(),
             "history": history.get(f.name, [])} for f in sorted(p for p in PROBLEMS.iterdir() if p.is_dir())]


def meta_of(folder: Path) -> dict:
    """meta.yaml of a problem."""
    return yaml.safe_load((folder / "meta.yaml").read_text()) or {}


def scores_by_problem() -> dict[str, list[dict]]:
    """For each problem, every run of every benchmark: folder, run, config, version, correct/total."""
    found: dict[str, list[dict]] = {}
    for file in sorted(BENCH.glob("*/runs.jsonl"), reverse=True):
        for r in map(json.loads, filter(str.strip, file.read_text(encoding="utf-8").splitlines())):
            found.setdefault(r["problem"], []).append({"folder": file.parent.name, "run": r["run"], "config": r["config"],
                                                       "version": r.get("version"), "model": r.get("model"),
                                                       "correct": r.get("correct"), "total": r.get("total")})
    return found


def problem_view(given: dict) -> dict:
    """One problem: its text, meta.yaml, the facts of its instances (cut) and its scores in every benchmark."""
    name = given.get("name", "")
    folder = PROBLEMS / name
    if not WORD.fullmatch(name) or not folder.is_dir():
        raise ValueError("no such problem")
    return {"name": name, "text": text(folder / "problem.md"), "meta": meta_of(folder),
            "instances": {n: text(folder / "instances" / f"{n}.lp")[:4000] for n in instance_names(name)},
            "history": scores_by_problem().get(name, [])}


def start_bench(body: dict) -> dict:
    """Start bench.py on the problems and configurations asked, with the LLM of the page; refused while a benchmark
    runs on the same server (never two on one Ollama server)."""
    params = DEFAULTS | (body.get("params") or {})
    server = ENDPOINTS.get(params.get("endpoint"), ENDPOINTS[DEFAULTS["endpoint"]])[0]
    if busy := [b for b in running_benches() if server in b["servers"]]:
        raise ValueError(f"a benchmark already runs on {params.get('endpoint')} ({busy[0]['folder']}): never two on one Ollama server")
    chosen, configs = body.get("problems") or [], body.get("configs") or ["template"]
    if not chosen or not all(WORD.fullmatch(p) and (PROBLEMS / p).is_dir() for p in chosen) or not all(WORD.fullmatch(c) for c in configs):
        raise ValueError("choose the problems and the configurations")
    BENCHES.mkdir(parents=True, exist_ok=True)
    log = BENCHES / f"{time.strftime('%Y%m%d-%H%M%S')}.out"
    args = ["-p", ",".join(chosen), "-c", ",".join(configs), "-n", str(int(body.get("runs") or 1)), "--attempts", str(int(params["attempts"]))]
    process = subprocess.Popen([sys.executable, "bench.py", *args], cwd=ROOT, env=os.environ | bench_env(params),
                               stdout=log.open("w"), stderr=subprocess.STDOUT, start_new_session=True)
    (BENCHES / "pid").write_text(str(process.pid))
    threading.Thread(target=process.wait, daemon=True).start()
    return {"started": True, "log": log.name, "command": "python bench.py " + " ".join(args)}


def bench_env(params: dict) -> dict:
    """The environment of bench.py: the LLM of the page (the native Ollama API: bench.py --endpoint uses the OpenAI one)."""
    base, key = ENDPOINTS.get(params.get("endpoint"), ENDPOINTS[DEFAULTS["endpoint"]])
    return {"PROVIDER": "ollama", "PROVIDER_BASE_URL": base, "PROVIDER_API_KEY": os.getenv(key, "ollama") if key else "ollama",
            "MODEL_NAME": str(params["model"]), "THINK": str(params["think"]), "NUM_CTX": str(params["num_ctx"]),
            "TEMPERATURE": str(params["temperature"]), "SEED": str(params["seed"]), "LLM_TIMEOUT": "3600"}


def bench_running() -> bool:
    """Whether a python process runs a bench*.py script on this machine (a screen session or a shell whose command
    line only mentions it, after the benchmark ended, does not count)."""
    for cmdline in Path("/proc").glob("[0-9]*/cmdline"):
        try:
            argv = cmdline.read_bytes().split(b"\0")
        except OSError:
            continue
        if b"python" in argv[0] and any(re.fullmatch(rb"(.*/)?bench\w*\.py", a) for a in argv[1:3]):
            return True
    return False


def running_benches() -> list[dict]:
    """The bench*.py processes running on this machine: pid, the benchmark folder they write (the bench.log they hold
    open), the Ollama servers they use (--base-url, else PROVIDER_BASE_URL), the frameworks (-c) and the problems (-p)."""
    found = []
    for cmdline in Path("/proc").glob("[0-9]*/cmdline"):
        try:
            argv = [a.decode() for a in cmdline.read_bytes().split(b"\0") if a]
            if not argv or "python" not in argv[0] or not any(re.fullmatch(r"(.*/)?bench\w*\.py", a) for a in argv[1:3]):
                continue
            proc = cmdline.parent
            folders = [Path(os.readlink(fd)).parent.name for fd in (proc / "fd").iterdir()
                       if os.readlink(fd).endswith("/bench.log") and Path(os.readlink(fd)).parent.parent == BENCH]
            environ = dict(e.split("=", 1) for e in (proc / "environ").read_bytes().decode(errors="replace").split("\0") if "=" in e)
        except OSError:
            continue
        option = lambda name: [argv[i + 1] for i, a in enumerate(argv[:-1]) if a == name]
        servers = option("--base-url") or [environ.get("PROVIDER_BASE_URL", "")]
        found.append({"pid": int(proc.name), "folder": folders[0] if folders else "", "servers": servers, "model": environ.get("MODEL_NAME", ""),
                      "endpoints": [next((n for n, (u, _) in ENDPOINTS.items() if u == s), s) for s in servers],
                      "configs": ",".join(option("-c") or option("--configs")).split(",") if option("-c") or option("--configs") else [],
                      "problems": ",".join(option("-p") or option("--problems")).split(",") if option("-p") or option("--problems") else []})
    return sorted(found, key=lambda b: b["folder"])


def bench_status(_: dict) -> dict:
    """Every benchmark running now (else the newest folder): its folder, servers, frameworks, what each of its runs
    does (lanes), its finished runs and the end of its log; and the log of the last bench.py started from the page."""
    running = running_benches()
    newest = max((f.name for f in BENCH.iterdir() if f.is_dir() and re.fullmatch(r"\d{8}-\d{6}", f.name)), default="")
    shown = running or ([{"pid": 0, "folder": newest, "servers": [], "endpoints": [], "configs": [], "problems": []}] if newest else [])
    started = max(BENCHES.glob("*.out"), default=None) if BENCHES.exists() else None
    lines = lambda f, n: "\n".join(text(f).splitlines()[-n:]) if f else ""
    launched = text(BENCHES / "pid").strip() if BENCHES.exists() else ""
    return {"running": bool(running), "now": time.time(), "benches": [one_bench(b, bool(running)) for b in shown if b["folder"]],
            "launched": int(launched) if launched.isdigit() else 0,
            "started": started.name if started else "", "started_log": lines(started, 30)}


def one_bench(b: dict, running: bool) -> dict:
    """A benchmark for the page: what bench_status gives of it."""
    folder = BENCH / b["folder"]
    found = [json.loads(line) for line in filter(str.strip, text(folder / "runs.jsonl").splitlines())]
    configs = b["configs"] or sorted({r["config"] for r in found})
    return b | {"running": running, "configs": configs, "log": "\n".join(text(folder / "bench.log").splitlines()[-60:]),
                "lanes": activity(folder / "progress.jsonl"),
                "runs": [{k: r.get(k) for k in ("problem", "run", "config", "correct", "total", "hidden_correct", "hidden_total", "outcome", "seconds")} for r in found]}


# ---------------------------------------------------------------- benchmarks compared

SERVER_DEFAULT_CTX = 262144  # the context Ollama 0.40.11 gives qwen3.8:27b when a request sets none (num_ctx 0 in
# runs.jsonl: the baseline until v49): the model's maximum, measured on laia-1 and laia-3 on 2026-12-01


def bench_groups() -> dict[str, dict]:
    """The runs of every benchmark grouped by configuration, version and context size, oldest first. A group spans the
    folders that ran it (a rerun of some problems in a later folder joins it); for each problem it keeps the runs of
    the newest folder that ran it (a rerun replaces a crash)."""
    groups: dict[str, dict] = {}
    for file in sorted(BENCH.glob("*/runs.jsonl")):
        folder = file.parent.name
        for r in read_runs(file):
            ctx = r.get("num_ctx") or SERVER_DEFAULT_CTX
            key = f'{r["config"]}:v{r.get("version")}:{ctx}' + (f':{r["label"]}' if r.get("label") else "")
            group = groups.setdefault(key, {"id": key, "config": r["config"], "version": r.get("version"), "num_ctx": ctx,
                                            "default_ctx": not r.get("num_ctx"), "label": r.get("label", ""), "folders": [], "runs": {}})
            group["folders"] += [] if folder in group["folders"] else [folder]
            runs = group["runs"].setdefault(r["problem"], [])
            if runs and runs[0]["folder"] != folder:
                runs.clear()
            runs.append(r | {"folder": folder})
    return groups | latest_groups(groups)


def latest_groups(groups: dict[str, dict]) -> dict[str, dict]:
    """For each configuration and context, the group "<config>:latest:<context>": for every problem the runs of its
    newest version (the problems a version did not run again keep those of the version before); only when it joins
    several versions."""
    found = {}
    for g in sorted(groups.values(), key=lambda g: (g["version"] or 0, g["folders"][-1])):
        if g.get("label"):
            continue  # a labelled benchmark (another server setting) stays apart
        key = f'{g["config"]}:latest:{g["num_ctx"]}'
        latest = found.setdefault(key, {"id": key, "config": g["config"], "version": "latest", "num_ctx": g["num_ctx"],
                                        "default_ctx": g["default_ctx"], "folders": [], "runs": {}, "versions": {}})
        latest["folders"] += [f for f in g["folders"] if f not in latest["folders"]]
        latest["runs"] |= g["runs"]
        latest["versions"] |= {problem: g["version"] for problem in g["runs"]}
    for g in found.values():
        counted = sorted({v for v in g["versions"].values()}, reverse=True)
        g["label"] = "ultima versione per problema: " + ", ".join(f"v{v} su {sum(x == v for x in g['versions'].values())}" for v in counted)
    return {k: g for k, g in found.items() if len(set(g["versions"].values())) > 1}


def read_runs(file: Path) -> list[dict]:
    """The rows of a runs.jsonl."""
    return [json.loads(line) for line in file.read_text(encoding="utf-8").splitlines() if line.strip()]


def compare(given: dict) -> dict:
    """Groups of runs (bench_groups) side by side, problem by problem, on all the instances and on those that no run of
    the chosen groups saw. cols: the ids of the groups, comma separated (default: the two newest tigerASP template
    groups and every baseline_clingo group)."""
    groups = bench_groups()
    newest = sorted(groups.values(), key=lambda g: (g["version"] if isinstance(g["version"], int) else 10**6, g["folders"][-1]), reverse=True)
    newest = [g for g in newest if g["version"] != "latest"]
    complete = lambda g: len(g["runs"]) >= max((len(x["runs"]) for x in groups.values() if x["config"] == g["config"]), default=0)
    default = [g["id"] for g in groups.values() if g["config"] == "template" and g["version"] == "latest"][:1] \
        + [g["id"] for g in newest if g["config"] == "template" and complete(g)][:1] \
        + [g["id"] for g in newest if g["config"] == "baseline_clingo"]  # the newest complete tigerASP version, every baseline
    cols = [c for c in (given.get("cols") or "").split(",") if c in groups] or default
    problems = sorted({p for c in cols for p in groups[c]["runs"]})
    rows = [compared(p, [groups[c]["runs"].get(p, []) for c in cols]) for p in problems]
    return {"options": [summary_of_group(g) for g in sorted(groups.values(), key=lambda g: (g["version"] if isinstance(g["version"], int) else 10**6,
                                                                                        g["folders"][-1]), reverse=True)],
            "cols": cols, "rows": rows, "versions": {c: groups[c].get("versions", {}) for c in cols}}


def summary_of_group(group: dict) -> dict:
    """A group as the page lists it: what it is, its folders, its problems and its score."""
    runs = [r for found in group["runs"].values() for r in found]
    return {k: group[k] for k in ("id", "config", "version", "num_ctx", "default_ctx", "folders")} | {"label": group.get("label", ""), "name": group.get("label", "") if group.get("version") != "latest" else "",
        "problems": len(group["runs"]), "correct": sum(r.get("correct") or 0 for r in runs), "total": sum(r.get("total") or 0 for r in runs)}


def correct_by_instance(run: dict) -> dict[str, bool]:
    """Whether each instance of a run is correct (runs.jsonl keeps them as the text of a dict)."""
    given = run.get("instances") or {}
    given = ast.literal_eval(given) if isinstance(given, str) else given
    return {name: bool(x.get("correct")) for name, x in given.items()}


def compared(problem: str, sides: list[list[dict]]) -> dict:
    """One problem in every chosen group; hidden: its instances that no run of any of them saw."""
    every = [r for runs in sides for r in runs]
    seen = {n for r in every for n in r.get("seen", [])}
    hidden = {n for r in every for n in correct_by_instance(r)} - seen
    def side(runs):
        return {"outcome": ", ".join(r["outcome"] for r in runs), "seconds": round(sum(r.get("seconds") or 0 for r in runs)),
                "correct": sum(r.get("correct") or 0 for r in runs), "total": sum(r.get("total") or 0 for r in runs),
                "hidden_correct": sum(ok for r in runs for n, ok in correct_by_instance(r).items() if n in hidden),
                "hidden_total": len(hidden) * len(runs), "calls": sum(r.get("llm_calls") or 0 for r in runs), "folder": runs[0]["folder"],
                "run": runs[0].get("run", 1), "tokens": sum((r.get("tokens") or 0) + (r.get("decomposer") or {}).get("tokens", 0) for r in runs),
                "cached": sum(r.get("cached_calls") or 0 for r in runs), "error": "; ".join(r["error"] for r in runs if r.get("error"))} if runs else None
    return {"problem": problem, "seen": sorted(seen), "sides": [side(runs) for runs in sides]}


# ---------------------------------------------------------------- how it works, and the prompts


def how(_: dict) -> list[dict]:
    """What the "Come funziona" tab lists: the description, the README, then every prompt (tigerASP's, the baseline's)."""
    docs = [{"id": "doc:how", "group": "Descrizione", "title": "Come funziona (attuale)", "kind": "md"},
            {"id": "doc:architecture", "group": "Descrizione", "title": "Architettura (diagramma)", "kind": "svg"},
            {"id": "doc:pipeline", "group": "Descrizione", "title": "The pipeline, step by step (English)", "kind": "md"},
            {"id": "doc:readme", "group": "Descrizione", "title": "README (dettagli, in inglese)", "kind": "md"}]
    ours = [{"id": f"prompt:{f.relative_to(PROMPTS)}", "group": "Prompt di tigerASP (core/prompts)",
             "title": str(f.relative_to(PROMPTS)), "kind": "prompt", "chars": len(text(f))}
            for f in sorted(PROMPTS.rglob("*.md"), key=lambda f: (f.parent != PROMPTS, str(f.relative_to(PROMPTS))))]
    theirs = [{"id": f"baseline:{f.name}", "group": "Prompt della baseline (agentic-asp-solver)", "title": f.name,
               "kind": "prompt", "chars": len(text(f))} for f in baseline_prompts()]
    return docs + ours + theirs


def baseline_prompts() -> list[Path]:
    """The two system prompts of agentic-asp-solver (baseline_clingo adds core/prompts/clingo.md after the solver's)."""
    return [agentic_dir() / "prompts" / name for name in ("solver_instructions.md", "validator_instructions.md")]


def how_file(given: dict) -> dict:
    """The text of one item of how(): the file as it is on disk (a prompt is sent as it is)."""
    files = {"doc:how": HOW, "doc:readme": ROOT / "README.md", "doc:architecture": ARCHITECTURE, "doc:pipeline": ROOT / "docs" / "pipeline.md"}
    files |= {f"prompt:{f.relative_to(PROMPTS)}": f for f in PROMPTS.rglob("*.md")}
    files |= {f"baseline:{f.name}": f for f in baseline_prompts()}
    if given.get("id") not in files:
        raise ValueError(f"unknown item {given.get('id')}")
    file = files[given["id"]]
    return {"text": text(file), "path": str(file.relative_to(ROOT)) if file.is_relative_to(ROOT) else str(file),
            "modified": time.strftime("%Y-%m-%d %H:%M", time.localtime(file.stat().st_mtime)) if file.exists() else ""}


# ---------------------------------------------------------------- the studies


def studies(_: dict) -> list[dict]:
    """The studies, newest first: name, title (the first heading) and date (of the file)."""
    found = sorted(STUDIES.glob("*.md"), key=lambda f: f.stat().st_mtime, reverse=True)
    return [{"name": f.stem, "title": text(f).partition("\n")[0].lstrip("# ") or f.stem,
             "date": time.strftime("%Y-%m-%d", time.localtime(f.stat().st_mtime))} for f in found]


def study(given: dict) -> dict:
    """The markdown of one study."""
    if given.get("name") not in {f.stem for f in STUDIES.glob("*.md")}:
        raise ValueError(f"unknown study {given.get('name')}")
    return {"text": text(STUDIES / f"{given['name']}.md")}


# ---------------------------------------------------------------- the web server

PAGE = ROOT / "debugger.html"
VIEWER = ROOT / "viewer.html"  # a file of a run: JSON as a tree, ASP highlighted
API = "/api/debug/"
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
    """The page, its JSON API and the files of each run, all behind the token."""

    def do_GET(self):
        path = unquote(urlparse(self.path).path)
        if path == "/login":
            return self.send(200, LOGIN.replace("{error}", ""))
        if path == "/logout":
            return self.send(303, "", headers={"Location": "/login", "Set-Cookie": f"{COOKIE}=; Path=/; Max-Age=0"})
        if not self.logged_in():
            return self.send(401, '{"error": "login required"}', "application/json") if path.startswith("/api/") \
                else self.send(303, "", headers={"Location": "/login"})
        if path in ("/", "/debug"):
            return self.send(200, PAGE.read_bytes())
        if path.startswith(API):
            code, found = get(path.removeprefix(API), parse_qs(urlparse(self.path).query))
            return self.send(code, json.dumps(found), "application/json")
        if path.startswith("/files/"):
            return self.file(path)
        if path.startswith("/view/"):  # a file of a run, readable: viewer.html reads /files/<path>
            return self.send(200, VIEWER.read_bytes())
        if path == "/architecture.svg":
            return self.send(200, ARCHITECTURE.read_bytes(), "image/svg+xml")
        return self.send(404, "not found", "text/plain")

    def file(self, path: str):
        """A file of a run, as text (only inside results/bench)."""
        file = (BENCH / path.removeprefix("/files/")).resolve()
        if not file.is_relative_to(BENCH.resolve()) or not file.is_file():
            return self.send(404, "not found", "text/plain")
        return self.send(200, file.read_bytes(), "text/plain; charset=utf-8")

    def do_POST(self):
        path = urlparse(self.path).path
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        if path == "/login":
            given = (parse_qs(body.decode()).get("token") or [""])[0]
            if not hmac.compare_digest(given.encode(), TOKEN.encode()):
                return self.send(401, LOGIN.replace("{error}", "<p>Wrong token</p>"))
            return self.send(303, "", headers={"Location": "/", "Set-Cookie": f"{COOKIE}={given}; HttpOnly; SameSite=Lax; Path=/; Max-Age=2592000"})
        if path.startswith(API) and self.logged_in():
            code, found = post(path.removeprefix(API), json.loads(body or b"{}"))
            return self.send(code, json.dumps(found), "application/json")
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
    """Entry point: serve the page, or (--job) run the job of a folder."""
    global TOKEN
    args = parser_with(__doc__, [(("--host",), {"default": "0.0.0.0", "help": "bind address (default: 0.0.0.0)"}),
                                 (("--port",), {"type": int, "default": 8502, "help": "port (default: 8502)"}),
                                 (("--job",), {"help": "run the job of this folder (started by the page)"})]).parse_args()
    if args.job:
        return execute(Path(args.job).resolve())
    load_dotenv(env_file())
    TOKEN = os.getenv("WEB_TOKEN") or secrets.token_urlsafe(24)
    print(f"tigerASP: http://{args.host}:{args.port}\nLogin token: {TOKEN}", flush=True)
    ThreadingHTTPServer((args.host, args.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
