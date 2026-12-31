"""The benchmark: tigerASP v4 (the agent) on the benchmark problems (tiger bench).

    tiger bench                                        all problems of the test set, the agent, once
    tiger bench -p sudoku -c agent -n 3                some problems and configurations, 3 runs each
    tiger bench --minutes 30 --n-step 2                each run: up to 2 attempts of 30 minutes (session.py)
    tiger bench --workers workers.json                 the LLM servers and the strategy
    tiger bench --list                                 problems and configurations

Configurations: agent (solve on the folder of the problem), model (the model alone: one question with the problem and the same
instances, one answer, no tools and no corrections; it may take all the minutes of the run) and model_syntax (the same, with the clingo
reminder the agent has). Three more take the loop apart: the question of model_syntax, asked for all the minutes of the run until an encoding is
right on the seen instances, the best one kept. What the model is told of an encoding that is not right changes (TOLD): retry, nothing (every answer
starts from the question alone); fix_errors, the errors of clingo; fix_answers, the wrong results too.

The agent sees problem.md, the example and SEEN (2) instances, the smallest and the largest, each with what it must
give (.expected, or .checker for the contest's checker). Every instance is scored on the encoding the round ends with
(its templates expanded); hidden_correct counts the hidden ones alone. A problem's criterion (CRITERIA): the answer
sets of its reference encoding, the official solution, derby(), or the contest's checker (checked()).

Results in results/bench/<time>/: summary.md (with the statistics of support/stats.py), runs.jsonl, bench.log,
progress.jsonl and the folder of every run."""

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
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from pathlib import Path

import yaml

from agent import CAT_CHARS
from support import progress, runner, stats
from core.asp import EXAMPLE_GROUND, SOLVE_EXAMPLE, names, run_limited, strip_think
from core.explosion import explosion_text
from core.folder import Folder
from core.library import HIDE_FILE
from core.llm import LLM, PROMPTS, ROOT, prompt
from core.templater import applied_templates, expand
from support.workers import Workers
from run import Options, setup, setup_logging
from session import MINUTES, attempts, minutes_of

BENCH = ROOT / "benchmarks"
SETS = ["test", "validazione"]  # the folders of benchmarks/ with problems; with no --problems, only the test set runs
VERSION = 400  # tigerASP v4 (v3: 300, v2: 100, v1: up to 53)
GROUND_LIMIT = EXAMPLE_GROUND  # seconds of grounding of a program on an instance when scoring; beyond, the instance is UNKNOWN (not correct)
SOLVE_LIMIT = SOLVE_EXAMPLE  # seconds of solving when scoring (an optimum must be proven in it)
SCORE_MODELS = 1000  # answer sets enumerated (projected on the output) to compare a program with the reference encoding
CRITERIA = {  # how the instances of a problem are scored: different properties, reported apart (criterion_of)
    "reference": "the same answer sets as the reference encoding, projected on the output, all of them (up to SCORE_MODELS: beyond, inconclusive and not correct)",
    "official": "exactly one answer set, equal to the official solution on the output (or no answer set when it is UNSAT)",
    "checker": "the first answer set is accepted by the contest's checker (a valid solution; others are not checked)",
    "derby": "every answer set is an order whose entertainment is the optimal one of the official solution"}
SEEN = 2  # instances of a problem the agent sees, with its example: the smallest and the largest; the others are hidden
TOLD = {"retry": (), "fix_errors": ("error",), "fix_answers": ("error", "wrong"), "fix_slow": ("error", "wrong", "slow")}  # configuration -> what the model is told of its encoding
SEED_STEP = 100000  # between the seeds of the answers of a run
CORRECTIONS = 8  # of an encoding, in a row; then the question is asked from the start
CONFIGS = ("agent", "model", "model_syntax", *TOLD)  # the first is the default
LOCK = threading.Lock()
log = logging.getLogger("tigerasp")


@dataclass
class Choice:
    """What a benchmark runs (tiger bench --help)."""
    problems: str = ""  # comma-separated problems (default: all)
    configs: str = ""  # comma-separated configurations (default: all)
    runs: int = 1  # runs of each problem
    label: str = ""  # a name for this benchmark, added to its folder and to each run
    options: Options = field(default_factory=Options)  # the settings every command shares
    minutes: float | None = None  # of an attempt (default: TIME_LIMIT)
    n_step: int = 1  # attempts of a run, until one is right


def chosen(choice: Choice, problems: dict) -> tuple[list[str], list[str]]:
    """The problems and configurations asked on the command line (default: every problem of the test set, the agent)."""
    chosen_problems = choice.problems.split(",") if choice.problems else [n for n, p in problems.items() if p["folder"].parent.name == SETS[0]]
    chosen_configs = choice.configs.split(",") if choice.configs else [CONFIGS[0]]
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
    progress.to_file(out / "progress.jsonl")  # what each run is doing now
    return out


def run_all(problems: dict, chosen_problems: list[str], chosen_configs: list[str], choice: Choice,
            workers: Workers, out: Path) -> str:
    """Run every configuration of every problem, one run per worker at a time; the summary. The final scoring does not use
    the LLM: it is made aside (one run at a time per worker), while the worker goes on with its next run."""
    items = [(p, k, c) for p in chosen_problems for k in range(1, choice.runs + 1) for c in chosen_configs]
    log.info("%d runs on %d workers, output in %s", len(items), len(workers.llms), out)
    records, report = [], lambda rs: summary(rs, chosen_configs, chosen_problems)
    with ThreadPoolExecutor(max_workers=max(1, len(workers.llms))) as scorers:  # its end waits for the last scores

        def run(item: tuple[str, int, str], llm: LLM) -> None:
            scorers.submit(score_and_keep, run_job(item, problems, llm, choice, out))

        def score_and_keep(ran: Ran) -> None:
            try:
                keep(out, records, score_job(ran, problems), report)
            except Exception:  # noqa: BLE001 - nobody looks at the result of a submitted job
                log.exception("the record of the run is lost")

        workers.map(items, run)
    return report(records)


def keep(out: Path, records: list[dict], record: dict, report) -> None:
    """Add a finished run to runs.jsonl and rewrite summary.md (report(records): its text)."""
    with LOCK:
        records.append(record)
        with open(out / "runs.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(record) + "\n")
        (out / "summary.md").write_text(report(records), encoding="utf-8")


@dataclass
class Ran:
    """A run of the agent that is over, to be scored."""

    item: tuple[str, int, str]
    folder: Folder
    llm: LLM
    record: dict
    seconds: float  # of the agent
    error: Exception | None = None


def run_job(item: tuple[str, int, str], problems: dict, llm: LLM, choice: Choice, out: Path) -> Ran:
    """One configuration of one problem and run, on the LLM of a worker (its seed + the run number)."""
    name, k, config = item
    threading.current_thread().name = lane(item)
    llm = with_seed(llm, k)
    start, folder = time.time(), prepare_folder(problems[name], out / name / f"run{k}" / config)
    progress.step("component", f"{name} run {k} ({config})", node="run", status="running")
    fields, error = {}, None
    try:
        if config == "agent":
            made = attempts(folder, "solve", llm, choice.minutes, choice.n_step)["attempts"]
        elif config in TOLD:
            made = repeated(folder, llm, minutes_of(choice.minutes), TOLD[config])
        else:
            made = answered(folder, llm, minutes_of(choice.minutes), config == "model_syntax")
        fields = agent_fields(folder) | {"steps": made}
    except Exception as e:  # noqa: BLE001 - a crashed run is a result of the benchmark
        log.exception("run failed")
        error = e
    record = base_record(name, config, k, llm, choice) | {"criterion": criterion_of(problems[name]), "seen": problems[name]["seen"],
                                                         "folder": str(folder.path.relative_to(out))}
    return Ran(item, folder, llm, record | fields | {"stats": run_stats(folder, llm)}, time.time() - start, error)


def answered(folder: Folder, llm: LLM, minutes: float, syntax: bool = False) -> int:
    """The model alone: one question, one answer, whose code is the encoding as it is (none without code). The question has what
    the agent finds in its folder, each file cut where its cat cuts it; with syntax, also the reminder of its code steps. The attempts made: 1."""
    llm.timeout = 60 * minutes if minutes else 86400.0  # the llm of this run alone (with_seed)
    messages = question(folder, syntax)
    with llm.tagged(where="direct", state="MODEL"):
        messages.append(llm.chat(messages))
    path, code = folder.save_conversation("model", messages), code_of(messages[-1].get("content") or "")
    folder.event("end", f"the model answered: {llm.calls} LLM calls, {llm.tokens} tokens")  # the LLM is free
    if code:
        k = folder.add_encoding(code, {"step": "code", "phase": "direct", "state": "MODEL", "conversation": path, "templates": []})
        folder.keep(k)
        runner.run_encoding(folder, k)
    return 1


def question(folder: Folder, syntax: bool) -> list[dict]:
    """The question to the model alone; with syntax, the clingo reminder in it."""
    reminder = "\n" + (PROMPTS / "clingo_syntax.md").read_text(encoding="utf-8").strip() + "\n\n" if syntax else ""
    return [{"role": "user", "content": prompt("model", "alone", problem=folder.problem().strip(), examples=examples_text(folder), syntax=reminder)}]


def repeated(folder: Folder, llm: LLM, minutes: float, told: tuple[str, ...]) -> int:
    """The model alone, asked until an encoding is right on the instances of the folder or the minutes are up; the answers it gave. After an
    encoding whose failure is one of told (failure_of) it reads how it ran and corrects it, up to CORRECTIONS times in a row; else the
    question is asked again from the start. Every answer has a seed of its own, or the same question would have the same answer."""
    until, seed, made, corrections = time.time() + 60 * (minutes or MINUTES), llm.seed, 0, 0
    messages, best = question(folder, syntax=True), None
    while (left := until - time.time()) > 1:
        llm.timeout, llm.seed = left, seed + SEED_STEP * made
        with llm.tagged(where="direct", state="MODEL"):
            answer = llm.chat(messages)
        made += 1
        path, code = folder.save_conversation("model", messages + [answer]), code_of(answer.get("content") or "")
        failure, run = "none", {}
        if code:
            k = folder.add_encoding(code, {"step": "code", "phase": "direct", "state": "MODEL", "conversation": path, "templates": []})
            with llm.tagged(where="direct", state="MODEL"), llm.timed("run"):
                run = runner.run_encoding(folder, k)
            if best is None or better(run, folder.run(best)):
                folder.keep(best := k)
            failure = failure_of(run)
        if failure == "":
            break
        if failure in told and corrections < CORRECTIONS:
            corrections += 1
            messages = messages + [{"role": "assistant", "content": answer["content"]}, {"role": "user", "content": prompt("model", "again", report=report_of(run, slow="slow" in told))}]
        else:
            corrections, messages = 0, question(folder, syntax=True)
    folder.event("end", f"the model answered {made} times: {llm.calls} LLM calls, {llm.tokens} tokens")  # the LLM is free
    return made


def better(run: dict, kept: dict) -> bool:
    """Whether a run takes the place of the one kept, by the rule of the agent (Agent.keep_best): right on more instances, or on as many
    and not clearly slower."""
    more = runner.right(run) - runner.right(kept)
    return more > 0 or more == 0 and not (runner.right(run) > 0 and runner.slower(run, kept))


def failure_of(run: dict) -> str:
    """"" for a right encoding; error (it does not run), slow (only stopped by the time limits), wrong."""
    if run["status"] != "wrong":
        return "" if run["status"] == "correct" else "error"
    return "slow" if runner.only_slow(run["instances"]) else "wrong"


def report_of(run: dict, slow: bool = False) -> str:
    """A run as the model reads it: as the agent does, without the statistics and the instances stopped by the time limits. slow: with
    those instances too, and what the agent reads of them in its diagnosis (where the grounding grows, how to write the heavy rules
    again: there only with AST_HINTS)."""
    if not slow:
        return runner.report(run | {"instances": {n: i for n, i in run["instances"].items() if not (i["errors"] and runner.only_slow({n: i}))}}, statistics=False)
    text, grown = runner.report(run, statistics=False), run.get("explosion") or {}
    if grown.get("chain"):
        text += f"\nWhere the grounding grows on {grown.get('instance', '')}, counted for {runner.GROUND_COUNT} seconds:\n{runner.plain(explosion_text(grown['chain']))}"
    if run.get("shrink"):
        text += "\nHow the heavy rules can be written again:\n" + "\n".join(f"- {runner.plain(t)}" for t in run["shrink"])
    return text


def examples_text(folder: Folder) -> str:
    """The instances of a folder and what each must give, as text."""
    files = [f for name in folder.instances() for end in ("lp", "expected", "possible") if (f := folder.path / "instances" / f"{name}.{end}").exists()]
    said = {".lp": "the facts", ".expected": "what it must give", ".possible": "one valid output, of many"}

    def cut(text: str) -> str:
        return text if len(text) <= CAT_CHARS else (text[:CAT_CHARS].rpartition("\n")[0] or text[:CAT_CHARS]) + "\n... (cut)"
    return "\n\n".join(f"{f.stem}, {said[f.suffix]}:\n{cut(f.read_text(encoding='utf-8').strip())}" for f in files)


def code_of(answer: str) -> str:
    """The code of an answer: its last code block, else all of it."""
    answer = strip_think(answer)
    blocks = re.findall(r"^[ \t]*```[^\n]*\n(.*?)^[ \t]*```", answer, re.S | re.M)
    return (blocks[-1] if blocks else re.sub(r"^[ \t]*```.*$", "", answer, flags=re.M)).strip()


def score_job(ran: Ran, problems: dict) -> dict:
    """The record of a run, with the scores of its final program; its seconds are those of the agent and of the scoring,
    without the wait between them."""
    problem = problems[ran.item[0]]
    threading.current_thread().name = lane(ran.item)
    start, fields = time.time() - ran.seconds, {}
    try:
        if ran.error:
            raise ran.error
        scores = score(final_program(ran.folder), problem)
    except Exception as e:  # noqa: BLE001 - a crashed run is a result of the benchmark
        if e is not ran.error:
            log.exception("scoring failed")
        fields, scores = crashed(problem, e)
    return finished(ran.record | fields, scores, ran.llm, start)


def lane(item: tuple[str, int, str]) -> str:
    """The name of the thread of a run, in the log and in the events."""
    name, k, config = item
    return f"{name}#{k}/{config}"


def with_seed(llm: LLM, k: int) -> LLM:
    """The LLM of a run: the seed is SEED + the run number, so that the runs differ when the temperature is above 0
    and each run can be repeated; its usage of its own."""
    return replace(llm, seed=llm.seed + k, tokens=0, calls=0, usage=[], tag={})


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
    if problem.get("hide_templates"):  # templates the agent must do without (meta.yaml hide_templates)
        (path / HIDE_FILE).write_text("\n".join(problem["hide_templates"]) + "\n", encoding="utf-8")
    seen = [problem["folder"] / "instances" / "example.lp"] + [problem["folder"] / "instances" / f"{n}.lp" for n in problem["seen"]]
    for file in (f for f in seen if f.exists()):
        (path / "instances").mkdir(exist_ok=True)
        shutil.copy(file, path / "instances" / file.name)
        if file.with_suffix(".possible").exists():  # one valid output of an instance that has many
            shutil.copy(file.with_suffix(".possible"), path / "instances" / f"{file.stem}.possible")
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
    return program if program is not None else expand(folder.encoding(k))[0]


def agent_fields(folder: Folder) -> dict:
    """What the agent did in a run: the outcome of the encoding it ends with (Folder.kept) on the instances it saw, the encodings, the
    attempts, the portions (rules that ground most) told to GROUND and the library templates the encoding applies."""
    found, k = folder.encodings(), folder.kept()
    run = folder.run(k) if k else None
    return {"outcome": (run or {}).get("status", "none"), "encodings": len(found), "attempts": len(folder.failures()),
            "portions": len(folder.portions()), "templates": len(applied_templates(folder.encoding(k))) if k else 0}


def base_record(name: str, config: str, k: int, llm: LLM, choice: Choice) -> dict:
    """What identifies a run: problem, configuration, run number and LLM settings."""
    return {"problem": name, "config": config, "run": k, "model": llm.model, "temperature": llm.sampling.get("temperature"), "top_p": llm.sampling.get("top_p"), "top_k": llm.sampling.get("top_k"),
            "provider": llm.provider, "seed": llm.seed,
            "think": getattr(llm, "think", ""), "reasons_apart": getattr(llm, "reasons_apart", False), "num_ctx": getattr(llm, "num_ctx", 0), "version": VERSION, "server": llm.base_url,
            "label": choice.label, "minutes": minutes_of(choice.minutes), "n_step": choice.n_step}


def crashed(problem: dict, error: Exception) -> tuple[dict, dict]:
    """The fields and scores of a run that crashed."""
    return {"outcome": "CRASH", "error": str(error)}, {n: {"expected": "?", "got": "CRASH", "correct": False} for n in problem["instances"]}


def finished(record: dict, scores: dict, llm: LLM, start: float) -> dict:
    """The record with its scores and cost; VERIFIED when every scored instance is correct."""
    hidden = [n for n in scores if n not in record.get("seen", [])]
    record |= {"verified": all(s["correct"] for s in scores.values()), "hidden_correct": sum(scores[n]["correct"] for n in hidden),
               "hidden_total": len(hidden), "instances": scores, "correct": sum(s["correct"] for s in scores.values()), "total": len(scores),
               "llm_calls": llm.calls, "tokens": llm.tokens, "seconds": round(time.time() - start, 1)}
    progress.step("component", f"{record['correct']}/{record['total']} instances correct", node="run",
                  status="passed" if record["verified"] else "failed", correct=record["correct"], total=record["total"])
    log.info("%d/%d instances correct, %s, %d LLM calls, %.0fs", record["correct"], record["total"], record["outcome"],
             record["llm_calls"], record["seconds"])
    return record


def load_problems() -> dict[str, dict]:
    """Every benchmark problem, of the test set and of the validation set (problems never used while building tigerASP):
    text, reference encoding, output predicates and scored instances."""
    folders = [p for s in SETS for p in (BENCH / s).iterdir() if p.is_dir()]
    return {folder.name: load_problem(folder) for folder in sorted(folders, key=lambda p: p.name)}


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
            "test_examples": test_examples(folder), "seen": [f.stem for f in seen_instances(folder)],
            "hide_templates": list(meta.get("hide_templates") or [])}


def test_examples(folder: Path) -> list[tuple[str, str]]:
    """(facts, expected output) the program runs on: the example, then the seen instances. Expected: the official
    solution, any answer set the checker accepts (Judge), else ""."""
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
    if Judge.judges(folder, instance.stem):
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
        judge = derby_verdict if self.meta().get("score") == "derby" else verdict
        return judge(Path(self.folder), self.instance, self.shown(atoms))

    def meta(self) -> dict:
        """The meta.yaml of the problem."""
        return yaml.safe_load((Path(self.folder) / "meta.yaml").read_text())

    def shown(self, atoms: list[str]) -> list[str]:
        """The atoms of the output predicates."""
        output = {o.split("/")[0] for o in self.meta()["output"]}
        return [a for a in atoms if a.split("(")[0] in output]

    @staticmethod
    def judges(folder: Path, instance: str) -> bool:
        """Whether an instance accepts many answers, judged by a checker: the contest's (a .in file), or the derby's
        (any optimal order: its official solution is one of them)."""
        score = yaml.safe_load((Path(folder) / "meta.yaml").read_text()).get("score")
        return (score == "checker" and (Path(folder) / "instances" / f"{instance}.in").exists()) or \
            (score == "derby" and (Path(folder) / "instances" / f"{instance}.expected").exists())

    def __str__(self) -> str:
        return "any answer set that the checker accepts"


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
    """Expected and obtained status on one instance, and whether the answer sets are right by the problem's criterion."""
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
    """"" when the contest's checker accepts the answer set, else its complaint (checker.py ends with CORRECT,
    check.py prints OK)."""
    folder = folder.resolve()
    spec = importlib.util.spec_from_file_location("convert", folder / "convert.py")
    convert = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(convert)
    given = (folder / "instances" / f"{instance}.in").read_text()
    try:
        answer = convert.answer(atoms, given)
    except Exception as e:  # atoms that the contest's format cannot hold
        return f"the answer set cannot be written in the output format: {e!r}"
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


def derby_verdict(folder: Path, instance: str, atoms: list[str]) -> str:
    """"" when the order of an answer set has the entertainment of the official solution (the optimum), else why not."""
    facts = (folder / "instances" / f"{instance}.lp").read_text()
    scores = [tuple(map(int, t)) for t in re.findall(r"score\((\d+),(\d+),(\d+)\)", facts)]
    solution = (folder / "instances" / f"{instance}.expected").read_text()
    best, got = entertainment(scores, order_of(solution.replace(".", " ").split(), scores)), entertainment(scores, order_of(atoms, scores))
    if got < 0:
        return "the position/2 atoms are not one position per instance, from 1 to the number of instances"
    return "" if got == best else f"the entertainment of the order is {got}: it is not the optimum"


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
    lines = ["", "| problem | run | last encoding | encodings | attempts | portions | templates | LLM calls | tokens | seconds |",
             "|---" * 10 + "|"]
    return lines + [f"| {r['problem']} | {r['run']} | {r.get('outcome', '-')} | {r.get('encodings', 0)} | {r.get('attempts', 0)} | "
                    f"{r.get('portions', 0)} | {r.get('templates', 0)} | {r['llm_calls']} | "
                    f"{r['tokens']} | {r['seconds']:.0f} |" for r in rows]


def runs_table(records: list[dict], configs: list[str]) -> list[str]:
    """Every run, with its result on each instance."""
    lines = ["", "## Runs", "", "| problem | run | configuration | correct | outcome | per instance (got / expected) |", "|---|---|---|---|---|---|"]
    for r in sorted(records, key=lambda r: (r["problem"], r["run"], configs.index(r["config"]))):
        detail = ", ".join(f"{n}: {s['got']}/{s['expected']}{' ✔' if s['correct'] else ''}" for n, s in r["instances"].items())
        lines.append(f"| {r['problem']} | {r['run']} | {r['config']} | {r['correct']}/{r['total']} | {r.get('outcome', '-')} | {detail} |")
    return lines


def start(choice: Choice, listed: bool = False) -> None:
    """Run the benchmark the choice says (listed: only list the problems and configurations)."""
    faulthandler.register(signal.SIGUSR1, all_threads=True)  # kill -USR1 <pid>: the stack of every thread, on stderr
    problems = load_problems()
    if listed:
        return print(listing(problems))
    _, workers = setup(choice.options)
    chosen_problems, chosen_configs = chosen(choice, problems)
    text = run_all(problems, chosen_problems, chosen_configs, choice, workers, out := new_output(choice.label))
    print(f"{text}\nOutput in {out}")
