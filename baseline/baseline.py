"""Baseline: agentic-asp-solver (main branch, unchanged) on a problem, for the benchmark.

It runs almasp.main of the clone in AGENTIC_DIR (through baseline/baseline_main.py) with the Python of AGENTIC_PYTHON,
with the LLM of tigerASP (model, temperature, THINK as REASONING_LEVEL, server through OLLAMA_HOST and OLLAMA_API_KEY,
NUM_CTX), its own system prompts (with clingo: core/prompts/clingo.md after the solver's), and records the clone's
revision. Its program and statistics come from problem.json, its output goes to output.txt."""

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
