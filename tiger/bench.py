"""Kilo on the benchmark problems (benchmarks/problems): a folder made from each problem, Kilo on it, the hidden instances
scored at the end. The arms: kilo-bare (clingo only), kilo with TIGER_TEMPLATES=off, kilo. TIGER_SUBMIT=1: the agent
may submit on half of the hidden instances (tiger/submit.py), and the other half scores; TIGER_ISOLATED=1:
tiger/isolated.py.

A problem folder has problem.md, meta.yaml (output: [...], score: checker | derby | none), instances/*.lp (example.lp
and the others), and for each instance what it must give: NAME.expected (the official solution: exactly one answer
set, or UNSAT), else the answer sets of reference.lp, else the contest's checker (NAME.in, convert.py,
checker.py or check.py). The tree:

    problem.md          the problem's text, with its interface: the input predicates of the instances' facts, the
                        output of meta.yaml
    examples/           example.lp and the smallest and the largest instance (preferring those with .expected), as
                        bench.py chooses its seen instances; an instance nothing scores is left out
    holdout/            the other instances: never shown to the agent, scored at the end
    judge.py, .judge/   for a problem scored by the contest's checker: the judge of its examples (checks.py), with a
                        copy of the checker, convert.py and the contest's inputs (not the problem's folder)

Each expectation says what the problem's criterion says: `all: [the official solution]` or `sat: false`; the
reference's answer sets (`all` when they are at most REFERENCE_ALL, else some of them in `contains` and their least
number in `models`); `judge: judge.py NAME` for the checker. With instances/NAME.best (lines `label: number`, as the
checker prints the cost, the first criterion first, lower better; `margin: 1%` raises each bound by that much), an
answer the checker accepts fails when it costs more than that best known (an example then gets the holdout's time): only the best solution scores, as in a contest that gives the point to the best answer. A
judge does not require the optimum to be proven: on a timeout, the best answer set found is judged. A problem scored
on its derby is left out.

Results in results/tiger-bench/<time>-<label>/: summary.md, runs.jsonl, and the folder of every run (Kilo's events,
the attempts, the calls to tiger, the submissions).
"""

import json
import re
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import yaml

from tiger import asp, attempts, checks, context, isolated, submit, template_use, texts
from tiger.node import ATTEMPT_FOLDER, ATTEMPTS, CONVERSATIONS, EXAMPLES, HOLDOUT, Node

PROBLEMS = Path(__file__).resolve().parent.parent / "benchmarks" / "problems"
RESULTS = Path(__file__).resolve().parent.parent / "results" / "tiger-bench"
SEEN = 2  # instances shown with the example: the smallest and the largest
REFERENCE_MODELS = 50  # answer sets of the reference enumerated
REFERENCE_ALL = 10  # with at most this many, the expectation lists them all
REFERENCE_TIMEOUT = 60.0
HOLDOUT_TIMEOUT = 180  # seconds (wall clock) per clingo call on a holdout instance; each instance's time is kept
# (Run.holdout_times), so a lower limit, or a cactus plot, is computed after
JUDGE_FOLDER = ".judge"
SESSION_DONE_ENV = "TIGER_BENCH_SESSION_DONE"  # a file: a line added when a run's sessions end, before its scoring
HOLDOUT_ONLY = "h_"  # instances named h_*: never shown as examples (added to make the holdout larger)
LEFT_OUT: dict[str, str] = {}  # criteria tiger cannot score: none now

DERBY_JUDGE = '''"""The judge of {problem}: many orders are optimal, so an answer is right when its order of the instances is
one (every instance at one of the positions 1..n) whose entertainment equals the optimum, that of the official
solution (in .judge/instances/<instance>.optimum). The atoms of an answer set on stdin, the instance as the argument;
exit 0 when right (written by tiger bench, from the definition in the problem's text)."""
import re, sys
from pathlib import Path

FOLDER = Path(__file__).resolve().parent / ".judge"


def entertainment(facts: str, order: list) -> int:
    """2 points each time the set of leaders changes after an instance (i > 1), 1 each time the set of the last."""
    scores = {{(i, t): int(s) for i, t, s in re.findall(r"score\\((\\w+),(\\w+),(\\d+)\\)", facts)}}
    solvers = sorted({{t for _, t in scores}})
    total, points, before = dict.fromkeys(solvers, 0), 0, None
    for k, instance in enumerate(order):
        for t in solvers:
            total[t] += scores.get((instance, t), 0)
        high, low = max(total.values()), min(total.values())
        now = ({{t for t in solvers if total[t] == high}}, {{t for t in solvers if total[t] == low}})
        if k > 0:
            points += 2 * (now[0] != before[0]) + (now[1] != before[1])
        before = now
    return points


def order_of(atoms: list, instances: set):
    """The instances by position, or why the atoms are not an order of them."""
    at = [re.fullmatch(r"position\\((\\w+),(\\d+)\\)\\.?", a) for a in atoms if a.startswith("position(")]
    if not all(at):
        return "a position atom is not position(I,P)"
    places = {{}}
    for m in at:
        places.setdefault(m.group(1), []).append(int(m.group(2)))
    n = len(instances)
    if set(places) != instances or any(len(p) != 1 for p in places.values()) \\
            or sorted(p[0] for p in places.values()) != list(range(1, n + 1)):
        return f"not one position in 1..{{n}} for each of the {{n}} instances, each position used once"
    return sorted(places, key=lambda i: places[i][0])


if __name__ == "__main__":
    if sys.argv[1] == "--facts":
        print("an input of your own cannot be judged: the optimum of its entertainment is not known")
        sys.exit(2)
    instance = sys.argv[1]
    facts = (FOLDER / "instances" / f"{{instance}}.lp").read_text()
    instances = set(re.findall(r"score\\((\\w+),", facts))
    order = order_of([line.strip() for line in sys.stdin if line.strip()], instances)
    if isinstance(order, str):
        print(order)
        sys.exit(1)
    got, best = entertainment(facts, order), int((FOLDER / "instances" / f"{{instance}}.optimum").read_text())
    if got == best:
        sys.exit(0)
    print(f"the entertainment of the order is {{got}}, the optimum is {{best}}")
    sys.exit(1)
'''

JUDGE = '''"""The contest's checker of {problem}, as tiger's judge: the atoms of an answer set on stdin, one per line; the
instance as the argument. Exit 0 when the checker accepts it (written by tiger bench)."""
import importlib.util, subprocess, sys, tempfile
from pathlib import Path

FOLDER = Path(__file__).resolve().parent / ".judge"  # the checker, convert.py and the contest's inputs
atoms = [line.strip() for line in sys.stdin if line.strip()]
spec = importlib.util.spec_from_file_location("convert", FOLDER / "convert.py")
convert = importlib.util.module_from_spec(spec)
spec.loader.exec_module(convert)
if sys.argv[1] == "--facts":  # an input of the agent's own, as facts: no best known; exit 2 when it cannot be judged
    instance = None
    try:
        given = convert.input_text(Path(sys.argv[2]).read_text())
    except Exception as e:
        print(f"the facts are not an input of this problem: {{e}}")
        sys.exit(2)
else:
    instance = sys.argv[1]
    given = (FOLDER / "instances" / f"{{instance}}.in").read_text()
try:
    answer = convert.answer(atoms, given)
except Exception as e:
    print(f"the answer set cannot be written in the contest's output format: {{e!r}}")
    sys.exit(1)
with tempfile.TemporaryDirectory() as work:
    if (FOLDER / "check.py").exists():
        (Path(work) / "in").write_text(given)
        (Path(work) / "out").write_text(answer)
        command, stdin = [sys.executable, "-W", "ignore", str(FOLDER / "check.py"), f"{{work}}/in", f"{{work}}/out"], ""
    else:
        command, stdin = [sys.executable, "-W", "ignore", str(FOLDER / "checker.py"), "--quiet"], given.rstrip("\\n") + "\\n" + answer
    result = subprocess.run(command, cwd=work, input=stdin, capture_output=True, text=True, timeout=110)
printed = result.stdout.strip().splitlines()
if result.returncode == 0 and printed and (printed[-1].strip().startswith("CORRECT") or printed[-1].strip() == "OK"):
    best = FOLDER / "instances" / f"{{instance}}.best"
    if instance is None or not best.exists():
        sys.exit(0)
    # the best known: "label: number" lines, the first the most important, lower better; the checker prints the same.
    # "margin: 1%": each bound that much higher (the time and the load of a machine change what a search reaches)
    lines = [(k.strip(), v.strip()) for k, v in (l.split(":", 1) for l in best.read_text().splitlines() if ":" in l)]
    margin = next((float(v.rstrip("%")) / 100 for k, v in lines if k == "margin"), 0.0)
    wanted = [(k, float(v)) for k, v in lines if k != "margin"]
    said = {{k.strip(): v.strip() for k, v in (l.split(":", 1) for l in printed if ":" in l)}}
    try:
        mine = [float(said[k]) for k, _ in wanted]
    except (KeyError, ValueError):
        print(f"the checker accepts it, but does not print its cost ({{', '.join(k for k, _ in wanted)}})")
        sys.exit(1)
    if mine <= [v * (1 + margin) for _, v in wanted]:
        sys.exit(0)
    show = lambda values: ", ".join(f"{{k}} {{v:g}}" for (k, _), v in zip(wanted, values))
    print(f"valid, but not as good as the best known: {{show(mine)}}, where the best known is {{show(v for _, v in wanted)}}"
          f" (the first counts first; lower is better; a margin of {{margin:.0%}}): only the best solution scores")
    sys.exit(1)
print(((result.stdout + result.stderr).strip())[-500:] or f"checker exit code {{result.returncode}}")
sys.exit(1)
'''


class LeftOut(ValueError):
    """A problem that tiger cannot score."""


def problems(folder: Path = PROBLEMS) -> list[Path]:
    return sorted(d for d in folder.iterdir() if (d / "meta.yaml").exists() and (d / "problem.md").exists())


def seen_instances(folder: Path) -> list[Path]:
    """The smallest and the largest instance (by the size of their facts), preferring those with an official
    solution: as bench.py chooses them."""
    given = sorted(f for f in (folder / "instances").glob("*.lp") if f.stem != "example"
                   and not f.stem.startswith(HOLDOUT_ONLY))
    solved = [f for f in given if f.with_suffix(".expected").exists()] or given
    by_size = sorted(solved, key=lambda f: (f.stat().st_size, f.name))
    if not by_size:
        return []
    return sorted({by_size[0], by_size[-1]} if len(by_size) > 1 and SEEN > 1 else set(by_size[:SEEN]),
                  key=lambda f: f.name)


def input_signatures(files: list[Path]) -> list[str]:
    found = set()
    for f in files:
        for atom in asp.parse_atoms(f.read_text()):
            name, arity = asp.predicate(atom)
            found.add(f"{name}/{arity}")
    return sorted(found)


def facts_of(atoms) -> str:
    return " ".join(f"{a}." for a in sorted(atoms))


def expectation(folder: Path, meta: dict, instance: Path) -> dict | None:
    """What the instance must give, by the problem's criterion; None when nothing says it (no .expected, no
    reference, no checker): the instance is left out."""
    score = meta.get("score", "")
    if score in LEFT_OUT:
        raise LeftOut(f"{folder.name}: {LEFT_OUT[score]}")
    if score == "checker" and instance.with_suffix(".in").exists():
        return {"judge": f"judge.py {instance.stem}"}
    if score == "derby":  # many optimal orders: the judge compares the entertainment with the official one
        return {"judge": f"judge.py {instance.stem}"} if instance.with_suffix(".expected").exists() else None
    expected = instance.with_suffix(".expected")
    if expected.exists():
        atoms = [a for a in expected.read_text().replace(".", " ").split() if a]
        return {"sat": False} if atoms == ["UNSAT"] else {"all": [facts_of(atoms)]}
    reference = folder / "reference.lp"
    if not reference.exists():
        return None
    output = meta["output"]
    projection = "".join(f"#project {s}.\n" for s in output)
    result = asp.solve(reference.read_text() + "\n" + instance.read_text() + "\n" + projection, REFERENCE_MODELS,
                       REFERENCE_TIMEOUT, ("--project", "--opt-mode=optN"))
    if result.status == "UNSAT":
        return {"sat": False}
    if result.status != "SAT":
        raise LeftOut(f"{folder.name}: the reference on {instance.name}: {result.status} {result.error}")
    found = sorted({facts_of(asp.project(m.atoms, output)) for m in result.optimal})
    if len(found) <= REFERENCE_ALL and len(found) < REFERENCE_MODELS:
        return {"all": found}
    return {"contains": found[:3], "models": {"min": len(found)}}


def _derby_judge():
    """The derby judge's code as a module: the optimum of an official order is computed by the judge itself."""
    import types
    module = types.ModuleType("derby_judge")
    module.__file__ = "judge.py"  # its FOLDER is not used here
    exec(DERBY_JUDGE.format(problem="derby"), module.__dict__)
    return module


def make_tree(folder: Path, dest: Path) -> Node:
    """The tree of a benchmark problem (LeftOut when tiger cannot score it)."""
    meta = yaml.safe_load((folder / "meta.yaml").read_text()) or {}
    instances = sorted((folder / "instances").glob("*.lp"))
    example = folder / "instances" / "example.lp"
    seen = ([example] if example.exists() else []) + seen_instances(folder)
    holdout = [f for f in instances if f not in seen]
    plan = [(f, EXAMPLES, e | ({"timeout": HOLDOUT_TIMEOUT} if f.with_suffix(".best").exists() else {}))
            for f in seen if (e := expectation(folder, meta, f)) is not None]  # a best known: the holdout's time
    plan += [(f, HOLDOUT, e | {"timeout": HOLDOUT_TIMEOUT}) for f in holdout
             if (e := expectation(folder, meta, f)) is not None]
    if not any(kind == EXAMPLES for _, kind, _ in plan) or not any(kind == HOLDOUT for _, kind, _ in plan):
        raise LeftOut(f"{folder.name}: no instance with an expected answer among the "
                      f"{'examples' if not any(k == EXAMPLES for _, k, _ in plan) else 'holdout'}")
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    front = {"input": input_signatures(instances), "output": list(meta["output"])}
    if meta.get("hide_templates"):  # a variant that must be written without the templates that solve it
        front["hide_templates"] = list(meta["hide_templates"])
    front = yaml.safe_dump(front, default_flow_style=None, sort_keys=False)
    (dest / "problem.md").write_text(f"---\n{front}---\n{(folder / 'problem.md').read_text().strip()}\n")
    for f, kind, expect in plan:
        (dest / kind).mkdir(exist_ok=True)
        shutil.copy(f, dest / kind / f"{f.stem}.in.lp")
        (dest / kind / f"{f.stem}.expect.yaml").write_text(yaml.safe_dump(expect, sort_keys=False))
    if any("judge" in e for _, _, e in plan):  # a copy of what the judge needs, not the problem's folder (its
        # official solutions and reference stay out of reach)
        (dest / JUDGE_FOLDER / "instances").mkdir(parents=True)
        if meta.get("score") == "derby":  # the facts and the optimum only: the official orders stay out of reach
            (dest / "judge.py").write_text(DERBY_JUDGE.format(problem=folder.name))
            judge = _derby_judge()
            for f, _, e in plan:
                order = judge.order_of(f.with_suffix(".expected").read_text().split(), set(
                    re.findall(r"score\((\w+),", f.read_text())))
                shutil.copy(f, dest / JUDGE_FOLDER / "instances" / f"{f.stem}.lp")
                (dest / JUDGE_FOLDER / "instances" / f"{f.stem}.optimum").write_text(
                    f"{judge.entertainment(f.read_text(), order)}\n")
            return Node(dest)
        (dest / "judge.py").write_text(JUDGE.format(problem=folder.name))
        for name in ("convert.py", "checker.py", "check.py", "optimum.txt"):  # optimum.txt: read by some check.py
            if (folder / name).exists():
                shutil.copy(folder / name, dest / JUDGE_FOLDER / name)
        for f, _, e in plan:
            if "judge" in e:
                shutil.copy(f.with_suffix(".in"), dest / JUDGE_FOLDER / "instances" / f"{f.stem}.in")
                if f.with_suffix(".best").exists():  # the best known cost: a valid answer that costs more fails
                    shutil.copy(f.with_suffix(".best"), dest / JUDGE_FOLDER / "instances" / f"{f.stem}.best")
    return Node(dest)


# ---------------------------------------------------------------- a run
@dataclass
class Run:
    problem: str
    run: int
    folder: str
    agent: str = "kilo"
    status: str = ""  # of the root: solved, failing, decomposed, open
    stopped: str = ""  # done, waiting, sessions, minutes, error
    steps: int = 0  # turns of the model (tiger: in all its sessions)
    sessions: int = 0
    seconds: float = 0.0
    examples: str = ""  # passed/total
    holdout_passed: int = 0
    holdout_total: int = 0
    holdout_finished: int = 0  # of those passed, where clingo finished in time: the best answer proven
    unfinished: list = field(default_factory=list)  # the hidden instances passed without that
    holdout_times: dict = field(default_factory=dict)  # instance -> [status, seconds of its check]
    submitted: list = field(default_factory=list)  # the hidden instances it could submit on: not in the score
    submissions: int = 0
    nodes: int = 1
    depth: int = 0
    attempts: int = 0
    actions: dict = field(default_factory=dict)  # action of every attempt in the tree, counted
    llm_calls: int = 0
    prompt_tokens: int = 0
    tokens: int = 0
    llm_seconds: float = 0.0
    tools: dict = field(default_factory=dict)  # its tool calls, by tool 
    error: str = ""
    started: str = ""  # when the run began (ISO time)
    first_pass: float | None = None  # seconds from the start until a solution first passed every example
    kept: float | None = None  # with tiger's tools: the final solution failed an example, so the one scored is the
    # last that passed them all, written this many seconds from the start
    templates: dict = field(default_factory=dict)  # what the final programs apply and define (template_use.in_programs)
    template_tools: dict = field(default_factory=dict)  # find_templates, template: calls; errors; missing

    @property
    def holdout_correct(self) -> bool:
        return self.holdout_total > 0 and self.holdout_passed == self.holdout_total


def measure(run: Run, root: Node) -> None:
    """The final program on the examples and on the hidden instances. Those the agent could submit on (run.submitted)
    are checked and their times kept, but do not count in the score."""
    run.status = checks.status(root)
    outcomes = checks.check_all(root)
    run.examples = f"{sum(o.ok for o in outcomes)}/{len(outcomes)}"
    holdout = checks.check_all(root, holdout=True, fresh=True)  # a timeout kept from the session is checked again
    scoring = [o for o in holdout if o.example not in run.submitted]
    run.holdout_passed, run.holdout_total = sum(o.ok for o in scoring), len(scoring)
    run.holdout_finished = sum(o.ok and o.proven for o in scoring)
    run.unfinished = [o.example for o in holdout if o.ok and not o.proven]
    run.holdout_times = {o.example: [o.status, round(o.seconds, 1)] for o in holdout}
    run.templates = template_use.in_programs([root.solution] if root.solution else [])
    for a in attempts.all_of(root):
        run.attempts += 1
        action = a.info.get("action", "?")
        run.actions[action] = run.actions.get(action, 0) + 1


@contextmanager
def environment(values: dict[str, str | None]):
    """os.environ with values set (None: unset) while inside."""
    old = {k: os.environ.get(k) for k in values}
    try:
        for k, v in values.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        yield
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


# ---------------------------------------------------------------- Kilo with clingo only, the baseline
BARE_PROMPT = """Write solution.lp in this folder: an answer set program for clingo 5.8 that solves the problem in \
problem.md and passes its examples.

The front matter of problem.md gives the interface: the input predicates, which each instance gives as facts, and the \
output predicates, which the program defines. In examples/, NAME.in.lp has the facts of an instance and \
NAME.expect.yaml says what the answer sets must be, looking at the output predicates only: sat (whether there is an \
answer set), models (how many), contains (outputs that must be there), rejects (outputs that must not), all (exactly \
these outputs), optimum (the best cost, one number per priority, highest first), brave, cautious and never (atoms true \
in some, in every, in no answer set), judge (a checker of the problem must accept each answer set; the checker is \
not in this folder). When the program optimizes, only its optimal answer sets count.

After each change run solution.lp with clingo on every example and compare what it gives with what the example expects. \
Only this folder can be written: keep files of your own (small instances, trials) in scratch/. The shell has clingo and \
commands that only read (cat, ls, head, grep, diff). Do not change problem.md or the examples.

The program is scored on other instances, which you do not see and which may be larger: follow the text, not only the \
examples, and keep it fast. An instance counts when clingo gives a best answer and finishes within 180 seconds. \
Stop when every example passes and small instances of your own come out right."""

# The baseline's shell: clingo, and commands that only read (each part of a command with && ; | is checked on its own).
# Not find, timeout, loops, echo or an interpreter: they can run or write anything.
BARE_BASH = ("clingo", "time clingo", "cat", "ls", "head", "tail", "wc", "grep", "sort", "uniq", "diff", "which", "pwd",
             "cd")
OUTPUT_ENV = "TIGER_MAX_OUTPUT"  # tokens of one answer, reasoning included, the same for every arm (0: 32000)
OUTPUT = "8000"


def bare_shell() -> tuple[str, ...]:
    return BARE_BASH + (isolated.Isolated.PYTHON if isolated.on() else ()) + (("submit",) if submit.on() else ())


def bare_prompt() -> str:
    return BARE_PROMPT + (submit.Submit.NOTE if submit.on() else "") + (isolated.Isolated.NOTE if isolated.on() else "")


def agent_copy(root: Node, temporary: Path) -> tuple[Path, Path]:
    """The folders of the agent in temporary: work, a copy of root's tree without the holdout, its conversations and
    the judge; judging, the judge (judge.py, .judge/ without the holdout's
    instances), out of the agent's reach: its checks find it through checks.JUDGE_ROOT_ENV."""
    work, judging = temporary / "problem", temporary / "judge"
    shutil.copytree(root.path, work, ignore=shutil.ignore_patterns(HOLDOUT, "conversations", JUDGE_FOLDER, "judge.py"))
    judging.mkdir()
    if (root.path / "judge.py").exists():
        shutil.copy(root.path / "judge.py", judging / "judge.py")
    if (root.path / JUDGE_FOLDER).is_dir():
        shutil.copytree(root.path / JUDGE_FOLDER, judging / JUDGE_FOLDER)
        for e in root.holdout:
            for f in (judging / JUDGE_FOLDER / "instances").glob(f"{e.name}.*"):  # its input, its best known cost
                f.unlink()
    return work, judging


@contextmanager
def judge_root(judging: Path):
    """checks find the judge in judging, for the time of the block."""
    before = os.environ.get(checks.JUDGE_ROOT_ENV)
    os.environ[checks.JUDGE_ROOT_ENV] = str(judging)
    try:
        yield
    finally:
        if before is None:
            os.environ.pop(checks.JUDGE_ROOT_ENV, None)
        else:
            os.environ[checks.JUDGE_ROOT_ENV] = before


def bring_back(work: Path, root: Node) -> None:
    """What an agent's tiger left in its copy of the tree, back to root: the attempts, attempts.md, and the calls
    to the MCP server (mcp-*.jsonl)."""
    if (work / ATTEMPT_FOLDER).is_dir():
        shutil.copytree(work / ATTEMPT_FOLDER, root.path / ATTEMPT_FOLDER, dirs_exist_ok=True)
    if (work / ATTEMPTS).exists():
        (root.path / ATTEMPTS).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(work / ATTEMPTS, root.path / ATTEMPTS)
    for log in (work / CONVERSATIONS).glob("mcp-*.jsonl"):
        (root.path / CONVERSATIONS).mkdir(parents=True, exist_ok=True)
        shutil.copy(log, root.path / CONVERSATIONS / log.name)


# ---------------------------------------------------------------- Kilo, with tiger's MCP server
KILO_ENV = "TIGER_KILO"  # the kilo command (default: kilo on the PATH, else ~/.local/bin/kilo)
KILO_TOOLS_OFF = (  # Kilo's tools of no use here, left out of its prompt (question would wait for a human)
    "question", "task", "suggest", "goal_report", "goal", "board_read", "board_post", "kilo_local_recall",
    "background_process", "schedule_wakeup", "cancel_wakeup", "cron_create", "cron_list", "cron_delete",
    "agent_manager_models", "link_pr", "skill")
KILO_BASH = ("clingo *", "cat *", "ls *", "head *", "tail *", "wc *", "grep *", "sort *", "diff *", "pwd")
KILO_MCP_TIMEOUT = 600_000  # ms for a call of tiger's tools: Kilo's own limit is 60 s, and a result past it is lost
KILO_SHELL_TIMEOUT = 210_000  # ms for a shell command: Kilo's own limit, 120 s, cut a submission (180 s an instance)
KILO_PROMPT = """Write solution.lp: an answer set program for clingo 5.8 that solves the problem in problem.md and passes \
its examples. AGENTS.md says how to work: read it, problem.md and examples/ first.

<!-- with templates -->
Go step by step. For each step of the program look in the library first: a step may be one template, several \
together, or templates and rules. Prefer templates for what they cover, as they are already tested, and write the rest \
as rules. Change solution.lp only with tiger's tools: each change answers with the results on every example.
<!-- without templates -->
Go step by step. Change solution.lp only with tiger's tools: each change answers with the results on every example.
<!-- end -->

The program is scored on other instances, which you do not see and which may be larger: follow the text, not only the \
examples, and keep it fast. An instance counts when clingo gives a best answer and finishes within 180 seconds. \
Stop when every example passes, inputs of your own, one of them larger, come out right, \
and, if there is a submit tool, a submission is right."""
KILO_BARE = "kilo-bare"  # Kilo with clingo only: its own tools and a shell, nothing of tiger


def kilo_command() -> str:
    found = os.environ.get(KILO_ENV) or shutil.which("kilo")
    if not found and (home := Path.home() / ".local" / "bin" / "kilo").exists():
        found = str(home)
    if not found:
        raise LeftOut(f"no kilo command: set {KILO_ENV}")
    return found


def kilo_config(settings, work: Path, output: int, bare: bool = False) -> dict:
    """Kilo on the LLM server of settings (its OpenAI-compatible API), with tiger's MCP server on work, its own
    editing tools denied (solution.lp is written through tiger's, which answer with the results) and a shell that
    only reads. bare: no MCP server, its own editing tools, and bare_shell()."""
    base = settings.url.rstrip("/")
    if not base.endswith("/v1"):
        base += "/v1"
    shell = ([f"{c} *" for c in bare_shell()] + [*bare_shell()] if bare else
             KILO_BASH + (tuple(f"{c} *" for c in isolated.Isolated.PYTHON) if isolated.on() else ()))
    return {"$schema": "https://app.kilo.ai/config.json",
            "provider": {"tiger": {"npm": "@ai-sdk/openai-compatible", "name": "tiger",
                                   "options": {"baseURL": base, "apiKey": "{env:TIGER_KILO_KEY}"},
                                   "models": {settings.model: {"name": settings.model,
                                                               "limit": {"context": settings.num_ctx,
                                                                         "output": output}}}}},
            "model": f"tiger/{settings.model}", "small_model": f"tiger/{settings.model}",
            **({} if bare else {"mcp": {"tiger": {"type": "local", "command": ["tiger", "mcp", str(work)],
                                                  "enabled": True, "timeout": KILO_MCP_TIMEOUT}}}),
            "permission": {"edit": "allow" if bare else "deny", "webfetch": "deny",
                           # isolated: its own temporary folder, where Kilo tells the model to put files
                           "external_directory": {"*": "deny", **({f"{work.parent / 'tmp'}/*": "allow"}
                                                                  if isolated.on() else {})},
                           "bash": {"*": "deny", **{c: "allow" for c in shell}}},
            "tools": {t: False for t in KILO_TOOLS_OFF}, "autoupdate": False, "share": "disabled"}


def kilo_environment(settings, home: Path, work: Path, judging: Path) -> dict:
    """Kilo's environment: its configuration, data and state in home (none of the user's), the key of the LLM server,
    the judge found in judging, its project in work, and this Python's tiger first on the PATH."""
    env = {k: v for k, v in os.environ.items() if not k.startswith(("KILO", "OPENCODE"))}
    return env | {"XDG_CONFIG_HOME": str(home / "config"), "XDG_DATA_HOME": str(home / "data"),
                  "XDG_CACHE_HOME": str(home / "cache"), "XDG_STATE_HOME": str(home / "state"),
                  "TIGER_KILO_KEY": settings.key or "ollama",
                  "KILO_EXPERIMENTAL_BASH_DEFAULT_TIMEOUT_MS": str(KILO_SHELL_TIMEOUT), checks.JUDGE_ROOT_ENV: str(judging),
                  "PWD": str(work),  # Kilo takes its project from PWD, not from the process's working directory
                  "PATH": f"{Path(sys.executable).parent}{os.pathsep}{os.environ.get('PATH', '')}"}


def kilo(root: Node, settings, minutes: float, say: Callable[[str], None] = lambda text: None,
         bare: bool = False) -> Run:
    """Kilo (an OpenCode fork) headless on a copy of root's tree: without the holdout, the judge out of its folder, a
    configuration of its own, tiger's tools through MCP and AGENTS.md (results.guide; TIGER_TEMPLATES=off: without the
    templates). bare (KILO_BARE): its own tools and clingo only. Its events (kilo.jsonl in root) give its steps, tokens
    and tool calls. TIGER_SUBMIT=1: it may submit on half of the hidden instances, the other half scores."""
    from tiger import results
    run = Run(problem="", run=0, folder=str(root.path), started=datetime.now().isoformat(timespec="seconds"),
              agent=KILO_BARE if bare else "kilo" if texts.templates_on() else "kilo-no-templates")
    command = kilo_command()
    output = int(os.environ.get(OUTPUT_ENV, OUTPUT) or 0) or 32000
    with tempfile.TemporaryDirectory(prefix="tiger-kilo-") as temporary, \
            tempfile.TemporaryDirectory(prefix="tiger-judged-") as apart:  # out of the agent's folder
        submissions = None
        if submit.on():
            run.submitted = submit.given(root)
            submissions = submit.Service(submit.copy(root, Path(apart) / "tree", run.submitted), root.path / submit.LOG)
        work, judging = agent_copy(root, Path(temporary))
        if bare:
            (work / "scratch").mkdir(exist_ok=True)
        else:
            (work / "AGENTS.md").write_text(results.guide())
        home = Path(temporary) / "home"
        (home / "config" / "kilo").mkdir(parents=True)
        (home / "config" / "kilo" / "kilo.jsonc").write_text(json.dumps(kilo_config(settings, work, output, bare),
                                                                        indent=2))
        env = kilo_environment(settings, home, work, judging)
        log = root.path / "kilo.jsonl"
        say(f"Kilo ({command}) with {settings.model} on {settings.url}, in {work}; its events: {log}")
        start = time.monotonic()
        snapshots: list[tuple[float, str]] = []
        message = bare_prompt() if bare else texts.shown(KILO_PROMPT) + (isolated.Isolated.NOTE if isolated.on() else "")
        before = isolated.wrap(command, Path(temporary), env, tiger=not bare) if isolated.on() else []
        if before and not bare and texts.templates_on() and "TIGER_CACHE" in env:
            context.seed_search(root, Path(env["TIGER_CACHE"]))
        if submissions:
            env[submit.Submit.ENV] = submissions.address
            if bare:
                submit.command(Path(temporary) / "commands" / "submit", env)
        session, nudges, seen = None, 0, 0
        log.write_text("")
        while True:
            args = [command, "run", "--pure", "--format", "json", "--dir", str(work)]
            if session:
                args += ["--session", session]
            with log.open("a") as out:
                process = subprocess.Popen([*before, *args, message], cwd=work, env=env, stdout=out,
                                           stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, text=True,
                                           start_new_session=True)  # its own group: kilo is a launcher of the
                # binary, which starts tiger's MCP server; killing the launcher alone leaves them running
                run.stopped = "done"
                while process.poll() is None:
                    snapshot(work / "solution.lp", snapshots, start)
                    if time.monotonic() - start > minutes * 60:
                        kill_group(process)
                        run.stopped = "minutes"
                        break
                    time.sleep(1)
                    seen = follow_kilo(log, seen, say)
            seen = follow_kilo(log, seen, say)
            snapshot(work / "solution.lp", snapshots, start)
            if run.stopped == "minutes" or nudges >= KILO_NUDGES:
                break
            session = session or kilo_session(log)
            message = kilo_nudge(log, Node(work), judging, bare) if session else ""
            if not message:
                break
            nudges += 1
            say(f"asked again: {message.splitlines()[0][:100]}")
        run.seconds = round(time.monotonic() - start, 1)
        if submissions:
            submissions.stop()  # before its folder goes; its verdicts so far are in the log
        end_left_in(Path(temporary))
        if (work / "solution.lp").exists():
            shutil.copy(work / "solution.lp", root.path / "solution.lp")
        bring_back(work, root)
    read_kilo(run, log)
    if (root.path / submit.LOG).exists():
        run.submissions = len((root.path / submit.LOG).read_text().splitlines())
    sessions_done(f"{root.path.name} {run.agent}")  # the GPU is free: the replay of the snapshots is clingo only
    run.first_pass = first_passing(root, snapshots)
    keep_passing(root, snapshots, run, lambda text: None)  # the same rule for every arm
    return run


KILO_NUDGES = 5  # times a run that ended early is asked again: an answer cut at max_tokens, examples failing
KILO_CUT = ("Your last answer was cut: it reached the most tokens an answer may have, before any tool call. Do not "
            "work the problem out in your reasoning: act. Write or edit solution.lp, or run a part, and let tiger's "
            "results decide.")


def kill_group(process: subprocess.Popen) -> None:
    """process and every process it started (its session's group)."""
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    process.wait()


def end_left_in(folder: Path) -> list[int]:
    """Kills every process still working in folder (its current directory there), returning their ids. An agent's
    shell starts commands outside the agent's group (Kilo's bash): killing the agent's group
    leaves them running, a clingo on for hours after its run. folder is a run's own temporary folder: nothing else
    works there. Linux only (/proc); elsewhere nothing is done."""
    proc, folder, killed = Path("/proc"), folder.resolve(), []
    if not proc.is_dir():
        return killed
    for entry in proc.iterdir():
        if not entry.name.isdigit() or int(entry.name) == os.getpid():
            continue
        try:
            cwd = Path(os.readlink(entry / "cwd"))
        except OSError:  # gone, or another user's
            continue
        if cwd == folder or folder in cwd.parents:
            try:
                os.kill(int(entry.name), signal.SIGKILL)
                killed.append(int(entry.name))
            except (ProcessLookupError, PermissionError):
                pass
    return killed


def kilo_session(log: Path) -> str | None:
    """The session id of Kilo's events."""
    for event in kilo_events(log):
        if event.get("sessionID"):
            return event["sessionID"]
    return None


def kilo_nudge(log: Path, node: Node, judging: Path, bare: bool = False) -> str:
    """What to tell Kilo when it stopped with time left: its answer was cut (KILO_CUT), or examples fail; '' when every
    example passes. bare: the failing examples' names only, nothing of tiger's."""
    finishes = [e for e in kilo_events(log) if e.get("type") == "step_finish"]
    if finishes and (finishes[-1].get("part") or {}).get("reason") == "length":
        return KILO_CUT.replace("let tiger's results decide", "let the results decide") if bare else KILO_CUT
    if node.solution is None or not node.solution.strip():
        return ("solution.lp is not written yet: write it and make the examples pass." if bare else
                "solution.lp is not written yet: write it with write_solution and make the examples pass.")
    with judge_root(judging):  # the judge is out of the folder, as for the agent's own checks
        outcomes = checks.check_all(node)
    failing = [o for o in outcomes if not o.ok]
    if not failing:
        return ""
    said = f"{len(failing)} of {len(outcomes)} examples fail on solution.lp, so the work is not done"
    if bare:
        return f"{said}: {', '.join(sorted(o.example for o in failing))}. Fix the program and go on."
    from tiger import context
    return f"{said}:\n{context.outcome_lines(failing)}\nRun the parts in question, fix the program, and go on."


def kilo_events(log: Path) -> list[dict]:
    events = []
    for line in log.read_text().splitlines():
        try:
            events.append(json.loads(line))
        except json.JSONDecodeError:
            pass
    return events


def follow_kilo(log: Path, seen: int, say: Callable[[str], None]) -> int:
    """Says the tool calls among Kilo's events after the first seen; returns how many events there are."""
    events = kilo_events(log)
    for event in events[seen:]:
        part = event.get("part") or {}
        if event.get("type") == "tool_use":
            given = (part.get("state") or {}).get("input") or {}
            detail = given.get("command") or given.get("filePath") or given.get("query") or given.get("input") or ""
            say(f"{part.get('tool', '?')} {' '.join(str(detail).split())[:100]}".rstrip())
    return max(seen, len(events))


def read_kilo(run: Run, log: Path) -> None:
    """Steps, tokens and tool calls of Kilo's events; its error, if one ended it."""
    for event in kilo_events(log):
        part = event.get("part") or {}
        if event.get("type") == "step_finish":
            run.llm_calls += 1
            tokens = part.get("tokens") or {}
            run.tokens += (tokens.get("output") or 0) + (tokens.get("reasoning") or 0)
            run.prompt_tokens += (tokens.get("input") or 0) + ((tokens.get("cache") or {}).get("read") or 0)
        elif event.get("type") == "tool_use":
            name = part.get("tool", "?")
            run.tools[name] = run.tools.get(name, 0) + 1
            done = part.get("state") or {}
            template_use.count_call(run.template_tools, name, str(done.get("output") or done.get("error") or ""),
                                    done.get("status") == "error")
        elif event.get("type") == "error":
            run.error = str(event.get("error") or event)[:200]
    run.steps = run.llm_calls


def snapshot(file: Path, snapshots: list[tuple[float, str]], start: float) -> None:
    """solution.lp now, when it changed since the last snapshot."""
    try:
        code = file.read_text()
    except OSError:
        return
    if code.strip() and (not snapshots or snapshots[-1][1] != code):
        snapshots.append((round(time.monotonic() - start, 1), code))


def sessions_done(line: str) -> None:
    """A line added to the file TIGER_BENCH_SESSION_DONE names, if set: the run no longer needs the model (a script
    waiting for that file starts the next run on the GPU while this one is scored, clingo only)."""
    if marker := os.environ.get(SESSION_DONE_ENV):
        with open(marker, "a") as file:
            file.write(line + "\n")


def keep_passing(root: Node, snapshots: list[tuple[float, str]], run: "Run",
                 say: Callable[[str], None] = lambda text: None) -> None:
    """The same rule for every arm: when the final solution.lp of root
    fails an example, the last snapshot that passed every example becomes it again (run.kept: when it was written).
    In the round of 23 Dec, Kilo made a passing solution faster until its time was up, and its last version failed
    every example."""
    final = root.path / "solution.lp"
    if not snapshots or not final.exists():
        return
    outcomes = checks.check_all(root, code=final.read_text())
    if outcomes and all(o.ok for o in outcomes):
        return
    for seconds, code in reversed(snapshots[:-1] if snapshots[-1][1] == final.read_text() else snapshots):
        outcomes = checks.check_all(root, code=code)
        if outcomes and all(o.ok for o in outcomes):
            final.write_text(code)
            run.kept = seconds
            say(f"its final solution.lp fails an example: the one written at {seconds / 60:.1f} min, the last that "
                f"passed every example, is kept")
            return


def first_passing(root: Node, snapshots: list[tuple[float, str]]) -> float | None:
    """The seconds at which a snapshot of solution.lp first passed every example of root, if one did."""
    for seconds, code in snapshots:
        outcomes = checks.check_all(root, code=code)
        if outcomes and all(o.ok for o in outcomes):
            return seconds
    return None


def summary(runs: list[Run], settings: dict) -> str:
    lines = ["# tiger benchmark", "", " ".join(f"{k}: {v}." for k, v in settings.items() if v not in (None, "")), "",
             "| problem | agent | run | holdout | examples | status | stopped | first pass (min) | turns | nodes | depth | "
             "attempts | actions | templates: library / own (reused) | LLM calls | tokens out | minutes |",
             "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in runs:
        mark = " ✓" if r.holdout_correct else ""
        actions = "; ".join(", ".join(f"{k} {v}" for k, v in sorted(d.items())) for d in (r.actions, r.tools) if d)
        lines.append(f"| {r.problem} | {r.agent} | {r.run} | {r.holdout_passed}/{r.holdout_total}{mark} | {r.examples} | {r.status} "
                     f"| {r.stopped}{' (' + r.error[:60] + ')' if r.error else ''} "
                     f"| {'-' if r.first_pass is None else f'{r.first_pass / 60:.1f}'} | {r.steps} | {r.nodes} | {r.depth} "
                     f"| {r.attempts} | {actions} | {template_use.said(r.templates)} | {r.llm_calls} | {r.tokens} | {r.seconds / 60:.1f} |")
    for agent in dict.fromkeys(r.agent for r in runs):
        mine = [r for r in runs if r.agent == agent]
        scored = [r for r in mine if r.holdout_total]
        if not scored:
            continue
        correct = sum(r.holdout_correct for r in scored)
        instances = sum(r.holdout_passed for r in scored), sum(r.holdout_total for r in scored)
        decomposed = sum(r.nodes > 1 for r in mine)
        passes = sorted(r.first_pass for r in mine if r.first_pass is not None)
        first = (f"passed every example in {len(passes)} of {len(mine)} runs, after {passes[len(passes) // 2] / 60:.1f} "
                 f"min (median); " if passes else "never passed every example; ")
        lines += ["", f"{agent}: {first}holdout all correct in {correct} of {len(scored)} runs; holdout instances: "
                      f"{instances[0]} of {instances[1]}, finished in time: "
                      f"{sum(r.holdout_finished for r in scored)}. Runs that decomposed: {decomposed} of {len(mine)}. Tokens "
                      f"generated: {sum(r.tokens for r in mine)}; read: {sum(r.prompt_tokens for r in mine)}; minutes: "
                      f"{sum(r.seconds for r in mine) / 60:.1f}. "
                      + template_use.total([r.templates for r in mine], [r.template_tools for r in mine])]
    return "\n".join(lines) + "\n"
