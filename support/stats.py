"""The statistics of a benchmark run: from the LLM usage, tokens read and generated, the largest prompt against the
context window, the seconds of each step, cut and empty answers; from the folder, the encodings, the failed attempts and
the portions decomposed because their grounding took too long."""

from pathlib import Path

import httpx

STEPS = ("ANALYZE", "PLAN", "WRITE", "FIX", "DEBUG", "GROUND", "DECOMPOSE")  # the order of the table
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
            "steps": grouped(usage, lambda u: u.get("state", "-")),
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


def counted(names) -> dict:
    found: dict[str, int] = {}
    for n in names:
        found[n] = found.get(n, 0) + 1
    return found


def done(folder) -> dict:
    """What the agent did: its encodings, its failed attempts, the portions it decomposed and the encodings DECOMPOSE
    wrote (and how many of them ground in time)."""
    infos = [folder.encoding_info(k) | {"k": k} for k in folder.encodings()]
    decomposed = [i["k"] for i in infos if i.get("state") == "DECOMPOSE"]
    in_time = [k for k in decomposed if (run := folder.run(k)) and run.get("status") != "error" and
               not any("the grounding takes more than" in e for i in run.get("instances", {}).values() for e in i.get("errors", []))]
    return {"encodings": len(infos), "attempts": len(folder.failures()), "portions": len(folder.portions()),
            "decompose_encodings": len(decomposed), "decompose_in_time": len(in_time)}


def history(path: Path) -> list[str]:
    file = path / "history.jsonl"
    return [line for line in file.read_text(encoding="utf-8").splitlines() if line.strip()] if file.exists() else []


# ---------------------------------------------------------------- the tables of summary.md


def tables(records: list[dict]) -> list[str]:
    """The statistics of the runs of the agent: one row per run, the steps and the pieces of code in all."""
    rows = [r for r in records if r["config"] == "agent" and r.get("stats")]
    if not rows:
        return []
    return ["", "## Statistics", ""] + decisions(rows) + per_run(rows) + per_group(rows, "steps", "step", STEPS) + tools(rows)


def decisions(rows: list[dict]) -> list[str]:
    s = [r["stats"] for r in rows]
    return [f"- runs: {len(s)}; portions decomposed (grounding too long): {sum(x.get('portions', 0) for x in s)}, in "
            f"{sum(x.get('decompose_encodings', 0) for x in s)} encodings written by DECOMPOSE, "
            f"{sum(x.get('decompose_in_time', 0) for x in s)} of them grounding in time",
            f"- LLM answers cut (MAX_TOKENS when set, or the server): {sum(x['cut'] for x in s)}, empty: {sum(x['empty'] for x in s)}, timeouts: "
            f"{sum(x['timeouts'] for x in s)}, tool calls the server could not read: {sum(x['rejected'] for x in s)}",
            "- read: the tokens of the prompts (each call sends the whole conversation again); generated: reasoning included; "
            "context: the largest prompt of a call, and its share of the window of the model", ""]


def per_run(rows: list[dict]) -> list[str]:
    lines = ["| problem | run | encodings | attempts | portions | by DECOMPOSE (in time) | LLM calls | with reasoning | read | "
             "generated | mean prompt | largest prompt | of the window | calls over half | cut | empty |",
             "|---" * 16 + "|"]
    for r in rows:
        s = r["stats"]
        share = f"{s['max_window']:.0%}" if s["max_window"] is not None else "?"
        lines.append(f"| {r['problem']} | {r['run']} | {s.get('encodings', '-')} | {s.get('attempts', '-')} | {s.get('portions', 0)} | "
                     f"{s.get('decompose_encodings', 0)} ({s.get('decompose_in_time', 0)}) | {r['llm_calls']} | "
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
