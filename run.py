"""python run.py PROBLEM.md [--mcp] [--progress FILE]: run the pipeline on one problem (always with the templates
of the library, found by the decomposer with search_templates).

The output of every role goes to results/<problem>/ (see core/pipeline.py).
"""

import argparse
import json
import logging
import time
import os
from pathlib import Path

from dotenv import load_dotenv

from core.llm import LLM
from core.pipeline import ROOT, save, solve

COMMON_OPTIONS = [  # shared with bench.py
    (("--model",), {"help": "model name, overrides MODEL_NAME"}),
    (("--env",), {"type": Path, "help": "settings file (default: tigerASP/.env, else agentic-asp-solver/.env)"}),
    (("--mcp",), {"action": "store_true", "help": "the writers also run their code with the MCP solver (always: with run_code)"}),
    (("--no-stream",), {"action": "store_true", "help": "Ollama answers in one piece (no streaming, no progress events while it comes; LLM_STREAM=0)"}),
]
OPTIONS = [
    (("problem",), {"type": Path, "help": "problem text (markdown)"}),
    (("--out",), {"type": Path, "default": ROOT / "results", "help": "results folder (default: results/)"}),
    (("--example",), {"type": Path, "nargs": "+", "default": [], "help": "facts of instances (FILE.lp; its expected output in FILE.expected, if any) on which the code is run"}),
    (("--progress",), {"type": Path, "help": "append every step of the pipeline (node, label, status, output) to this file, one json per line"}),
] + COMMON_OPTIONS


def env_file() -> Path | None:
    """tigerASP/.env, else the .env of agentic-asp-solver (same LLM settings)."""
    return next((p for p in (ROOT / ".env", ROOT.parent / "agentic-asp-solver" / ".env") if p.exists()), None)


def settings() -> dict:
    """Retries, rounds of the checker of the decomposition and attempts from the environment."""
    return {
        "decomposer_retries": int(os.getenv("DECOMPOSER_RETRIES", "1")),
        "decomposer_reviews": int(os.getenv("DECOMPOSER_REVIEWS", "3")),
        "attempts": int(os.getenv("ATTEMPTS", "3")),
        "composer_attempts": int(os.getenv("COMPOSER_ATTEMPTS", "2")),
        "rounds": int(os.getenv("ROUNDS", "3")),
        "sized": os.getenv("SIZED", "1") == "1",  # writers also ground their code on the largest example (pipeline size_check)  # decomposer -> writers -> composer again when the composer fails
    }


def parser_with(doc: str, options: list[tuple]) -> argparse.ArgumentParser:
    """A command-line parser with the script's docstring and options [(flags, settings)]."""
    parser = argparse.ArgumentParser(description=doc, formatter_class=argparse.RawDescriptionHelpFormatter)
    for flags, kwargs in options:
        parser.add_argument(*flags, **kwargs)
    return parser


def setup_logging(file: Path, mode: str = "a", threads: bool = True) -> None:
    """Log to the terminal and to file (threads: with the name of the thread, for the parallel runs)."""
    where = " %(threadName)s" if threads else ""
    logging.basicConfig(level=logging.INFO, format=f"%(asctime)s{where} %(levelname)s %(message)s", datefmt="%H:%M:%S",
                        handlers=[logging.StreamHandler(), logging.FileHandler(file, mode=mode, encoding="utf-8")])
    logging.getLogger("httpx").setLevel(logging.WARNING)


def solve_one(args: argparse.Namespace, llm: LLM, folder: Path) -> None:
    """Run the pipeline on the problem of the command line and save its outputs in folder; exit 1 when it failed."""
    logging.info("problem %s, model %s (%s), mcp %s", args.problem, llm.model, llm.provider, args.mcp)
    result = solve(args.problem.read_text(encoding="utf-8"), llm.ask, report=reporter(args.progress, llm),
                   tools=llm, mcp=args.mcp, examples=[example_of(f) for f in args.example], **settings())
    save(result | {"llm": {"model": llm.model, "calls": llm.calls, "tokens": llm.tokens}}, folder)
    logging.info("%s, %d LLM calls, %d tokens. Output in %s", result["outcome"], llm.calls, llm.tokens, folder)
    raise SystemExit(1 if result["outcome"] == "FAILED" else 0)


def example_of(file: Path) -> tuple[str, str]:
    """(facts, expected output) of an instance file and of the .expected next to it ("" when missing)."""
    expected = file.with_suffix(".expected")
    return file.read_text(encoding="utf-8"), expected.read_text(encoding="utf-8") if expected.exists() else ""


def reporter(file: Path | None, llm: LLM):
    """report(node, label, status, output, sent) of the pipeline: one json line per step in file (None: no report),
    with the time and the LLM calls and tokens so far."""
    def report(node: str, label: str, status: str, output: str = "", sent: str = "") -> None:
        step = {"time": round(time.time()), "node": node, "label": label, "status": status, "output": output[:6000],
                "calls": llm.calls, "tokens": llm.tokens}
        with file.open("a", encoding="utf-8") as f:
            f.write(json.dumps(step) + "\n")
    return report if file else None


def main() -> None:
    """Entry point."""
    args = parser_with(__doc__, OPTIONS).parse_args()
    load_dotenv(args.env or env_file())
    if args.no_stream:
        os.environ["LLM_STREAM"] = "0"
    llm = LLM.from_env()
    llm.model = args.model or llm.model
    folder = args.out / (args.problem.parent.name if args.problem.stem == "problem" else args.problem.stem)
    folder.mkdir(parents=True, exist_ok=True)
    setup_logging(folder / "log.txt", mode="w", threads=False)
    solve_one(args, llm, folder)


if __name__ == "__main__":
    main()
