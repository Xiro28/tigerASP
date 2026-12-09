"""Baseline: agentic-asp-solver (the published main branch, unchanged) on a problem, for the benchmark.

It runs almasp.main of the clone (through baseline/baseline_main.py, which takes its program from the last get_model of
its validator instead of the last message of its solver, often prose) in AGENTIC_DIR (default ../agentic-asp-solver-main) with
the Python of AGENTIC_PYTHON (default the venv of ../agentic-asp-solver, which has its dependencies), in the folder of
the run, with the LLM of tigerASP: same model, temperature and reasoning (THINK as REASONING_LEVEL), same server
(for Ollama through OLLAMA_HOST and OLLAMA_API_KEY, since agentic-asp-solver does not pass its base_url to Ollama) and
the same context size (NUM_CTX, set by baseline/baseline_main.py on its Ollama client). The git revision of the clone is
recorded with every run (revision()). The MCP solver and MAX_ITERATIONS come from the environment (.env of agentic-asp-solver).
It gets its own system prompts (prompts/solver_instructions.md and prompts/validator_instructions.md of the clone,
as in its README); with clingo, the solver prompt is followed by core/prompts/clingo.md of tigerASP (solver.md in the
folder of the run). Its program and statistics are read from problem.json; its output goes to output.txt.
"""

import json
import os
import subprocess
from pathlib import Path

from core.llm import LLM, env

ROOT = Path(__file__).resolve().parents[1]
TIMEOUT = 7200  # seconds for one problem


def solve(problem: str, llm: LLM, folder: Path, clingo: bool = False) -> dict:
    """The result of agentic-asp-solver on a problem text (asp_code, success, iterations, statistics; {} when it
    wrote none); its files in folder. clingo: add tigerASP's clingo syntax reminder to its solver prompt."""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "problem.md").write_text(problem, encoding="utf-8")
    (folder / "solver.md").write_text(solver_prompt(clingo), encoding="utf-8")
    command = [python(), str(ROOT / "baseline" / "baseline_main.py"), "problem.md", "--export-path", ".", "--solver-prompt", "solver.md",
               "--validator-prompt", str(agentic_dir() / "prompts" / "validator_instructions.md")]
    with open(folder / "output.txt", "w", encoding="utf-8") as output:
        subprocess.run(command, cwd=folder, env=environment(llm), stdout=output, stderr=subprocess.STDOUT, timeout=TIMEOUT, check=False)
    result = folder / "problem.json"
    return json.loads(result.read_text(encoding="utf-8")) if result.exists() else {}


def solver_prompt(clingo: bool) -> str:
    """The solver prompt of agentic-asp-solver, with tigerASP's core/prompts/clingo.md after it when clingo."""
    own = (agentic_dir() / "prompts" / "solver_instructions.md").read_text(encoding="utf-8")
    return own + "\n\n" + (ROOT / "core" / "prompts" / "clingo.md").read_text(encoding="utf-8") if clingo else own


def python() -> str:
    """The Python that runs agentic-asp-solver (a relative AGENTIC_PYTHON is relative to the tigerASP folder)."""
    return str((ROOT / env("AGENTIC_PYTHON", "../agentic-asp-solver/.venv/bin/python")).absolute())


def revision() -> str:
    """The git commit of the clone of agentic-asp-solver ("" when it is not a git clone)."""
    found = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=agentic_dir(), capture_output=True, text=True, check=False)
    return found.stdout.strip()


def agentic_dir() -> Path:
    """The clone of agentic-asp-solver (a relative AGENTIC_DIR is relative to the tigerASP folder)."""
    return (ROOT / env("AGENTIC_DIR", "../agentic-asp-solver-main")).resolve()


def environment(llm: LLM) -> dict:
    """The environment of agentic-asp-solver: the clone's code first, the LLM of tigerASP."""
    given = {"PYTHONPATH": str(agentic_dir() / "src"), "MODEL_NAME": llm.model, "TEMPERATURE": str(llm.temperature),
             "REASONING_LEVEL": llm.think or "false", "LANGSMITH_TRACING": "false", "NUM_CTX": str(llm.num_ctx or "")}
    if llm.provider == "ollama":
        key = {"OLLAMA_API_KEY": llm.api_key} if llm.api_key and llm.api_key != "ollama" else {}  # read by the ollama client
        return os.environ | given | {"PROVIDER": "ollama", "OLLAMA_HOST": llm.base_url} | key
    return os.environ | given | {"PROVIDER": "openrouter", "PROVIDER_BASE_URL": llm.base_url, "PROVIDER_API_KEY": llm.api_key}
