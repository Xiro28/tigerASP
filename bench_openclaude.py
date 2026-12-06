"""OpenClaude (an agentic coding CLI) on the benchmark problems, with the same LLM as tigerASP, scored as bench.py.

For each problem the agent works in a folder of its own outside the project (problem.md, example.lp: the example
instance, no expected output), with an empty HOME, only the tools Bash, Read, Write, Edit, Glob, Grep (no web) and
core/prompts/clingo.md after its system prompt (as baseline_clingo). It writes program.lp; its whole conversation is kept
(stream-json) to check afterwards that it never read files of the benchmark.

    python bench_openclaude.py [-p centered_door,hot_pots]

Environment: OPENCLAUDE (the openclaude binary), NODE_BIN (folder of Node >= 22), MODEL_NAME, PROVIDER_BASE_URL.
"""

import argparse
import json
import os
import signal
import subprocess
import time
from pathlib import Path

from bench import load_problems, score

ROOT = Path(__file__).resolve().parent
TIMEOUT = 7200  # seconds for one problem, as the baseline
TOOLS = "Bash,Read,Write,Edit,Glob,Grep"
TASK = """Solve the problem in problem.md with an Answer Set Programming encoding for clingo.
example.lp has the facts of an example instance of the problem (its input predicates).
Write the encoding (rules only, never the facts of an instance) to program.lp, with #show for the output predicates
the problem asks for. Test it with: python -m clingo program.lp example.lp
It must be correct on every instance the problem allows and fast on the largest ones. Work only in this folder.
When program.lp is final, stop."""


def run(name: str, problem: dict, out: Path) -> dict:
    """The agent on one problem: its program, the time it took and its score on the hidden instances."""
    work, home = out / name / "work", out / name / "home"
    work.mkdir(parents=True), home.mkdir(parents=True)
    (work / "problem.md").write_text(problem["text"], encoding="utf-8")
    (work / "example.lp").write_text(problem["example"], encoding="utf-8")
    start = time.time()
    with open(out / name / "conversation.jsonl", "w", encoding="utf-8") as log:
        agent = subprocess.Popen([os.environ.get("OPENCLAUDE", str(ROOT.parent / "tools/openclaude/node_modules/.bin/openclaude")),
                                  "-p", TASK, "--tools", TOOLS, "--dangerously-skip-permissions", "--no-session-persistence",
                                  "--append-system-prompt", (ROOT / "core" / "prompts" / "clingo.md").read_text(encoding="utf-8"),
                                  "--output-format", "stream-json", "--verbose"],
                                 cwd=work, env=environment(home), stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        try:
            agent.wait(timeout=TIMEOUT)
        except subprocess.TimeoutExpired:  # the time is over
            pass
        try:  # stop every process the agent started: one left behind kept asking the LLM for hours
            os.killpg(agent.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        agent.wait()
    program = (work / "program.lp").read_text(encoding="utf-8") if (work / "program.lp").exists() else ""
    scores = score(program, problem)
    return {"problem": name, "seconds": round(time.time() - start), "program": bool(program),
            "correct": sum(s["correct"] for s in scores.values()), "scored": len(scores),
            "instances": {k: f"{v['got']}/{v['expected']}{' ✔' if v['correct'] else ''}" for k, v in scores.items()}}


def environment(home: Path) -> dict:
    """OpenClaude on the Ollama server of tigerASP, with an empty HOME and no telemetry; python is the one with clingo."""
    path = f"{os.environ.get('NODE_BIN', str(ROOT.parent / 'tools/node-v22.23.5-linux-x64/bin'))}:{ROOT.parent / 'agentic-asp-solver/.venv/bin'}:{os.environ['PATH']}"
    base = os.environ.get("PROVIDER_BASE_URL", "http://127.0.0.1:11432").rstrip("/")
    return {"PATH": path, "HOME": str(home), "CLAUDE_CODE_USE_OPENAI": "1", "OPENAI_BASE_URL": f"{base}/v1",
            "OPENAI_MODEL": os.environ.get("MODEL_NAME", "qwen3.8:27b"), "OPENCLAUDE_OLLAMA_NUM_CTX": "131072",
            "API_TIMEOUT_MS": "3600000", "DISABLE_TELEMETRY": "1", "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1", "LANG": "C.UTF-8"}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("-p", "--problems", help="comma-separated problems (default: all)")
    args = parser.parse_args()
    problems = load_problems()
    names = args.problems.split(",") if args.problems else list(problems)
    out = Path(os.environ.get("OPENCLAUDE_OUT", "/tmp/openclaude_bench")) / time.strftime("%Y%m%d-%H%M%S")
    results = []
    for name in names:
        results.append(run(name, problems[name], out))
        print(json.dumps(results[-1], ensure_ascii=False), flush=True)
    (out / "results.json").write_text(json.dumps(results, indent=1, ensure_ascii=False), encoding="utf-8")
    total = sum(r["correct"] for r in results)
    print(f"total {total}/{sum(r['scored'] for r in results)}; output in {out}", flush=True)


if __name__ == "__main__":
    main()
