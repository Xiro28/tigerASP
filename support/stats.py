"""The statistics of a run of the agent (bench.py): what it cost and what it did.

From the usage of the LLM (core/llm.py: a record per call, tagged with the piece of code and the step, and per tool and
run the agent timed): the tokens read (the prompt, the whole conversation sent again at every call) and generated
(reasoning included), the pressure on the context window (the largest prompt of a call, against the window of the
model), the seconds of each step (its calls, its tools, the runs of its code), the answers cut by MAX_TOKENS and the
empty ones. From the folder of the run: whether the vote after the plan wrote the encoding directly or decomposed, after
how many failed direct attempts it decomposed, and how often the subtasks were done again (a subtask implemented again
after the failure of a final encoding was put on it, its conversations, its failed attempts, the tests checked again).
"""

import json
import re
from pathlib import Path

import httpx

STEPS = ("ANALYZE", "PLAN", "VOTE", "WRITE", "FIX", "DEBUG", "GROUND", "DECOMPOSE", "TESTS", "DECIDE")  # the order of the table
_windows: dict[tuple, int] = {}  # (server, model) -> its context window


def window(llm) -> int:
    """The context window of the calls: NUM_CTX, else the model's maximum as the Ollama server says it (Ollama uses
    it with NUM_CTX=0); 0 when unknown."""
    if llm.num_ctx:
        return llm.num_ctx
    key = (llm.base_url, llm.model)
    if key not in _windows and llm.provider == "ollama":
        try:
            info = httpx.post(llm._url("/api/show", "/api/show"), json={"model": llm.model}, headers=llm._headers(), timeout=30).json()
            _windows[key] = next((int(v) for k, v in info.get("model_info", {}).items() if k.endswith("context_length")), 0)
        except (httpx.HTTPError, ValueError):
            return 0
    return _windows.get(key, 0)


def run_stats(folder, usage: list[dict], context: int) -> dict:
    """The statistics of a run: its usage (cost) and its folder (what the agent did)."""
    return cost(usage, context) | done(folder)


def cost(usage: list[dict], context: int) -> dict:
    """Tokens, context pressure and seconds, in all and per step and per piece of code."""
    calls = [u for u in usage if u["kind"] == "llm"]
    reads = [u.get("read", 0) for u in calls if not u.get("timeout")]
    biggest = max(reads, default=0)
    return {"window": context, "read": sum(reads), "generated": sum(u.get("generated", 0) for u in calls),
            "max_read": biggest, "mean_read": round(sum(reads) / len(reads)) if reads else 0,
            "max_window": round(biggest / context, 3) if context else None,
            "over_half": sum(r > context / 2 for r in reads) if context else 0,
            "reasoning_calls": sum(bool(u.get("reasoning")) for u in calls),
            "cut": sum(bool(u.get("cut")) for u in calls), "empty": sum(bool(u.get("empty")) for u in calls),
            "timeouts": sum(bool(u.get("timeout")) for u in calls), "rejected": sum(bool(u.get("rejected")) for u in calls),
            "steps": grouped(usage, lambda u: u.get("state", "-")), "pieces": grouped(usage, lambda u: piece(u.get("where", "-"))),
            "tools": counted(u.get("tool", "?") for u in usage if u["kind"] == "tool")}


def grouped(usage: list[dict], key) -> dict:
    """Per group (a step, a piece of code): its LLM calls, tokens, largest prompt, seconds of LLM, tools and runs, cut
    and empty answers."""
    found: dict[str, dict] = {}
    for u in usage:
        g = found.setdefault(key(u), {"calls": 0, "read": 0, "generated": 0, "max_read": 0, "llm_s": 0.0, "tool_s": 0.0,
                                      "run_s": 0.0, "cut": 0, "empty": 0})
        g[f"{u['kind']}_s"] = round(g.get(f"{u['kind']}_s", 0.0) + u["seconds"], 1)
        if u["kind"] == "llm":
            g["calls"] += 1
            g["read"] += u.get("read", 0)
            g["generated"] += u.get("generated", 0)
            g["max_read"] = max(g["max_read"], u.get("read", 0))
            g["cut"] += bool(u.get("cut"))
            g["empty"] += bool(u.get("empty"))
    return found


def piece(where: str) -> str:
    """The piece of code of a tag: direct, final, a subtask (S1, S2, ... as one), the decomposition, a decision."""
    return "subtask" if re.fullmatch(r"S\d+", where) else where


def counted(names) -> dict:
    found: dict[str, int] = {}
    for n in names:
        found[n] = found.get(n, 0) + 1
    return found


def done(folder) -> dict:
    """What the agent did: direct or decomposed (and when), the encodings, the plans, the subtasks and how often they
    were done again."""
    votes = [json.loads(f.read_text()) for f in sorted((folder.path / "votes").glob("vote_*.json"), key=lambda f: int(f.stem.split("_")[1]))]
    events = [json.loads(line) for line in history(folder.path)]
    first = next((v for v in votes if v.get("after") == "plan"), None)
    decomposed = folder.decomposition() is not None
    phases = [folder.encoding_info(k).get("phase") for k in folder.encodings()]
    subtask_failures = folder.failures("subtask")
    starts = counted(e.get("subtask") for e in events if e["kind"] == "subtask" and e.get("status") == "running")
    ended = {e.get("subtask"): e.get("status") for e in events if e["kind"] == "subtask" and e.get("status") in ("passed", "failed")}
    return {"start": ("direct" if first["decision"] else "decompose") if first else "-",
            "decomposed_after": len(folder.failures("direct")) if decomposed else None,
            "continue_votes": [v["decision"] for v in votes if "encoding" in v],
            "plan_votes": sum(v.get("after") == "plans" for v in votes),
            "direct_encodings": phases.count("direct"), "final_encodings": phases.count("final"),
            "direct_attempts": len(folder.failures("direct")), "final_attempts": len(folder.failures("final")),
            "subtasks_implemented": len(starts), "subtask_implementations": sum(starts.values()),
            "subtasks_again": sum(n - 1 for n in starts.values()),
            "blamed": sum(f.get("subtask") is not None for f in folder.failures("final")),
            "subtask_conversations": sum(e["kind"] == "state" and bool(re.fullmatch(r"S\d+", e.get("where", ""))) and
                                         e.get("state") in ("WRITE", "FIX", "DEBUG", "GROUND") for e in events),
            "subtask_attempts": len(subtask_failures),
            "subtasks_passed": sum(s == "passed" for s in ended.values()), "subtasks_failed": sum(s == "failed" for s in ended.values()),
            "tests_rechecked": sum(e["kind"] == "step" and "a test is said to be wrong" in e["text"] for e in events)}


def history(path: Path) -> list[str]:
    file = path / "history.jsonl"
    return [line for line in file.read_text(encoding="utf-8").splitlines() if line.strip()] if file.exists() else []


# ---------------------------------------------------------------- the tables of summary.md


def tables(records: list[dict]) -> list[str]:
    """The statistics of the runs of the agent: one row per run, the steps and the pieces of code in all."""
    rows = [r for r in records if r["config"] == "agent" and r.get("stats")]
    if not rows:
        return []
    return ["", "## Statistics", ""] + decisions(rows) + per_run(rows) + per_group(rows, "steps", "step", STEPS) + \
        per_group(rows, "pieces", "piece of code", ("direct", "decompose", "subtask", "final", "choose", "blame")) + tools(rows)


def decisions(rows: list[dict]) -> list[str]:
    s = [r["stats"] for r in rows]
    after = [x["decomposed_after"] for x in s if x["decomposed_after"]]
    return [f"- runs: {len(s)}; after the plan the vote wrote the encoding directly in {sum(x['start'] == 'direct' for x in s)}, "
            f"decomposed in {sum(x['start'] == 'decompose' for x in s)}; decomposed in all: {sum(x['decomposed_after'] is not None for x in s)} "
            f"({len(after)} after failed direct attempts: {', '.join(map(str, after)) or '-'})",
            f"- subtasks: {sum(x['subtasks_implemented'] for x in s)} implemented, {sum(x['subtasks_again'] for x in s)} times again after "
            f"the failure of a final encoding was put on them ({sum(x['blamed'] for x in s)} blamed), "
            f"{sum(x['subtask_conversations'] for x in s)} conversations on their code, {sum(x['subtask_attempts'] for x in s)} failed attempts, "
            f"{sum(x['tests_rechecked'] for x in s)} tests checked again; {sum(x['subtasks_passed'] for x in s)} passed, {sum(x['subtasks_failed'] for x in s)} failed",
            f"- LLM answers cut by MAX_TOKENS: {sum(x['cut'] for x in s)}, empty: {sum(x['empty'] for x in s)}, timeouts: "
            f"{sum(x['timeouts'] for x in s)}, tool calls the server could not read: {sum(x['rejected'] for x in s)}",
            "- read: the tokens of the prompts (each call sends the whole conversation again); generated: reasoning included; "
            "context: the largest prompt of a call, and its share of the window of the model", ""]


def per_run(rows: list[dict]) -> list[str]:
    lines = ["| problem | run | start | decomposed after | direct enc. | final enc. | subtasks | done again | subtask conv. | "
             "LLM calls | with reasoning | read | generated | mean prompt | largest prompt | of the window | calls over half | cut | empty |",
             "|---" * 19 + "|"]
    for r in rows:
        s = r["stats"]
        after = "-" if s["decomposed_after"] is None else f"{s['decomposed_after']} attempts"
        share = f"{s['max_window']:.0%}" if s["max_window"] is not None else "?"
        lines.append(f"| {r['problem']} | {r['run']} | {s['start']} | {after} | {s['direct_encodings']} | {s['final_encodings']} | "
                     f"{s['subtasks_implemented']} | {s['subtasks_again']} | {s['subtask_conversations']} | {r['llm_calls']} | "
                     f"{s['reasoning_calls']} | {s['read']} | {s['generated']} | {s['mean_read']} | {s['max_read']} | {share} | "
                     f"{s['over_half']} | {s['cut']} | {s['empty']} |")
    return lines


def per_group(rows: list[dict], field: str, name: str, order: tuple) -> list[str]:
    """One table: per step (or piece of code), summed over the runs."""
    total: dict[str, dict] = {}
    for r in rows:
        for g, v in r["stats"][field].items():
            t = total.setdefault(g, {})
            for k, n in v.items():
                t[k] = max(t.get(k, 0), n) if k == "max_read" else round(t.get(k, 0) + n, 1)
    keys = [g for g in order if g in total] + sorted(g for g in total if g not in order)
    lines = ["", f"| {name} | LLM calls | read | generated | largest prompt | seconds | of which LLM | tools | runs | cut | empty |", "|---" * 11 + "|"]
    for g in keys:
        t = total[g]
        seconds = t.get("llm_s", 0) + t.get("tool_s", 0) + t.get("run_s", 0)
        lines.append(f"| {g} | {t.get('calls', 0):.0f} | {t.get('read', 0):.0f} | {t.get('generated', 0):.0f} | {t.get('max_read', 0):.0f} | "
                     f"{seconds:.0f} | {t.get('llm_s', 0):.0f} | {t.get('tool_s', 0):.0f} | {t.get('run_s', 0):.0f} | {t.get('cut', 0):.0f} | {t.get('empty', 0):.0f} |")
    return lines


def tools(rows: list[dict]) -> list[str]:
    total: dict[str, int] = {}
    for r in rows:
        for t, n in r["stats"]["tools"].items():
            total[t] = total.get(t, 0) + n
    return ["", "- tool calls: " + (", ".join(f"{t} {n}" for t, n in sorted(total.items(), key=lambda x: -x[1])) or "none")]
