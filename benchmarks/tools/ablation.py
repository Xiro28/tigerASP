"""The ablations of tigerASP, from a queue that any number of GPUs share:

    python benchmarks/tools/ablation.py run       # a worker: one run after the other on one server, until none is left
    python benchmarks/tools/ablation.py status    # the results so far, each ablation against the full version
    python benchmarks/tools/ablation.py effects   # what each part changes on each problem, and how the runs fail there
    python benchmarks/tools/ablation.py hints     # which hints were said in the runs made so far, and whether the next encoding still had them
    python benchmarks/tools/ablation.py watch     # on a cluster with SLURM: keeps --workers jobs in the queue until all is done
    python benchmarks/tools/ablation.py stop      # cancels them, and frees their GPUs (after the watch is stopped)

Fifteen configurations (SWITCHES): "full", one with each switch off, "all_off" with all of them off (the agent is left with its loop and clingo), and
"model_only": no agent, one question to the model and one answer (tiger bench -c model); "model_syntax" is the same with the clingo reminder of the agent. Three
take the loop apart, with the same question asked for all the minutes of a run: "retry" (independent answers), "fix_errors" (the model reads the errors of
clingo), "fix_answers" (the wrong results too) and "fix_slow" (what is too slow too). The last three have a twin with "_ast", that reads the hints as well
(AST_HINTS on): the only difference of each pair. In a round every configuration does every problem once, with
the seed of the round: the same for all, so run by run they can be compared. ANALYZE never reasons (THINK_ANALYZE=off).

The queue is the folder results/ablation/<name>/claims/, on a disk all the workers see. A worker takes a run by making its folder there, and
touches it while it works; one not touched for STALE seconds was left by a worker that was killed, and is taken again from its start.
What is done is read from results/bench/*/runs.jsonl. So workers can come, go and be killed at any time: only the runs they were at are lost.

The next run starts as soon as the agent of the one before has ended, while clingo scores it. A run in which the model generated nothing is a fault
of the server, not a result: it is done again, up to TRIES times, and before every run the server must generate (else the model is loaded again)."""

import argparse
import json
import math
import os
import random
import re
import shutil
import signal
import statistics
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
PARTS = ("PLANNING", "TEMPLATES", "AST_HINTS", "TRIALS", "PYTHON_FIRST")  # the switches of the agent
NO_HINTS = ("PLANNING", "TEMPLATES", "TRIALS", "PYTHON_FIRST")  # a loop without the agent, that reads the hints: all off but AST_HINTS
SWITCHES = {"full": (), "no_planning": ("PLANNING",), "no_templates": ("TEMPLATES",), "no_hints": ("AST_HINTS",), "no_trials": ("TRIALS",), "no_python": ("PYTHON_FIRST",),
            "all_off": PARTS, "model_only": PARTS, "model_syntax": PARTS,
            "retry": PARTS, "fix_errors": PARTS, "fix_answers": PARTS, "fix_slow": PARTS,
            "fix_errors_ast": NO_HINTS, "fix_answers_ast": NO_HINTS, "fix_slow_ast": NO_HINTS}  # a configuration -> the switches it has off
ALONE = {"model_only": "model", "model_syntax": "model_syntax", "retry": "retry", "fix_errors": "fix_errors", "fix_answers": "fix_answers", "fix_slow": "fix_slow",
         "fix_errors_ast": "fix_errors", "fix_answers_ast": "fix_answers", "fix_slow_ast": "fix_slow"}  # those without the agent -> their configuration of the bench
PROBLEMS = ["ball_sort", "centered_door", "strawberry_vanilla", "beer_jugs", "fortress", "pipes"]  # three hard, three easy
SEEDS = [37859150, 1710750282, 1111177589, 829694911, 2115266838, 795754023, 765089959, 2072227072, 662618698, 2024664791,  # of the rounds, drawn at random once
         # rounds 11 to 30: for confirming on new runs what the first ten suggest
         995613194, 628986409, 493692109, 1661866911, 350545443, 1847591035, 148839491, 168958528, 1041115064, 598825585,
         575853712, 28367494, 1392369975, 398459028, 1051838323, 2015418150, 1308311894, 1217072921, 1693118800, 440005919]
REPEATED = "token repeat limit reached"  # what Ollama says of a model that goes on with the same tokens
TRIES = 3  # of a run that crashed or got nothing from the server
CORES = 10  # of a job of the cluster, as in ablation.sbatch: 4 for the clingo of the agent, 4 for that of the run being scored, 2 for Ollama and Python
LEAST_CORES = 5  # one run at a time, scored before the next one starts: one clingo of 4 threads, and the rest
LOOK = 5  # seconds between two looks of a worker at its runs
STALE = 600  # seconds without a sign of its worker after which a run is taken by another
SPARE = 45  # minutes on top of those of a run: its last encoding, its scoring
JOB = ROOT / "benchmarks" / "tools" / "slurm" / "ablation.sbatch"


# ---------------------------------------------------------------- the records


def label(name: str, job: tuple) -> str:
    """The label of the benchmark of a run: each has a folder of its own, also when two workers start in the same second."""
    round_, config, problem = job
    return f"{name}_{config}_r{round_}_{problem}"


def is_fault(record: dict) -> bool:
    """A run that says nothing of the agent: it crashed, or the model generated no token. Not one in which the model repeated itself
    until Ollama stopped it: that is a failure of the model, and with the same seed it does it again."""
    if REPEATED in str(record.get("error")):
        return False
    return record["outcome"] == "CRASH" or not record.get("stats", {}).get("generated")


def records(name: str) -> dict[tuple, list[dict]]:
    """The records of the campaign by (round, configuration, problem), in the order they were made."""
    found: dict[tuple, list[dict]] = {}
    for file in sorted((ROOT / "results" / "bench").glob(f"*-{name}_*/runs.jsonl")):
        for line in file.read_text(encoding="utf-8").splitlines():
            try:
                record = json.loads(line)
            except ValueError:  # another worker is writing it
                continue
            if made := re.fullmatch(f"{re.escape(name)}_({'|'.join(SWITCHES)})_r(\\d+)_{record['problem']}", record["label"]):
                found.setdefault((int(made[2]), made[1], record["problem"]), []).append(record | {"path": str(file.parent / record.get("folder", ""))})
    return found


def missing(args: argparse.Namespace) -> list[tuple]:
    """The runs still to do, in order: without a good record, and with fewer than TRIES faults. Round by round, so that what is
    done at any moment can be compared."""
    found = records(args.name)
    return [job for r in args.rounds for p in args.problems for c in args.configs
            if all(map(is_fault, found.get(job := (r, c, p), []))) and len(found.get(job, [])) < TRIES]


# ---------------------------------------------------------------- the queue


def folder(name: str) -> Path:
    """The logs of the campaign, its queue, and what it was made with."""
    path = ROOT / "results" / "ablation" / name
    (path / "claims").mkdir(parents=True, exist_ok=True)
    return path


def claim_of(name: str, job: tuple) -> Path:
    return folder(name) / "claims" / "{}_{}_{}".format(*job)


def is_stale(claim: Path) -> bool:
    """Its worker has given no sign for STALE seconds. By the clock of the disk, not of this machine."""
    clock = claim.parent.parent / f"clock_{os.uname().nodename}_{os.getpid()}"
    try:
        clock.touch()
        return clock.stat().st_mtime - claim.stat().st_mtime > STALE
    except FileNotFoundError:  # it was just freed
        return False
    finally:
        clock.unlink(missing_ok=True)


def take(name: str, job: tuple) -> bool:
    """Take a run for this worker: False when another has it. To make a folder, and to rename one, succeeds for one worker only."""
    claim = claim_of(name, job)
    if claim.exists() and is_stale(claim):
        try:
            left = claim.rename(claim.with_name(f"left_{claim.name}_{os.uname().nodename}_{os.getpid()}"))
        except OSError:
            return False
        shutil.rmtree(left, ignore_errors=True)
        say(f"{claim.name}: left by a worker that was killed, taken again")
    try:
        claim.mkdir()
    except FileExistsError:
        return False
    return True


def alive(name: str, job: tuple) -> None:
    """The sign that the worker of a run is at work."""
    try:
        os.utime(claim_of(name, job))
    except FileNotFoundError:
        pass


def give_back(name: str, job: tuple) -> None:
    try:
        claim_of(name, job).rmdir()
    except FileNotFoundError:  # this worker gave no sign for too long, and another took it
        pass


def free(args: argparse.Namespace) -> list[tuple]:
    """The runs still to do that no worker at work has."""
    return [job for job in missing(args) if not (c := claim_of(args.name, job)).exists() or is_stale(c)]


# ---------------------------------------------------------------- the server


def generates(llm, last: int = 3) -> bool:
    """The server generates (its speed is logged); an Ollama model that hangs is unloaded, and asked again."""
    import httpx
    if llm.provider != "ollama":
        return True
    ask = {"model": llm.model, "prompt": "Write a long text about rivers.", "stream": False, "think": False, "options": {"num_ctx": llm.num_ctx, "num_predict": 200}}
    url = llm.base_url.rstrip("/").removesuffix("/v1") + "/api/generate"
    for _ in range(last):
        try:
            answer = httpx.post(url, headers=llm._headers(), json=ask, timeout=120)
            answer.raise_for_status()
            found = answer.json()
            say(f"{llm.base_url}: {llm.model} at {found['eval_count'] / found['eval_duration'] * 1e9:.0f} tokens/s")
            return True
        except (httpx.HTTPError, KeyError, ValueError) as e:
            say(f"{llm.base_url} does not generate ({type(e).__name__}): the model is loaded again")
        try:
            httpx.post(url, headers=llm._headers(), json={"model": llm.model, "keep_alive": 0}, timeout=30)
        except httpx.HTTPError:
            pass
        time.sleep(10)
    return False


# ---------------------------------------------------------------- a worker


def say(text: str) -> None:
    print(time.strftime("%d %H:%M:%S"), text, flush=True)


def settings(config: str, round_: int) -> dict[str, str]:
    """The environment of a benchmark: what is said here wins over the .env."""
    switches = {name: "off" if name in SWITCHES[config] else "on" for name in PARTS}
    return os.environ | switches | {"THINK_ANALYZE": "off", "MAX_ATTEMPTS": "0", "TEMPERATURE": "0.6", "SEED": str(SEEDS[round_ - 1])}


@dataclass
class Work:
    """A run at work: its tiger bench."""

    job: tuple
    process: subprocess.Popen
    log: Path
    start: float
    known: int  # the records of the run before it
    old: set[Path]  # the histories of the run before it

    def agent_ended(self) -> bool:
        """The agent is over, the LLM is free: what is left (the last encoding, the scoring) is of clingo."""
        return any('"kind": "end"' in h.read_text(encoding="utf-8", errors="replace") for h in histories(self.log.stem, self.job) - self.old)


def histories(name: str, job: tuple) -> set[Path]:
    """What the agent did in each time a run was made (label: name)."""
    return set((ROOT / "results" / "bench").glob(f"*-{name}/{job[2]}/run1/*/history.jsonl"))


def begin(args: argparse.Namespace, workers: Path | None, job: tuple) -> Work:
    round_, config, problem = job
    name = label(args.name, job)
    command = [sys.executable, "cli.py", "bench", "-c", ALONE.get(config, "agent"), "-p", problem, "--runs", "1", "--minutes", f"{args.minutes:g}", "--n-step", "1",
               "--model", args.model, "--label", name]
    command += (["--workers", str(workers)] if workers else []) + (["--env", str(args.env.resolve())] if args.env else [])
    log, start, old = folder(args.name) / f"{name}.log", time.time(), histories(name, job)
    with open(log, "a", encoding="utf-8") as out:
        process = subprocess.Popen(command, cwd=ROOT, env=settings(config, round_), stdout=out, stderr=subprocess.STDOUT)
    return Work(job, process, log, start, len(records(args.name).get(job, [])), old)


def end(args: argparse.Namespace, work: Work) -> None:
    """A run whose benchmark is over: its result said, its claim given back."""
    give_back(args.name, work.job)
    found = records(args.name).get(work.job, [])
    said = "round {}, {}, {}".format(*work.job)
    if len(found) == work.known:
        sys.exit(f"{said}: no record of the run, see {work.log}")
    last = found[-1]
    say(f"{said}: " + ("nothing from the server, or crashed: to be done again" if is_fault(last) else f"{last['correct']}/{last['total']} instances in {last['seconds'] / 60:.0f} minutes"))


def run(args: argparse.Namespace) -> None:
    """A worker: takes a run at a time until none is free, or until its --hours are over."""
    from core.llm import LLM
    from run import load_settings
    from support import workers as workers_of
    signal.signal(signal.SIGTERM, lambda *_: sys.exit("stopped: what it was at goes back to the queue"))
    begun = time.time()
    load_settings(args.env)
    llm, workers = LLM.from_env(), None
    llm.model = args.model
    if args.server:
        workers = folder(args.name) / f"workers_{os.uname().nodename}_{os.getpid()}.json"
        workers.write_text(json.dumps({"workers": [{"url": args.server} | ({"token": args.token} if args.token else {})]}))
    server = workers_of.load(workers, llm).llms[0]
    commit = subprocess.run(["git", "describe", "--always", "--dirty"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    said = {"commit": commit, "model": args.model, "minutes": args.minutes, "seeds": SEEDS, "node": os.uname().nodename, "job": os.getenv("SLURM_JOB_ID", ""),
            "gpu": os.getenv("ABLATION_GPU", ""), "server": server.base_url}
    with open(folder(args.name) / "workers.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps({"time": time.strftime("%Y-%m-%d %H:%M:%S")} | said) + "\n")
    say(f"a worker on {server.base_url}, code {commit}: {len(missing(args))} runs to do, {len(free(args))} free")
    at_work: list[Work] = []
    try:
        while True:
            for work in list(at_work):
                if work.process.poll() is not None:
                    at_work.remove(work)
                    end(args, work)
                elif time.time() - work.start > 60 * (args.minutes + 2 * SPARE):
                    sys.exit(f"{work.log}: it does not end")
                else:
                    alive(args.name, work.job)
            over = args.hours and time.time() - begun > 3600 * args.hours - 60 * (args.minutes + SPARE)
            if all(work.agent_ended() for work in at_work) and len(at_work) < (2 if args.cores >= CORES else 1):
                job = None if over else next((j for j in free(args) if take(args.name, j)), None)
                if job:
                    try:
                        if not generates(server):
                            sys.exit("the server does not generate")
                        at_work.append(begin(args, workers, job))
                    except BaseException:
                        give_back(args.name, job)
                        raise
                    say("round {}, {}, {}".format(*job))
                elif not at_work:
                    break
            time.sleep(LOOK)
    finally:
        for work in at_work:  # stopped here: these go back to the queue
            work.process.terminate()  # its sessions end with it
            work.process.wait()
            give_back(args.name, work.job)
        if workers:
            workers.unlink(missing_ok=True)
    left = missing(args)
    say(f"{len(left)} runs left, of other workers or for the next one" if left else "ALL DONE")
    if left and over:
        sys.exit(75)  # its time is over: the job goes back to the queue of SLURM


# ---------------------------------------------------------------- the watch, on a cluster


def jobs_of(name: str) -> list[str]:
    """The state of the jobs of the campaign: PENDING, RUNNING..."""
    found = subprocess.run(["squeue", "-h", "-r", "-u", os.environ["USER"], "-n", f"tiger-{name}", "-o", "%T"], capture_output=True, text=True, timeout=120)
    found.check_returncode()
    return found.stdout.split()


def cancel(name: str, *options: str) -> None:
    """Take the jobs of the campaign, and no other, out of SLURM: their GPUs are free at once."""
    subprocess.run(["scancel", "-u", os.environ["USER"], "-n", f"tiger-{name}", *options], check=True, capture_output=True, text=True, timeout=120)


def stop(args: argparse.Namespace) -> None:
    """Free all the campaign has on the cluster. The runs at work are lost, and made again by the next watch; those done stay."""
    states = jobs_of(args.name)
    if states:
        cancel(args.name)
    say(f"{len(states)} jobs of {args.name} cancelled")


def watch(args: argparse.Namespace) -> None:
    """Keep as many jobs as --workers in the queue of SLURM, never more than the runs nobody is at. SLURM starts each as soon as a GPU is
    free; one that was killed is replaced. It uses no GPU, and can be stopped and started again."""
    options = [f"--job-name=tiger-{args.name}", f"--cpus-per-task={args.cores}", *([f"--gres={args.gres}"] if args.gres else []), *([f"--qos={args.qos}"] if args.qos else [])]
    passed = ["--name", args.name, "--model", args.model, "--minutes", f"{args.minutes:g}", "--rounds", ",".join(map(str, args.rounds)),
              "--configs", ",".join(args.configs), "--problems", ",".join(args.problems), "--cores", str(args.cores)]
    before, in_vain, known = "", 0, sum(map(len, records(args.name).values()))
    while todo := missing(args):
        try:
            states = jobs_of(args.name)
            made = sum(map(len, records(args.name).values()))
            in_vain, known = (0 if made > known else in_vain), made
            waiting = len(states) - states.count("RUNNING")
            if in_vain >= 3 * args.workers:
                say(f"{in_vain} jobs given and no run made: see the logs of the jobs. Tried again in half an hour")
                time.sleep(1800)
                in_vain = 0
            for _ in range(min(args.workers - len(states), len(free(args)) - waiting)):  # a job for each run that nobody has
                subprocess.run(["sbatch", *options, str(JOB), *passed], cwd=ROOT, check=True, capture_output=True, text=True, timeout=120)
                in_vain += 1
            states = jobs_of(args.name)
            total = len(args.rounds) * len(args.configs) * len(args.problems)
            now = f"{total - len(todo)}/{total} runs done; GPUs at work: {states.count('RUNNING')}, jobs waiting: {len(states) - states.count('RUNNING')}"
            if now != before:
                say(now)
                before = now
        except (subprocess.SubprocessError, OSError) as e:  # SLURM is busy, or down: asked again
            say(f"SLURM: {getattr(e, 'stderr', '') or e!r}".strip())
        time.sleep(args.every)
    try:
        cancel(args.name, "--state=PENDING")  # no run is left for them; those running end by themselves
    except (subprocess.SubprocessError, OSError) as e:
        say(f"the jobs still waiting were not cancelled: {getattr(e, 'stderr', '') or e!r}".strip())
    say("ALL DONE")
    status(args)


# ---------------------------------------------------------------- the results


def difference(pairs: dict[str, list[float]]) -> tuple[float, float] | None:
    """The mean difference (every problem weighs the same) and its 95% margin, from the differences of the paired runs of each problem.
    The margin needs two pairs of every problem."""
    if not pairs or any(len(d) < 2 for d in pairs.values()):
        return None
    spread = math.sqrt(sum(statistics.variance(d) / len(d) for d in pairs.values())) / len(pairs)
    return statistics.mean(statistics.mean(d) for d in pairs.values()), 2.06 * spread  # Student's t with about 24 degrees (6 problems x 5 runs)


def good_runs(name: str) -> dict[tuple, dict]:
    """(configuration, problem, round): its first good run."""
    return {(c, p, r): next(x for x in found if not is_fault(x)) for (r, c, p), found in records(name).items() if not all(map(is_fault, found))}


def status(args: argparse.Namespace) -> None:
    """For each configuration: instances right by problem, the mean over the problems, the difference from full with its margin, the speed."""
    good = good_runs(args.name)
    faults = sum(sum(map(is_fault, found)) for found in records(args.name).values())
    if not good:
        return print(f"no run of {args.name} yet ({faults} not counted)")
    share = {key: r["correct"] / r["total"] for key, r in good.items()}
    problems = [p for p in args.problems if any(key[1] == p for key in good)]
    print("| configuration | runs | " + " | ".join(problems) + " | mean % | difference from full (points) | tokens/s |\n|" + "---|" * (len(problems) + 5))
    for config in SWITCHES:
        mine = {key: r for key, r in good.items() if key[0] == config and key[1] in problems}
        if not mine:
            continue
        cells = []
        for p in problems:
            rs = [r for key, r in sorted(mine.items()) if key[1] == p]
            cells.append(f"{sum(r['correct'] for r in rs)}/{sum(r['total'] for r in rs)}" if rs else "-")
        means = [statistics.mean(v) for p in problems if (v := [share[key] for key in mine if key[1] == p])]
        pairs = {p: [share[key] - share["full", p, key[2]] for key in mine if key[1] == p and ("full", p, key[2]) in share] for p in problems}
        found = difference(pairs) if config != "full" else None
        said = "-" if not found else f"{100 * found[0]:+.0f} ± {100 * found[1]:.0f}" + ("" if abs(found[0]) > found[1] else " (may be chance)")
        steps = [s for r in mine.values() for s in r["stats"].get("steps", {}).values()]
        seconds = sum(s.get("llm_s", 0) for s in steps)
        speed = f"{sum(s.get('generated', 0) for s in steps) / seconds:.0f}" if seconds else "-"
        print(f"| {config} | {len(mine)} | " + " | ".join(cells) + f" | {100 * statistics.mean(means):.0f} | {said} | {speed} |")
    print(f"\n{len(good)} runs; {faults} not counted (crashed, or nothing from the server)")


# ---------------------------------------------------------------- the effects, problem by problem


STEPS = {"planning": ("full", "no_planning"), "templates": ("full", "no_templates"), "hints": ("full", "no_hints"), "trials": ("full", "no_trials"),
         "all four": ("full", "all_off"), "agent": ("all_off", "fix_answers"), "answers": ("fix_answers", "fix_errors"),
         "errors": ("fix_errors", "retry"), "retrying": ("retry", "model_syntax"), "syntax": ("model_syntax", "model_only"),
         "slow told": ("fix_slow", "fix_answers"), "hints, errors": ("fix_errors_ast", "fix_errors"), "hints, answers": ("fix_answers_ast", "fix_answers"),
         "hints, slow": ("fix_slow_ast", "fix_slow")}  # a part -> with it, without it
FLIPS = 10000  # random changes of sign, for the problems together
ACTS = ("planning", "templates", "hints", "trials")
CAUSES = ("unsat", "rejection", "admission", "explosion", "shrink")  # what AST_HINTS adds to the run of an encoding (support/runner.py)
FAILURES = ("right", "wrong", "slow", "none")


def effects(args: argparse.Namespace) -> None:
    """What each part changes on each problem (points, with it less without it, paired by round), whether it is more than chance, and how
    the runs of each configuration end there."""
    good = good_runs(args.name)
    share = {key: r["correct"] / r["total"] for key, r in good.items() if key[2] in args.rounds}
    problems = [p for p in args.problems if any(key[1] == p for key in share)]
    pairs = {part: {p: found for p in problems if (found := [share[a, p, r] - share[b, p, r] for r in args.rounds if (a, p, r) in share and (b, p, r) in share])}
             for part, (a, b) in STEPS.items() if a in args.configs and b in args.configs}
    pairs = {part: found for part, found in pairs.items() if found}
    if not pairs:
        return print(f"no two runs of {args.name} to compare yet")
    chance = {(part, p): sign_test(d) for part, found in pairs.items() for p, d in found.items()}
    sure = discoveries(chance)
    print("Points, with the part less without it: above 0 it helps. In brackets: the pairs of runs that differ, of how many.\n")
    print("| problem | " + " | ".join(pairs) + " |\n|" + "---|" * (len(pairs) + 1))
    for p in problems:
        cells = [f"{100 * statistics.mean(found[p]):+.0f}" + ("**" if (part, p) in sure else "*" if chance[part, p] <= 0.05 else "")
                 + f" ({sum(map(bool, found[p]))}/{len(found[p])})" if p in found else "-"
                 for part, found in pairs.items()]
        print(f"| {p} | " + " | ".join(cells) + " |")
    print("| **mean** | " + " | ".join(f"{100 * statistics.mean(statistics.mean(d) for d in found.values()):+.0f}" for found in pairs.values()) + " |")
    print("| **some effect somewhere, p** | " + " | ".join(f"{somewhere(found):.3f}" for found in pairs.values()) + " |")
    print("\n\\*: p <= 0.05 alone (one cell in twenty has it by chance); \\*\\*: it holds among all the cells (Benjamini-Hochberg, 5%). Exact sign-flip test on the "
          "pairs: with fewer than 6 it cannot give 0.05, whatever the difference. The last row: whether the part changes anything on any problem, also when it "
          "helps some and harms others; where few pairs differ it stays high, whatever the difference.")
    print("\nThe least likely by chance:")
    for part, p in sorted(chance, key=chance.get)[:10]:
        print(f"- {p}, {part}: {100 * statistics.mean(pairs[part][p]):+.0f} points, p = {chance[part, p]:.4f}")
    if full := {p: [acted(r) for key, r in good.items() if key in share and key[:2] == ("full", p)] for p in problems if any(key[:2] == ("full", p) for key in share)}:
        print("\nRuns of full in which each part did something: planning, a plan made; templates, one applied in an encoding; hints, a cause found for an "
              "encoding that was not right; trials, a program the model tried saved as an encoding. Where a part did nothing, its difference is most likely noise.\n")
        print("| problem | " + " | ".join(ACTS) + " |\n|" + "---|" * (len(ACTS) + 1))
        for p, runs in full.items():
            print(f"| {p} | " + " | ".join(f"{sum(part in r for r in runs)}/{len(runs)}" for part in ACTS) + " |")
    print("\nHow the instances end, %: right / wrong result / too slow / no program that runs\n")
    configs = [c for c in SWITCHES if c in args.configs and any(key[0] == c for key in share)]
    print("| problem | " + " | ".join(configs) + " |\n|" + "---|" * (len(configs) + 1))
    for p in problems:
        print(f"| {p} | " + " | ".join(ends([r for key, r in good.items() if key in share and key[:2] == (c, p)]) for c in configs) + " |")


def acted(record: dict) -> set[str]:
    """The parts (ACTS) that did something in a run, from what it left in its folder."""
    def all_of(kind: str) -> list[dict]:
        return [json.loads(f.read_text(encoding="utf-8")) for f in (Path(record["path"]) / kind).glob("encoding_*.json")]
    encodings = all_of("encodings")
    did = {"planning": "PLAN" in record.get("stats", {}).get("steps", {}), "templates": record.get("templates", 0) > 0 or any(e.get("templates") for e in encodings),
           "hints": any(map(hints_of, all_of("runs"))), "trials": any(e.get("trial") for e in encodings)}
    return {part for part, yes in did.items() if yes}


KINDS = {"syntax": "", "unsafe": r"which gives no value|no condition of the body has it", "never true": r"(is a constant|are constants), not|has no rule and no fact|"
         r"never true here|matches no atom|no facts of an instance", "doubtful": r"this choice |a choice of at least|equal tuples once|first term of its tuple",
         "endless": r"^nothing limits", "heavy": r"which a choice decides"}  # a kind of cause -> what its text has (core/causes.py and the files after it)


def hints_of(run: dict) -> set[str]:
    """The kinds of hints said of the run of an encoding (runs/encoding_K.json): those of CAUSES, and those of the causes (KINDS; a cause of
    an encoding clingo refuses that is of no other kind is of its syntax)."""
    texts = list(run.get("causes") or []) + [c for i in (run.get("instances") or {}).values() for c in i.get("causes") or []]
    found = {next((kind for kind, has in KINDS.items() if has and re.search(has, text)), "syntax") for text in texts}
    shown = {"unsat": bool(run.get("unsat")), "rejection": bool((run.get("rejection") or {}).get("kind")), "admission": bool((run.get("admission") or {}).get("kind")),
             "explosion": bool((run.get("explosion") or {}).get("chain")), "shrink": bool(run.get("shrink"))}  # as support/runner.py report and the agent show them
    return found | {cause for cause, yes in shown.items() if yes}


def hints(args: argparse.Namespace) -> None:
    """For each configuration: of the encodings that were run, how many had a hint of each kind, and in how many of these the encoding
    after it in the same run had it no more. It needs no model: it reads what the runs left."""
    said: dict[str, dict] = {}
    for (config, _, r), record in good_runs(args.name).items():
        if r not in args.rounds or config not in args.configs:
            continue
        files = sorted((Path(record["path"]) / "runs").glob("encoding_*.json"), key=lambda f: int(f.stem.split("_")[1]))
        kinds = [hints_of(json.loads(f.read_text(encoding="utf-8"))) for f in files]
        mine = said.setdefault(config, {"encodings": 0, "runs": 0, "with": {}, "gone": {}, "followed": {}})
        mine["encodings"], mine["runs"] = mine["encodings"] + len(kinds), mine["runs"] + 1
        for k, found in enumerate(kinds):
            for kind in found:
                mine["with"][kind] = mine["with"].get(kind, 0) + 1
                if k + 1 < len(kinds):
                    mine["followed"][kind] = mine["followed"].get(kind, 0) + 1
                    mine["gone"][kind] = mine["gone"].get(kind, 0) + (kind not in kinds[k + 1])
    if not said:
        return print(f"no run of {args.name} with its folder yet")
    names = [*KINDS, *CAUSES]
    print("Encodings with a hint of each kind; in brackets, of those followed by another encoding in the run, how many had it no more.\n")
    print("| configuration | runs | encodings | " + " | ".join(names) + " |\n|" + "---|" * (len(names) + 3))
    for config in (c for c in SWITCHES if c in said):
        mine = said[config]
        cells = [f"{mine['with'].get(kind, 0)}" + (f" ({mine['gone'].get(kind, 0)}/{mine['followed'][kind]})" if mine["followed"].get(kind) else "") for kind in names]
        print(f"| {config} | {mine['runs']} | {mine['encodings']} | " + " | ".join(cells) + " |")


def ends(runs: list[dict]) -> str:
    """The instances of some runs by how they end (FAILURES), in %."""
    found = [end_of(i) for r in runs for i in r["instances"].values()]
    return " / ".join(f"{100 * found.count(kind) / len(found):.0f}" for kind in FAILURES) if found else "-"


def end_of(instance: dict) -> str:
    """How a scored instance ends: right, slow (stopped by the time limits), none (no program, or one clingo does not run), wrong."""
    got, note = str(instance["got"]), str(instance.get("note") or "")
    if instance["correct"]:
        return "right"
    if got.startswith("UNKNOWN") or re.match(r"(grounding|solving) over", note):
        return "slow"
    return "none" if got in ("NO PROGRAM", "ERROR", "CRASH") else "wrong"


def sign_test(found: list[float]) -> float:
    """The probability of a mean at least this far from 0 were the two of each pair the same: over all the changes of sign."""
    moved = [d for d in found if d]
    sums = [0.0]
    for d in moved:
        sums = [s + x for s in sums for x in (d, -d)]
    return sum(abs(s) >= abs(sum(moved)) - 1e-9 for s in sums) / len(sums)


def somewhere(found: dict[str, list[float]]) -> float:
    """The probability of effects this large on the problems (the sum of the squares of their means), were there none on any."""
    dice, moved = random.Random(0), [d for d in found.values() if any(d)]

    def size(signs) -> float:
        return sum((sum(x * signs() for x in d) / len(d)) ** 2 for d in moved)
    real = size(lambda: 1)
    return (1 + sum(size(lambda: 1 if dice.random() < 0.5 else -1) >= real - 1e-12 for _ in range(FLIPS))) / (1 + FLIPS)


def discoveries(chance: dict, rate: float = 0.05) -> set:
    """Those that hold among all (Benjamini-Hochberg)."""
    ranked = sorted(chance, key=chance.get)
    last = max((n for n, key in enumerate(ranked, 1) if chance[key] <= rate * n / len(ranked)), default=0)
    return set(ranked[:last])


# ---------------------------------------------------------------- the command line


def arguments(given: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=("run", "status", "effects", "hints", "watch", "stop"))
    parser.add_argument("--name", default="ablation", help="of the campaign: another name starts another one (default: ablation)")
    parser.add_argument("--model", default="qwen3.8:27b")
    parser.add_argument("--minutes", type=float, default=30, help="of a run (default: 30)")
    parser.add_argument("--rounds", default="1,2,3,4,5", help=f"which, from 1 to {len(SEEDS)} (default: 1,2,3,4,5)")
    parser.add_argument("--configs", default=",".join(SWITCHES), help="default: " + ",".join(SWITCHES))
    parser.add_argument("--problems", default=",".join(PROBLEMS), help="default: " + ",".join(PROBLEMS))
    parser.add_argument("--server", help="run: the URL of the Ollama server (default: that of the .env)")
    parser.add_argument("--token", default="", help="run: the key of --server: '$NAME', read from the environment or the .env")
    parser.add_argument("--env", type=Path, help="run: the .env file (default: tigerASP's)")
    parser.add_argument("--hours", type=float, default=0, help="run: takes no run that could end after these (default: 0, no limit)")
    parser.add_argument("--workers", type=int, default=4, help="watch: the GPUs to use at once, when they are free (default: 4)")
    parser.add_argument("--cores", type=int, default=CORES, help=f"of a job (default: {CORES}). Below {CORES}, and not below {LEAST_CORES}, a worker scores a run before it "
                        "starts the next one: the same results with fewer cores, but the GPU waits")
    parser.add_argument("--max-cpus", type=int, default=0, help="watch: the cores all its jobs may ask together, --cores each: it lowers --workers when they do not fit "
                        "(default: 0, no limit)")
    parser.add_argument("--gres", default="", help="watch: the GPU of each job (default: that of ablation.sbatch); the same for a whole campaign")
    parser.add_argument("--qos", default="", help="watch: the QoS of the jobs")
    parser.add_argument("--every", type=float, default=60, help="watch: seconds between two looks (default: 60)")
    args = parser.parse_args(given)
    args.rounds, args.configs, args.problems = [int(r) for r in args.rounds.split(",")], args.configs.split(","), args.problems.split(",")
    if unknown := [c for c in args.configs if c not in SWITCHES] + [r for r in args.rounds if not 1 <= r <= len(SEEDS)]:
        parser.error(f"unknown: {unknown}")
    if not re.fullmatch(r"[A-Za-z0-9-]+", args.name):
        parser.error("--name: letters, digits and - only")
    if args.cores < LEAST_CORES:
        parser.error(f"--cores: at least {LEAST_CORES}, or clingo is slower and its time limits mean something else")
    if args.max_cpus:
        if args.max_cpus < args.cores:
            parser.error(f"--max-cpus: a job asks {args.cores} (--cores)")
        args.workers = min(args.workers, args.max_cpus // args.cores)
    return args


if __name__ == "__main__":
    asked = arguments()
    try:
        {"run": run, "status": status, "effects": effects, "hints": hints, "watch": watch, "stop": stop}[asked.command](asked)
    except KeyboardInterrupt:
        sys.exit("stopped: the same command goes on from here")
