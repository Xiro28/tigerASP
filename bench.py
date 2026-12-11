"""python bench.py: tigerASP v4 (the agent) against agentic-asp-solver, on the benchmark problems.

    python bench.py                                    all problems, all configurations, once
    python bench.py -p sudoku -c agent -n 3            some problems and configurations, 3 runs each
    python bench.py --workers workers.json             the LLM servers and the strategy (workers.example.json)
    python bench.py --list                             problems and configurations

Configurations:
    agent            tigerASP v4: the agent (agent.py) runs the command solve on the folder of the problem
    baseline         agentic-asp-solver, main branch, unchanged (baseline/baseline.py), with its own system prompts
    baseline_clingo  the same, with core/prompts/clingo.md of tigerASP after its solver prompt
    The baseline is scored on the code blocks of its answer (extract_code); the score of its answer as it saves it
    (problem.lp, prose included) is in raw_correct.

Workers (support/workers.py): with the strategy multi-problem, as many runs at the same time as there are workers, each on
one worker; with subtasks, one run at a time, the agent on the first worker and the subtasks of a decomposed problem
on all of them. Without --workers: one worker, the LLM of the .env.

The folder of a run of the agent (<problem>/run<k>/agent/) holds problem.md and the instances the agent sees: the
example of the problem (instances/example.lp) and SEEN (2) instances, the smallest and the largest (seen_instances),
each with what it must give (instances/<name>.expected: the official solution, or UNSAT when the reference encoding finds none;
.checker: the benchmark folder, when the contest's checker judges the answer sets). The other instances are hidden;
every instance is scored on the last encoding of the agent (its templates expanded), and runs.jsonl and summary.md
also give the hidden ones alone (hidden_correct).

Problems are in benchmarks/problems/<name>/ (problem.md, reference.lp, instances/*.lp, meta.yaml). A program is correct
on an instance by the criterion of its problem (CRITERIA): the answer sets of the reference encoding, projected on the
output predicates; the official solution (instances/<name>.expected, from benchmarks/import_lpcp.py); meta.yaml score:
derby (minizinc_derby: every answer set an order with the official entertainment, derby()); meta.yaml score: checker
(the contest's checker.py on instances/<name>.in, the answer written by convert.py, checked()). The problem texts give
no facts: only the problem and the input/output format; instances/example.lp is not scored, unless meta.yaml says
score_example: true.

Results in results/bench/<time>/: summary.md, runs.jsonl, bench.log, progress.jsonl and the folder of every run (with
usage.jsonl: a record per LLM call, tool and run of the agent). summary.md ends with the statistics of the agent's runs
(support/stats.py): tokens read and generated, the pressure on the context window, the seconds of each step, direct or
decomposed, the subtasks done again.
"""

import argparse
import faulthandler
import importlib.util
import json
import logging
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, replace
from pathlib import Path

import yaml

from baseline import baseline
from support import progress, stats
from core.asp import extract_code, names, run_limited
from core.folder import Folder
from core.llm import LLM, ROOT
from core.templater import expand
from support.workers import Workers
from run import COMMON_OPTIONS, execute, parser_with, setup, setup_logging

BENCH = ROOT / "benchmarks"
VERSION = 400  # tigerASP v4 (v3: 300; v2: 100, branch main; v1 up to 53, branch v1): the loop of v3 on a state machine (agent.py)
GROUND_LIMIT = 60  # seconds of grounding of a program on an instance when scoring; beyond, the instance is UNKNOWN (not correct)
SOLVE_LIMIT = 180  # seconds of solving when scoring (an optimum must be proven in it)
SCORE_MODELS = 1000  # answer sets enumerated (projected on the output) to compare a program with the reference encoding
CRITERIA = {  # how the instances of a problem are scored: different properties, reported apart (criterion_of)
    "reference": "the same answer sets as the reference encoding, projected on the output, all of them (up to SCORE_MODELS: beyond, inconclusive and not correct)",
    "official": "exactly one answer set, equal to the official solution on the output (or no answer set when it is UNSAT)",
    "checker": "the first answer set is accepted by the contest's checker (a valid solution; others are not checked)",
    "derby": "every answer set is an order whose entertainment is the optimal one of the official solution"}
SEEN = 2  # instances of a problem the agent sees, with its example: the smallest and the largest; the others are hidden
CONFIGS = ("agent", "baseline", "baseline_clingo")
OPTIONS = [
    (("-p", "--problems"), {"help": "comma-separated problems (default: all)"}),
    (("-c", "--configs"), {"help": "comma-separated configurations (default: all)"}),
    (("-n", "--runs"), {"type": int, "default": 1, "help": "runs of each problem (default: 1)"}),
    (("--list",), {"action": "store_true", "help": "list problems and configurations and exit"}),
    (("--label",), {"default": "", "help": "a name for this benchmark, added to its folder and to each run"}),
] + COMMON_OPTIONS
LOCK = threading.Lock()
log = logging.getLogger("tigerasp")


def chosen(args: argparse.Namespace, problems: dict) -> tuple[list[str], list[str]]:
    """The problems and configurations asked on the command line (default: all)."""
    chosen_problems = args.problems.split(",") if args.problems else list(problems)
    chosen_configs = args.configs.split(",") if args.configs else list(CONFIGS)
    if unknown := [n for n in chosen_problems + chosen_configs if n not in problems and n not in CONFIGS]:
        raise SystemExit(f"unknown problem or configuration: {unknown[0]} (see --list)")
    return chosen_problems, chosen_configs


def listing(problems: dict) -> str:
    """--list: the problems with their instances, and the configurations."""
    found = ", ".join(f"{n} ({len(p['instances'])} instances)" for n, p in problems.items())
    return f"problems: {found}\nconfigurations: {', '.join(CONFIGS)}"


def new_output(label: str = "") -> Path:
    """A new results/bench/<time>/ folder, with the log written to its bench.log."""
    out = ROOT / "results" / "bench" / (time.strftime("%Y%m%d-%H%M%S") + (f"-{label}" if label else ""))
    out.mkdir(parents=True)
    setup_logging(out / "bench.log")
    progress.to_file(out / "progress.jsonl")  # what each run is doing now, for the debugger page
    return out


def run_all(problems: dict, chosen_problems: list[str], chosen_configs: list[str], args: argparse.Namespace,
            workers: Workers, out: Path) -> str:
    """Run every configuration of every problem; the summary. multi-problem: one run per worker at a time; subtasks:
    one run at a time, its subtasks on every worker."""
    items = [(p, k, c) for p in chosen_problems for k in range(1, args.runs + 1) for c in chosen_configs]
    log.info("%d runs on %d workers (%s), output in %s", len(items), len(workers.llms), workers.strategy, out)
    records, report = [], lambda rs: summary(rs, chosen_configs, chosen_problems)
    job = lambda item, llm: keep(out, records, run_job(item, problems, llm, workers, args, out), report)
    if workers.strategy == "multi-problem":
        workers.map(items, job)
    else:
        for item in items:
            job(item, workers.llms[0])
    return report(records)


def keep(out: Path, records: list[dict], record: dict, report) -> None:
    """Add a finished run to runs.jsonl and rewrite summary.md (report(records): its text)."""
    with LOCK:
        records.append(record)
        with open(out / "runs.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(record) + "\n")
        (out / "summary.md").write_text(report(records), encoding="utf-8")


def run_job(item: tuple[str, int, str], problems: dict, llm: LLM, workers: Workers, args: argparse.Namespace, out: Path) -> dict:
    """One configuration of one problem and run, on the LLM of a worker (its seed + the run number)."""
    name, k, config = item
    threading.current_thread().name = f"{name}#{k}/{config}"
    llm = with_seed(llm, k)
    if config.startswith("baseline"):
        return baseline_run(name, problems[name], k, config, llm, args, out)
    start, folder = time.time(), prepare_folder(problems[name], out / name / f"run{k}" / config)
    progress.step("component", f"{name} run {k} (agent)", node="run", status="running")
    others = [replace(w, usage=llm.usage, tag={}) for w in workers.llms if w.base_url != llm.base_url]  # their usage is the run's
    mine = Workers([llm] + others, "subtasks") if workers.strategy == "subtasks" else Workers([llm], workers.strategy)
    try:
        execute(folder, "solve", llm, mine, args.votes)
        fields, scores = agent_fields(folder), score(final_program(folder), problems[name])
    except Exception as e:  # noqa: BLE001 - a crashed run is a result of the benchmark
        log.exception("run failed")
        fields, scores = crashed(problems[name], e)
    fields |= {"stats": run_stats(folder, llm)}
    record = base_record(name, config, k, llm, args) | {"criterion": criterion_of(problems[name]), "seen": problems[name]["seen"],
                                                         "folder": str(folder.path.relative_to(out))}
    return finished(record | fields, scores, llm, start)


def with_seed(llm: LLM, k: int) -> LLM:
    """The LLM of a run: the seed is SEED + the run number, so that the runs differ when the temperature is above 0
    and each run can be repeated (and found in the cache); its usage of its own."""
    return replace(llm, seed=llm.seed + k, tokens=0, calls=0, cached=0, usage=[], tag={})


def run_stats(folder: Folder, llm: LLM) -> dict:
    """The statistics of a run (support/stats.py), its usage saved in usage.jsonl; {} when they cannot be made."""
    (folder.path / "usage.jsonl").write_text("".join(json.dumps(u) + "\n" for u in llm.usage), encoding="utf-8")
    try:
        return stats.run_stats(folder, llm.usage, stats.window(llm))
    except Exception:  # noqa: BLE001 - the statistics must not lose the run
        log.exception("the statistics of the run could not be made")
        return {}


def prepare_folder(problem: dict, path: Path) -> Folder:
    """The folder of a run of the agent: problem.md, and in instances/ the example and the seen instances, with what each must give."""
    path.mkdir(parents=True, exist_ok=True)
    (path / "problem.md").write_text(problem["text"], encoding="utf-8")
    seen = [problem["folder"] / "instances" / "example.lp"] + [problem["folder"] / "instances" / f"{n}.lp" for n in problem["seen"]]
    for file in (f for f in seen if f.exists()):
        (path / "instances").mkdir(exist_ok=True)
        shutil.copy(file, path / "instances" / file.name)
        expected = expected_of(problem["folder"], file)
        if isinstance(expected, Judge):
            (path / ".checker").write_text(str(Path(problem["folder"]).resolve()), encoding="utf-8")
        elif expected:
            (path / "instances" / f"{file.stem}.expected").write_text(expected, encoding="utf-8")
    return Folder(path)


def final_program(folder: Folder) -> str:
    """The encoding the agent ends with (the one kept, else the last) as it ran, its templates expanded ("" when there
    is none or it cannot be expanded)."""
    k = folder.kept()
    if k is None:
        return ""
    program = folder.program(k)
    return program if program is not None else expand(folder.encoding(k), folder.templates())[0]


def agent_fields(folder: Folder) -> dict:
    """What the agent did in a run: the outcome of the encoding it ends with (Folder.kept) on the instances it saw, the encodings, the
    attempts, the decomposition and the subtasks implemented."""
    found, k = folder.encodings(), folder.kept()
    run = folder.run(k) if k else None
    decomposition = folder.decomposition()
    return {"outcome": (run or {}).get("status", "none"), "encodings": len(found), "attempts": len(folder.failures()),
            "decomposed": decomposition is not None, "subtasks": len(decomposition.subtasks) if decomposition else 0,
            "templates": len(folder.templates()), "votes": len(list((folder.path / "votes").glob("vote_*.json")))}


def base_record(name: str, config: str, k: int, llm: LLM, args: argparse.Namespace) -> dict:
    """What identifies a run: problem, configuration, run number and LLM settings."""
    return {"problem": name, "config": config, "run": k, "model": llm.model, "temperature": llm.temperature, "seed": llm.seed,
            "think": getattr(llm, "think", ""), "num_ctx": getattr(llm, "num_ctx", 0), "version": VERSION, "server": llm.base_url,
            "votes": args.votes, "label": getattr(args, "label", "")}


def baseline_run(name: str, problem: dict, k: int, config: str, llm: LLM, args: argparse.Namespace, out: Path) -> dict:
    """agentic-asp-solver on one problem and run, scored on the code of its answer; files in <problem>/run<k>/<config>/."""
    start = time.time()
    progress.step("component", f"{name} run {k} ({config}): agentic-asp-solver", node="run", status="running")
    result = baseline.solve(problem["text"], llm, out / name / f"run{k}" / config, clingo=config == "baseline_clingo")
    answer = result.get("asp_code", "")
    raw = score(answer, problem)
    stats = result.get("statistics") or {}
    llm.tokens = stats.get("total_tokens", 0)
    fields = {"outcome": "correct" if result.get("success") else "wrong", "attempts": result.get("iterations", 0),
              "tool_calls": stats.get("tool_calls", 0), "baseline_revision": baseline.revision(),
              "raw_correct": sum(s["correct"] for s in raw.values())}
    return finished(base_record(name, config, k, llm, args) | {"criterion": criterion_of(problem)} | fields, score(extract_code(answer), problem), llm, start)


def crashed(problem: dict, error: Exception) -> tuple[dict, dict]:
    """The fields and scores of a run that crashed."""
    return {"outcome": "CRASH", "error": str(error)}, {n: {"expected": "?", "got": "CRASH", "correct": False} for n in problem["instances"]}


def finished(record: dict, scores: dict, llm: LLM, start: float) -> dict:
    """The record with its scores and cost; VERIFIED when every scored instance is correct."""
    hidden = [n for n in scores if n not in record.get("seen", [])]  # the baseline sees no instance: all hidden
    record |= {"verified": all(s["correct"] for s in scores.values()), "hidden_correct": sum(scores[n]["correct"] for n in hidden),
               "hidden_total": len(hidden), "instances": scores, "correct": sum(s["correct"] for s in scores.values()), "total": len(scores),
               "llm_calls": llm.calls, "cached_calls": llm.cached, "tokens": llm.tokens, "seconds": round(time.time() - start, 1)}
    progress.step("component", f"{record['correct']}/{record['total']} instances correct", node="run",
                  status="passed" if record["verified"] else "failed", correct=record["correct"], total=record["total"])
    log.info("%d/%d instances correct, %s, %d LLM calls, %.0fs", record["correct"], record["total"], record["outcome"],
             record["llm_calls"], record["seconds"])
    return record


def load_problems() -> dict[str, dict]:
    """Every benchmark problem: text, reference encoding, output predicates and scored instances."""
    return {folder.name: load_problem(folder) for folder in sorted(p for p in (BENCH / "problems").iterdir() if p.is_dir())}


def load_problem(folder: Path) -> dict:
    """One problem: problem.md, reference.lp, the output of meta.yaml, the example (instances/example.lp) and the
    scored instances: the other instances/*.lp, and the example too when meta.yaml says score_example: true."""
    meta = yaml.safe_load((folder / "meta.yaml").read_text())
    instances = sorted(f for f in (folder / "instances").glob("*.lp") if f.stem != "example" or meta.get("score_example"))
    reference = folder / "reference.lp"
    return {"text": (folder / "problem.md").read_text(), "reference": reference.read_text() if reference.exists() else "",
            "example": (folder / "instances" / "example.lp").read_text(), "output": meta["output"],
            "instances": {f.stem: f.read_text() for f in instances}, "score": meta.get("score", ""), "folder": folder,
            "expected": {f.stem: f.with_suffix(".expected").read_text() for f in instances if f.with_suffix(".expected").exists()},
            "test_examples": test_examples(folder), "seen": [f.stem for f in seen_instances(folder)]}


def test_examples(folder: Path) -> list[tuple[str, str]]:
    """(facts, expected output) on which the framework runs the program: the example of the problem, then the SEEN
    instances (seen_instances). Expected: the official solution (.expected), or, for a problem scored by the contest's
    checker, any answer set it accepts (Judge); "" (an answer set) when there is neither."""
    example = folder / "instances" / "example.lp"
    return [(f.read_text(), expected_of(folder, f)) for f in [example] + seen_instances(folder) if f.exists()]


def seen_instances(folder: Path) -> list[Path]:
    """The instances the framework sees (besides the example): the smallest and the largest (by the size of their
    facts), SEEN in all, preferring those with an official solution; the others are hidden."""
    given = sorted(f for f in (folder / "instances").glob("*.lp") if f.stem != "example")
    solved = [f for f in given if f.with_suffix(".expected").exists()] or given
    by_size = sorted(solved, key=lambda f: (f.stat().st_size, f.name))
    return sorted({by_size[0], by_size[-1]} if len(by_size) > 1 and SEEN > 1 else set(by_size[:SEEN]), key=lambda f: f.name)


def expected_of(folder: Path, instance: Path):
    """The expected output of an instance: the contest's checker (Judge), its official solution, else UNSAT when the
    reference encoding has no answer set on it, else "" (any answer set: the reference's answer is not given)."""
    if yaml.safe_load((folder / "meta.yaml").read_text()).get("score") == "checker" and instance.with_suffix(".in").exists():
        return Judge(str(folder), instance.stem)
    expected, reference = instance.with_suffix(".expected"), folder / "reference.lp"
    if expected.exists():
        return expected.read_text()
    unsat = reference.exists() and run_limited(reference.read_text() + "\n" + instance.read_text(), timeout=60)["status"] == "UNSAT"
    return "UNSAT" if unsat else ""


@dataclass(frozen=True)
class Judge:
    """The expected output of an instance of a problem scored by the contest's checker: any answer set it accepts
    (called with the atoms of an answer set: "" when accepted, else why not)."""

    folder: str
    instance: str

    def __call__(self, atoms: list[str]) -> str:
        """The verdict on the atoms of the output predicates (meta.yaml output), as the score shows them."""
        output = {o.split("/")[0] for o in yaml.safe_load((Path(self.folder) / "meta.yaml").read_text())["output"]}
        return verdict(Path(self.folder), self.instance, [a for a in atoms if a.split("(")[0] in output])

    def __str__(self) -> str:
        return "any answer set that the checker of the contest accepts"


def score(program: str, problem: dict) -> dict[str, dict]:
    """Per instance: expected and obtained status, and whether the program is correct on it."""
    return {name: scored_one(program, problem, facts, name) for name, facts in problem["instances"].items()}


def scored_one(program: str, problem: dict, facts: str, name: str) -> dict:
    """One instance scored, with its progress events."""
    progress.step("activity", f"scoring instance {name} (grounding up to {GROUND_LIMIT} s, solving up to {SOLVE_LIMIT} s)", instance=name)
    found = score_instance(program, problem, facts, problem.get("expected", {}).get(name), name)
    progress.step("score", f"{name}: {found['got']} (expected {found['expected']}){' ✓' if found['correct'] else ''}", instance=name,
                  correct=found["correct"])
    return found


def criterion_of(problem: dict) -> str:
    """The key of CRITERIA that scores the instances of a problem."""
    if problem.get("score") in ("checker", "derby"):
        return problem["score"]
    return "official" if problem.get("expected") else "reference"


def score_instance(program: str, problem: dict, facts: str, solution: str | None = None, instance: str = "") -> dict:
    """Expected and obtained status on one instance, and whether the answer sets are those of the reference (or the
    official solution, when given: its atoms, or UNSAT). A problem with score: derby is scored by derby(), one with
    score: checker by checked() (instance: the name of the instance, for its contest input)."""
    if problem.get("score") == "derby":
        return derby(program, facts, solution or "")
    if problem.get("score") == "checker":
        return checked(program, problem, instance, facts)
    models = 2 if solution is not None else SCORE_MODELS  # the official solution: one answer set; the reference: all of them
    expected, reference, _ = official(solution) + ("",) if solution is not None else answers(problem["reference"], facts, problem["output"], models)
    status, got, note = answers(program, facts, problem["output"], models) if program else ("NO PROGRAM", set(), "")
    inconclusive = solution is None and max(len(reference), len(got)) >= SCORE_MODELS
    note = f"inconclusive: more than {SCORE_MODELS} answer sets" if inconclusive else note
    return {"expected": expected, "got": status, "correct": status == expected and got == reference and not inconclusive, "note": note,
            "answer": first_answer(got), **({} if solution is not None else {"expected_answer": first_answer(reference), "inconclusive": inconclusive})}


def first_answer(found: set[frozenset]) -> list[str]:
    """The atoms of one answer set (the first in order), sorted; [] when there is none."""
    return sorted(min(found, key=sorted)) if found else []


def derby(program: str, facts: str, solution: str) -> dict:
    """MiniZinc Derby (many optimal orders): correct when every answer set is an order of the instances whose
    entertainment equals that of the official solution."""
    status, got, note = answers(program, facts, ["position/2"]) if program else ("NO PROGRAM", set(), "")
    scores = [tuple(map(int, t)) for t in re.findall(r"score\((\d+),(\d+),(\d+)\)", facts)]
    best = entertainment(scores, order_of(solution.replace(".", " ").split(), scores))
    values = [entertainment(scores, order_of(list(answer), scores)) for answer in got]
    shown = f"{status} {'/'.join(str(v) for v in values) or '-'} of {best}" if status == "SAT" else status
    return {"expected": f"SAT {best}", "got": shown, "correct": status == "SAT" and bool(values) and all(v == best for v in values),
            "note": note, "answer": first_answer(got)}


def checked(program: str, problem: dict, instance: str, facts: str) -> dict:
    """An LPCP problem with many solutions: correct when every answer set (at most 2) passes the contest's checker."""
    status, got, note = answers(program, facts, problem["output"]) if program else ("NO PROGRAM", set(), "")
    wrong = [w for w in (verdict(problem["folder"], instance, sorted(answer)) for answer in got) if w]
    correct = status == "SAT" and bool(got) and not wrong
    shown = f"SAT {'CORRECT' if correct else 'WRONG'}" if status == "SAT" else status
    return {"expected": "SAT CORRECT", "got": shown, "correct": correct, "note": note or "; ".join(wrong)[:500],
            "answer": first_answer(got)}


def verdict(folder: Path, instance: str, atoms: list[str]) -> str:
    """"" when the checker of the problem accepts the answer set on the contest's input, else its complaint. The
    checker reads the input and the answer on stdin and ends with CORRECT (checker.py, 2021-2022), or reads two
    files and prints OK (check.py, 2026)."""
    folder = folder.resolve()
    spec = importlib.util.spec_from_file_location("convert", folder / "convert.py")
    convert = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(convert)
    given = (folder / "instances" / f"{instance}.in").read_text()
    try:
        answer = convert.answer(atoms, given)
    except Exception as e:  # atoms that the contest's format cannot hold
        return f"the answer set cannot be written in the contest's output format: {e!r}"
    with tempfile.TemporaryDirectory() as work:
        if (folder / "check.py").exists():
            (Path(work) / "in").write_text(given)
            (Path(work) / "out").write_text(answer)
            command, stdin = [sys.executable, "-W", "ignore", str(folder / "check.py"), f"{work}/in", f"{work}/out"], ""
        else:
            command, stdin = [sys.executable, "-W", "ignore", str(folder / "checker.py"), "--quiet"], given.rstrip("\n") + "\n" + answer
        try:
            result = subprocess.run(command, cwd=work, input=stdin, capture_output=True, text=True, timeout=120)
        except subprocess.TimeoutExpired:
            return "the checker did not finish in 120 s"
    printed = result.stdout.strip().splitlines()
    accepted = result.returncode == 0 and bool(printed) and (printed[-1].strip().startswith("CORRECT") or printed[-1].strip() == "OK")
    said = (result.stdout + result.stderr).strip()
    return "" if accepted else said[-500:] or f"checker exit code {result.returncode}"


def order_of(atoms: list[str], scores: list[tuple]) -> list[int] | None:
    """The instances in the order of the position(I,P) atoms; None when they are not one position per instance, 1..n."""
    pairs = [tuple(map(int, m.groups())) for a in atoms if (m := re.fullmatch(r"position\((\d+),(\d+)\)", a))]
    instances = sorted({i for i, _, _ in scores})
    by_position = dict((p, i) for i, p in pairs)
    if sorted(i for i, _ in pairs) != instances or sorted(by_position) != list(range(1, len(instances) + 1)):
        return None
    return [by_position[p] for p in sorted(by_position)]


def entertainment(scores: list[tuple], order: list[int] | None) -> int:
    """Points of revealing the instances in order (as the contest's score.py): 2 per change of the leaders, 1 per
    change of the last ones; -1 for no order."""
    if order is None:
        return -1
    teams = {t for _, t, _ in scores}
    total, cumulative, before = 0, dict.fromkeys(teams, 0), None
    for instance in order:
        for i, t, s in scores:
            cumulative[t] += s if i == instance else 0
        high, low = max(cumulative.values()), min(cumulative.values())
        now = ({t for t in teams if cumulative[t] == high}, {t for t in teams if cumulative[t] == low})
        total += 2 * (now[0] != before[0]) + (now[1] != before[1]) if before else 0
        before = now
    return total


def official(solution: str) -> tuple[str, set[frozenset]]:
    """Status and answer set of an official solution (atoms separated by spaces or periods, or UNSAT)."""
    atoms = frozenset(a for a in solution.replace(".", " ").split() if a)
    return ("UNSAT", set()) if atoms == {"UNSAT"} else ("SAT", {atoms})


def answers(program: str, facts: str, output: list[str], models: int = 2) -> tuple[str, set[frozenset], str]:
    """Status, answer sets (at most models, projected on the shown atoms: clingo --project) on the output predicates,
    and why there is no answer: the grounding or the solving went over its limit, or clingo's error ("" otherwise)."""
    shown = names(output)
    result = run_limited(program + "\n" + facts + "".join(f"\n#show {o}." for o in output), models=models, timeout=SOLVE_LIMIT,
                         ground_limit=GROUND_LIMIT, project=True)
    if result["error"]:
        return "ERROR", set(), result["error"][:500]
    note = ("; ".join(m for m in result["messages"] if "grounding over" in m or m == "no answer") or f"solving over {SOLVE_LIMIT} s") if result["status"] == "UNKNOWN" \
        else f"solving over {SOLVE_LIMIT} s: no model proven optimal" if result["status"] == "SAT" and not result["answers"] else ""
    return result["status"], {frozenset(a for a in answer if a.split("(")[0] in shown) for answer in result["answers"]}, note


def summary(records: list[dict], configs: list[str], problems: list[str]) -> str:
    """Markdown: correct instances per configuration and problem, per criterion, what the agent did, every run."""
    head = ["# tigerASP benchmark", "", f"Model: {records[0]['model'] if records else '-'}. Version {VERSION}. "
            "Cells: correct instances / scored instances, summed over the runs. These are development results: the "
            "framework was built looking at the scores of these instances.", ""]
    return "\n".join(head + correct_table(records, configs, problems) + criteria_table(records, configs) + agent_table(records)
                     + stats.tables(records) + runs_table(records, configs)) + "\n"


def criteria_table(records: list[dict], configs: list[str]) -> list[str]:
    """Correct instances per configuration and scoring criterion (CRITERIA): they measure different properties."""
    used = [c for c in CRITERIA if any(r.get("criterion") == c for r in records)]
    if not used:
        return []
    lines = ["", "| configuration | " + " | ".join(used) + " |", "|---|" + "---|" * len(used)]
    for config in configs:
        rows = [r for r in records if r["config"] == config]
        cells = [f"{sum(r['correct'] for r in rows if r.get('criterion') == c)}/{sum(r['total'] for r in rows if r.get('criterion') == c)}" for c in used]
        lines.append(f"| {config} | " + " | ".join(cells) + " |")
    inconclusive = sum(bool(i.get("inconclusive")) for r in records for i in (r.get("instances") or {}).values() if isinstance(i, dict))
    return lines + [""] + [f"- {c}: {CRITERIA[c]}" for c in used] + ([f"- inconclusive instances (not correct): {inconclusive}"] if inconclusive else [])


def correct_table(records: list[dict], configs: list[str], problems: list[str]) -> list[str]:
    """Correct instances per configuration and problem, all of them and the hidden ones only."""
    lines = ["| configuration | " + " | ".join(problems) + " | total |", "|---|" + "---|" * (len(problems) + 1)]
    for config in configs:
        for hidden in (False, True):
            cells = [f"{c}/{t}" for c, t in (correct(records, config, p, hidden) for p in problems)]
            c, t = correct(records, config, hidden=hidden)
            lines.append(f"| {config}{', hidden only' if hidden else ''} | " + " | ".join(cells) + f" | **{c}/{t}** |")
    return lines


def correct(records: list[dict], config: str, problem: str | None = None, hidden: bool = False) -> tuple[int, int]:
    """Correct and scored instances of a configuration (on one problem, or all); hidden: only those not seen."""
    rows = [r for r in records if r["config"] == config and (problem is None or r["problem"] == problem)]
    prefix = "hidden_" if hidden else ""
    return sum(r.get(prefix + "correct", 0) for r in rows), sum(r.get(prefix + "total", 0) for r in rows)


def agent_table(records: list[dict]) -> list[str]:
    """What the agent did in each run, and what it cost."""
    rows = [r for r in records if r["config"] == "agent"]
    if not rows:
        return []
    lines = ["", "| problem | run | last encoding | encodings | attempts | votes | decomposed | templates | LLM calls | tokens | seconds |",
             "|---" * 11 + "|"]
    return lines + [f"| {r['problem']} | {r['run']} | {r.get('outcome', '-')} | {r.get('encodings', 0)} | {r.get('attempts', 0)} | "
                    f"{r.get('votes', 0)} | {'yes' if r.get('decomposed') else 'no'} | {r.get('templates', 0)} | {r['llm_calls']} | "
                    f"{r['tokens']} | {r['seconds']:.0f} |" for r in rows]


def runs_table(records: list[dict], configs: list[str]) -> list[str]:
    """Every run, with its result on each instance."""
    lines = ["", "## Runs", "", "| problem | run | configuration | correct | outcome | per instance (got / expected) |", "|---|---|---|---|---|---|"]
    for r in sorted(records, key=lambda r: (r["problem"], r["run"], configs.index(r["config"]))):
        detail = ", ".join(f"{n}: {s['got']}/{s['expected']}{' ✔' if s['correct'] else ''}" for n, s in r["instances"].items())
        lines.append(f"| {r['problem']} | {r['run']} | {r['config']} | {r['correct']}/{r['total']} | {r.get('outcome', '-')} | {detail} |")
    return lines


def main() -> None:
    """Entry point."""
    faulthandler.register(signal.SIGUSR1, all_threads=True)  # kill -USR1 <pid>: the stack of every thread, on stderr
    args = parser_with(__doc__, OPTIONS).parse_args()
    llm, workers = setup(args)
    problems = load_problems()
    if args.list:
        return print(listing(problems))
    chosen_problems, chosen_configs = chosen(args, problems)
    text = run_all(problems, chosen_problems, chosen_configs, args, workers, out := new_output(args.label))
    print(f"{text}\nOutput in {out}")


if __name__ == "__main__":
    main()
