"""tiger on the benchmark problems (benchmarks/problems): a tree made from each problem, `tiger solve` on it, the
holdout scored at the end. It shares the problems with bench.py (v4), not its code.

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

Results in results/tiger-bench/<time>-<label>/: summary.md, runs.jsonl, and the tree of every run (the agent's
conversations, attempts and subproblems, as `tiger status` shows them).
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
import contextlib
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import yaml

from tiger import asp, attempts, checks, isolated, template_use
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
    agent: str = "tiger"  # or claude-code (claude_code)
    status: str = ""  # of the root: solved, failing, decomposed, open
    stopped: str = ""  # done, waiting, sessions, minutes, error
    steps: int = 0  # turns of the model (tiger: in all its sessions)
    sessions: int = 0
    seconds: float = 0.0
    examples: str = ""  # passed/total
    holdout_passed: int = 0
    holdout_total: int = 0
    holdout_times: dict = field(default_factory=dict)  # instance -> [status, seconds of its check]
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


def tree_nodes(root: Node) -> list[Node]:
    return [root, *root.descendants()]


def measure(run: Run, root: Node) -> None:
    """What the tree holds at the end: its status, scores, size, attempts and LLM calls."""
    from tiger import state, tree
    from tiger.llm import CONVERSATION_SUFFIXES, load_conversation, tool_calls_in
    run.status = "accepted" if tree.accepted(root) else checks.status(root)  # accepted: fails only examples the
    # model kept against a solution that passes every example of the human
    outcomes = checks.check_all(root)
    run.examples = f"{sum(o.ok for o in outcomes)}/{len(outcomes)}"
    holdout = checks.check_all(root, holdout=True, fresh=True)  # a timeout kept from the session is checked again
    run.holdout_passed, run.holdout_total = sum(o.ok for o in holdout), len(holdout)
    run.holdout_times = {o.example: [o.status, round(o.seconds, 1)] for o in holdout}
    if run.agent == "tiger" and run.started:  # the first attempt of the root that passed every example
        passing = [a for a in attempts.all_of(root) if a.info.get("total") and a.info.get("passed") == a.info["total"]]
        if passing:
            first = min(datetime.fromisoformat(str(a.info["time"])) for a in passing)
            run.first_pass = max(0.0, (first - datetime.fromisoformat(run.started)).total_seconds())
    nodes = tree_nodes(root)
    run.templates = template_use.in_programs([n.solution for n in nodes if n.solution and
                                              (n.parent is None or not state.unused(n))])
    run.nodes = len(nodes)
    run.depth = max(len(n.template_name.split("/")) - 1 for n in nodes)
    for n in nodes:
        for a in attempts.all_of(n):
            run.attempts += 1
            action = a.info.get("action", "?")
            run.actions[action] = run.actions.get(action, 0) + 1
        folder = n.path / CONVERSATIONS
        for f in sorted(folder.iterdir()) if folder.is_dir() else []:
            if f.suffix not in CONVERSATION_SUFFIXES or f.name.startswith("mcp-"):  # mcp-*.yaml: an agent's
                continue  # calls to tiger's MCP server, counted from that agent's own log (kilo.jsonl, ...)
            saved = load_conversation(f)
            if not isinstance(saved, dict):  # not a conversation: the todo list (todo.yaml), ...
                continue
            for call in saved.get("calls", []):
                run.llm_calls += 1
                run.prompt_tokens += call.get("prompt_tokens") or 0
                run.tokens += call.get("tokens") or 0
                run.llm_seconds += call.get("seconds") or 0
            for name in tool_calls_in(saved):  # its tool calls (write, run, done, ...)
                run.tools[name] = run.tools.get(name, 0) + 1
            template_use.in_conversation(run.template_tools, saved)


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


def solve(root: Node, session, sessions: int, minutes: float, say: Callable[[str], None] = lambda text: None) -> Run:
    """tiger solve on root: sessions until the root is done, a node waits for a human, or the sessions or the minutes
    are over (a session that runs out of turns is followed by a new one, which starts from the folder)."""
    from tiger import tree
    run = Run(problem="", run=0, folder=str(root.path), started=datetime.now().isoformat(timespec="seconds"))
    start = time.monotonic()
    session.deadline = start + minutes * 60
    run.stopped = "sessions"
    for _ in range(sessions):
        run.sessions += 1
        try:
            report = session.run(root)
        except ValueError as e:
            run.stopped, run.error = "error", str(e)
            break
        for line in _chain(report):
            say(line)
        run.steps += _turns(report)
        if report.ended == "error":
            run.stopped, run.error = "error", report.reason
            break
        if tree.waiting_in(root):
            run.stopped = "waiting"
            break
        if report.ended == "minutes" or time.monotonic() > session.deadline:
            run.stopped = "minutes"
            break
        if report.ended == "done" and tree.settled(root):
            run.stopped = "done"
            break
    run.seconds = round(time.monotonic() - start, 1)
    return run


def _turns(report) -> int:
    return report.turns + sum(_turns(c) for c in report.children)


def _chain(report, indent: str = "") -> list[str]:
    tools = ", ".join(f"{k} {v}" for k, v in report.tools.items())
    found = [f"{indent}{report.node.template_name}: {report.ended}, {report.turns} turns" + (f" ({tools})" if tools
                                                                                             else "")]
    for child in report.children:
        found += _chain(child, indent + "  ")
    return found


# ---------------------------------------------------------------- Claude Code on the same tree, as a baseline
CLAUDE_ENV = "TIGER_CLAUDE"  # the claude command (default: claude on the PATH, else ~/.local/bin/claude)
CLAUDE_PROMPT = """Write solution.lp in this folder: an answer set program for clingo 5.8 that solves the problem in \
problem.md and passes its examples. If the folder has a CLAUDE.md, work as it says.

The front matter of problem.md gives the interface: the input predicates, which each instance gives as facts, and the \
output predicates, which the program defines. In examples/, NAME.in.lp has the facts of an instance and \
NAME.expect.yaml says what the answer sets must be, looking at the output predicates only: sat (whether there is an \
answer set), models (how many), contains (outputs that must be there), rejects (outputs that must not), all (exactly \
these outputs), optimum (the best cost, one number per priority, highest first), brave, cautious and never (atoms true \
in some, in every, in no answer set), judge (a checker of the problem must accept each answer set). When the program \
optimizes, only its optimal answer sets count.

Run `tiger check .` after each change: it tests solution.lp on every example and says what fails and why. `clingo` runs \
a program directly. Only this folder can be written: keep files of your own (small instances, trials) in scratch/. The \
shell has clingo, tiger check, tiger run, tiger templates and commands that only read (cat, ls, head, grep, diff). Do \
not change problem.md or the examples.

The program is scored on other instances, which you do not see and which may be larger: follow the text, not only the \
examples, and keep it fast. Stop when every example passes and small instances of your own come out right."""

# Told to Claude Code on the LLM server (not on its own login): a small model there wrote its tool calls as text
# (Read[ARGS]{...}), which ends its turn; with this, bare Claude Code on mistral called its tools (round of 22 Dec)
CLAUDE_TOOLS_NOTE = """How to call tools: call a tool only through the tool-calling interface (a tool_use block). \
Never write a tool call as text in your reply, such as Read[ARGS]{...}, Bash(...) or a JSON object: text is not run, \
and a reply without a tool call ends your work. Keep calling tools until every example passes; reply with text only \
when the work is done."""

# Claude Code's shell in tiger bench: clingo, tiger check, and commands that only read (each part of a command with
# && ; | is checked on its own). Not find, timeout, loops, echo or an interpreter: they can run or write anything.
CLAUDE_BASH = ("clingo", "time clingo", "tiger check", "tiger run", "tiger templates", "cat", "ls", "head", "tail",
               "wc", "grep", "sort", "uniq", "diff", "which", "pwd", "cd")

# The ablation without tiger (28 Dec 2026): with TIGER_BARE_SHELL=clingo the bare agents (claude-code, kilo-bare) have
# no tiger command in their shell nor in their prompt, and when they stop with examples failing they are asked again
# with the failing examples' names only, not tiger's account of what fails and why. Default (or tiger): as before.
class BareShell:
    """The switch (a class, so that its names are no text constant of the module: the frozen texts of
    tiger/tests/test_agent_text_frozen.py stay as they were)."""
    ENV = "TIGER_BARE_SHELL"
    CLINGO = "clingo"


def clingo_only() -> bool:
    """Whether the bare agents run without tiger's commands (BareShell.ENV); ValueError for an unknown value."""
    value = os.environ.get(BareShell.ENV, "").strip().lower()
    if value not in ("", "tiger", BareShell.CLINGO):
        raise ValueError(f"{BareShell.ENV}={value!r}: tiger (the default) or {BareShell.CLINGO}")
    return value == BareShell.CLINGO


def bare_shell() -> tuple[str, ...]:
    """The commands of a bare agent's shell: CLAUDE_BASH, without tiger's when clingo_only()."""
    shell = tuple(c for c in CLAUDE_BASH if not c.startswith("tiger ")) if clingo_only() else CLAUDE_BASH
    return shell + isolated.Isolated.PYTHON if isolated.on() else shell


def bare_prompt() -> str:
    """A bare agent's prompt: CLAUDE_PROMPT, without tiger's commands when clingo_only()."""
    note = isolated.Isolated.NOTE if isolated.on() else ""
    if not clingo_only():
        return CLAUDE_PROMPT + note
    text = CLAUDE_PROMPT.replace(
        "Run `tiger check .` after each change: it tests solution.lp on every example and says what fails and why. "
        "`clingo` runs a program directly.",
        "After each change run solution.lp with clingo on every example and compare what it gives with what the "
        "example expects.").replace(
        "The shell has clingo, tiger check, tiger run, tiger templates and commands", "The shell has clingo and commands")
    assert "tiger" not in text and text != CLAUDE_PROMPT
    return text + note


def claude_command() -> str:
    found = os.environ.get(CLAUDE_ENV) or shutil.which("claude")
    if not found and (home := Path.home() / ".local" / "bin" / "claude").exists():
        found = str(home)
    if not found:
        raise LeftOut(f"no claude command: set {CLAUDE_ENV}")
    return found


def anthropic_base(url: str) -> str:
    """The base URL of the server's Anthropic API: Claude Code adds /v1/messages, so an OpenAI-style URL ending in
    /v1 (vLLM's, say) loses it (before, Claude Code asked /v1/v1/messages and said the model had an issue)."""
    return url.rstrip("/").removesuffix("/v1")


def claude_environment(settings, config: Path) -> dict[str, str]:
    """Claude Code on the LLM server of settings (its Anthropic-compatible API: Ollama 0.14 or later), with a
    configuration of its own (no user settings, memory, CLAUDE.md, plugins or MCP servers)."""
    env = {k: v for k, v in os.environ.items() if not k.startswith(("ANTHROPIC_", "CLAUDE_"))}
    env |= {"ANTHROPIC_BASE_URL": anthropic_base(settings.url), "ANTHROPIC_AUTH_TOKEN": settings.key or "ollama",
            "ANTHROPIC_API_KEY": "", "ANTHROPIC_MODEL": settings.model, "ANTHROPIC_SMALL_FAST_MODEL": settings.model,
            "ANTHROPIC_DEFAULT_OPUS_MODEL": settings.model, "ANTHROPIC_DEFAULT_SONNET_MODEL": settings.model,
            "ANTHROPIC_DEFAULT_HAIKU_MODEL": settings.model, "CLAUDE_CONFIG_DIR": str(config),
            "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1", "DISABLE_AUTOUPDATER": "1",
            "PATH": f"{Path(sys.executable).parent}{os.pathsep}{os.environ.get('PATH', '')}"}  # tiger, clingo
    return env


CLAUDE_LOGIN_ENV = "TIGER_CLAUDE_LOGIN"  # 1: the Claude Code agents run on Claude Code's own login and models
# (TIGER_CLAUDE_MODEL; default its own), not on the LLM server: no recording proxy, the totals from its stream


def claude_login() -> bool:
    return os.environ.get(CLAUDE_LOGIN_ENV, "").strip().lower() in ("1", "true", "yes", "on")


CLAUDE_ASP = "claude-asp"  # Claude Code with tiger's plugin (skills, hooks) and CLAUDE.md (tiger/claude_code.py)
CLAUDE_OUTPUT_ENV = "TIGER_CLAUDE_MAX_OUTPUT"  # tokens of an answer of claude-asp, reasoning included (default 8000;
# 0: Claude Code's own). Ollama does not keep to a reasoning budget (thinking.budget_tokens), but it keeps to
# max_tokens: a monologue is cut there, as TIGER_THINK_TOKENS cuts tiger's.


def agent_copy(root: Node, temporary: Path) -> tuple[Path, Path]:
    """The folders of an outside agent (Claude Code, Kilo) in temporary: work, a copy of root's tree without the
    holdout, its conversations and the judge; judging, the judge (judge.py, .judge/ without the holdout's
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
    """What an agent's tiger left in its copy of the tree, back to root: the attempts (`tiger check`'s, the MCP
    server's), attempts.md, and the MCP server's conversations (mcp-*.yaml)."""
    if (work / ATTEMPT_FOLDER).is_dir():
        shutil.copytree(work / ATTEMPT_FOLDER, root.path / ATTEMPT_FOLDER, dirs_exist_ok=True)
    if (work / ATTEMPTS).exists():
        (root.path / ATTEMPTS).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(work / ATTEMPTS, root.path / ATTEMPTS)
    for log in (work / CONVERSATIONS).glob("mcp-*.yaml"):
        (root.path / CONVERSATIONS).mkdir(parents=True, exist_ok=True)
        shutil.copy(log, root.path / CONVERSATIONS / log.name)


def claude_code(root: Node, settings, minutes: float, say: Callable[[str], None] = lambda text: None,
                asp: bool = False) -> Run:
    """Claude Code on a copy of root's tree, outside the repository and without the holdout (nor the judge's
    holdout inputs), in dontAsk mode: it may read and write in that folder and run clingo and `tiger check`. Its
    solution.lp (and the attempts `tiger check` recorded) come back to root; the examples it may have changed do
    not. Its stream (claude-code.jsonl in root, without its progress events) gives its turns, tokens and tool calls;
    a recording proxy between it and the LLM server gives its conversation, prompts included (claude-code.yaml).
    The judge (judge.py, .judge/) is out of its folder: `tiger check` and the hooks find it through TIGER_JUDGE_ROOT.
    With asp (the agent claude-asp): tiger's plugin and CLAUDE.md, and answers cut at TIGER_CLAUDE_MAX_OUTPUT."""
    from tiger.llm import to_yaml
    from tiger.proxy import Recorder, anthropic_conversation
    login = claude_login()  # Claude Code's own login and models (option of the bench): no server, no proxy
    run = Run(problem="", run=0, folder=str(root.path),
              agent=(CLAUDE_ASP if asp else "claude-code" + ("+clingo" if clingo_only() else ""))
              + ("@login" if login else ""),
              started=datetime.now().isoformat(timespec="seconds"))
    command = claude_command()
    with tempfile.TemporaryDirectory(prefix="tiger-cc-") as temporary:
        work, judging = agent_copy(root, Path(temporary))
        config = Path(temporary) / "config"
        config.mkdir()
        (work / "scratch").mkdir(exist_ok=True)
        allowed = [f"Read(/{work}/**)", f"Edit(/{work}/**)", f"Write(/{work}/**)", "Glob", "Grep", "TodoWrite",
                   *(f"Bash({c}:*)" for c in (CLAUDE_BASH if asp else bare_shell()))]
        model = os.environ.get("TIGER_CLAUDE_MODEL", "").strip() if login else settings.model
        args = [command, "-p", CLAUDE_PROMPT + (isolated.Isolated.NOTE if isolated.on() else "") if asp else bare_prompt(), *(["--model", model] if model else []), "--output-format", "stream-json",
                "--verbose", "--permission-mode", "dontAsk", "--strict-mcp-config", "--allowedTools", *allowed]
        if login:  # the user's login, none of their settings, hooks or plugins
            args += ["--setting-sources", "project"]
        else:
            args += ["--append-system-prompt", CLAUDE_TOOLS_NOTE]
        extra = {checks.JUDGE_ROOT_ENV: str(judging)}
        if asp:
            from tiger import claude_code as plugin
            args += ["--plugin-dir", str(plugin.write_plugin(Path(temporary) / "plugin"))]
            (work / "CLAUDE.md").write_text(plugin.guide(root))
            if (cap := int(os.environ.get(CLAUDE_OUTPUT_ENV, "8000") or 0)) > 0:
                extra["CLAUDE_CODE_MAX_OUTPUT_TOKENS"] = str(cap)
        log = root.path / "claude-code.jsonl"
        say(f"Claude Code ({command}) with {model or 'its default model'} "
            f"{'on its own login' if login else 'on ' + settings.url}, in {work}; its stream: {log}")
        start = time.monotonic()
        with log.open("w") as out, (contextlib.nullcontext() if login else Recorder(anthropic_base(settings.url))) as proxy:
            if login:
                from tiger import claude_backend
                env = claude_backend.environment() | extra | {
                    "PATH": f"{Path(sys.executable).parent}{os.pathsep}{os.environ.get('PATH', '')}"}
            else:
                env = claude_environment(settings, config) | extra | {"ANTHROPIC_BASE_URL": proxy.url}
            before = isolated.wrap(command, Path(temporary), env, tiger=asp or not clingo_only()) if isolated.on() else []
            seen = 0  # the lines of the stream said so far: its tool calls are said while it runs
            snapshots: list[tuple[float, str]] = []  # solution.lp each time it changed, with the seconds since start
            nudges, first = 0, args
            while True:
                process = subprocess.Popen([*before, *args], cwd=work, env=env, stdout=out, stderr=subprocess.STDOUT,
                                           stdin=subprocess.DEVNULL, text=True, start_new_session=True)
                run.stopped = "done"
                while process.poll() is None:
                    snapshot(work / "solution.lp", snapshots, start)
                    if time.monotonic() - start > minutes * 60:
                        kill_group(process)
                        run.stopped = "minutes"
                        break
                    time.sleep(1)
                    seen = follow(log, seen, say)
                out.flush()
                seen = follow(log, seen, say)
                snapshot(work / "solution.lp", snapshots, start)
                # stopped with time left (asked again as Kilo is; claude-asp has its Stop hook instead)
                if asp or run.stopped == "minutes" or nudges >= KILO_NUDGES or time.monotonic() - start > minutes * 60:
                    break
                session = stream_session(log)
                message = claude_nudge(Node(work), judging, plain=not asp and clingo_only()) if session else ""
                if not message:
                    break
                nudges += 1
                say(f"asked again ({nudges}): {message.splitlines()[0]}")
                args = [*first[:2], message, "--resume", session, *first[3:]]
        run.seconds = round(time.monotonic() - start, 1)
        recorded = anthropic_conversation(proxy.exchanges) if proxy is not None else {}
        if proxy is not None:
            (root.path / "claude-code.yaml").write_text(to_yaml(recorded))
        quiet(log)
        end_left_in(Path(temporary))
        if asp:  # the Stop hook's count of refused stops, kept in the system's temporary folder
            for id in stream_sessions(log):
                plugin.forget(id)
        if (work / "solution.lp").exists():
            shutil.copy(work / "solution.lp", root.path / "solution.lp")
        bring_back(work, root)
        changed = [e.name for e in root.examples
                   if not (work / "examples" / e.input.name).exists()
                   or (work / "examples" / e.input.name).read_bytes() != e.input.read_bytes()
                   or (e.expect and (not (work / "examples" / e.expect.name).exists()
                                     or (work / "examples" / e.expect.name).read_bytes() != e.expect.read_bytes()))]
        if changed:
            run.error = f"it changed the examples {', '.join(changed)} (scored on the original ones)"
    read_stream(run, log, say=lambda text: None)  # said while it ran
    if calls := recorded.get("calls"):  # the proxy saw every call: its totals, also when the run was cut
        run.llm_calls = len(calls)
        run.tokens = sum(c.get("tokens") or 0 for c in calls)
        run.prompt_tokens = sum(c.get("prompt_tokens") or 0 for c in calls)
        run.llm_seconds = round(sum(c.get("seconds") or 0 for c in calls), 1)
    sessions_done(f"{root.path.name} {run.agent}")  # the GPU is free: the replay of the snapshots is clingo only
    run.first_pass = first_passing(root, snapshots)
    if asp:
        keep_passing(root, snapshots, run, say)
    if final := last_message(log):
        say(f"its last message: {final[:300]}")
    if run.error:
        say(f"error: {run.error}")
    return run


# ---------------------------------------------------------------- Kilo, with tiger's MCP server
KILO_ENV = "TIGER_KILO"  # the kilo command (default: kilo on the PATH, else ~/.local/bin/kilo)
KILO_PROMPT = """Write solution.lp: an answer set program for clingo 5.8 that solves the problem in problem.md and passes \
its examples. AGENTS.md says how to work: read it, problem.md and examples/ first.

Go step by step: for each step of the program look for a template and apply it; write what no template does as rules, or \
as a template of your own with tests when it is used twice or easy to get wrong. Change solution.lp only with tiger's \
tools: each change answers with the results on every example.

The program is scored on other instances, which you do not see and which may be larger: follow the text, not only the \
examples, and keep it fast. Stop when every example passes and inputs of your own, one of them larger, come out right."""
KILO_TOOLS_OFF = (  # Kilo's tools of no use here, left out of its prompt (question would wait for a human)
    "question", "task", "suggest", "goal_report", "goal", "board_read", "board_post", "kilo_local_recall",
    "background_process", "schedule_wakeup", "cancel_wakeup", "cron_create", "cron_list", "cron_delete",
    "agent_manager_models", "link_pr", "skill")
KILO_BASH = ("clingo *", "cat *", "ls *", "head *", "tail *", "wc *", "grep *", "sort *", "diff *", "pwd")
KILO_MCP_TIMEOUT = 600_000  # ms for a call of tiger's tools: Kilo's own limit is 60 s, and a result past it is lost
KILO_BARE = "kilo-bare"  # Kilo as bare Claude Code runs: its own tools, Claude Code's prompt and shell, no tiger MCP
KILO_TEMPLATE = "kilo-template"  # Kilo with tiger's tools, problem.md moved to problem.lp (tiger.problem_lp)


def kilo_command() -> str:
    found = os.environ.get(KILO_ENV) or shutil.which("kilo")
    if not found and (home := Path.home() / ".local" / "bin" / "kilo").exists():
        found = str(home)
    if not found:
        raise LeftOut(f"no kilo command: set {KILO_ENV}")
    return found


def kilo_config(settings, work: Path, output: int, bare: bool = False, tools: str | None = None) -> dict:
    """Kilo on the LLM server of settings (its OpenAI-compatible API), with tiger's MCP server on work, its own
    editing tools denied (solution.lp is written through tiger's, which answer with the results) and a shell that
    runs clingo and commands that only read. bare: no MCP server, its own editing tools, and the shell of bare Claude
    Code (bare_shell(): clingo, tiger check and run unless clingo_only(), commands that only read). tools: the MCP server's toolset ('' the
    default, v2: mcp_server.Toolsets; None: as TIGER_MCP_TOOLS says, which tiger bench --mcp-tools sets)."""
    from tiger import mcp_server
    tools = mcp_server.toolset(tools)
    base = settings.url.rstrip("/")
    if not base.endswith("/v1"):
        base += "/v1"
    return {"$schema": "https://app.kilo.ai/config.json",
            "provider": {"tiger": {"npm": "@ai-sdk/openai-compatible", "name": "tiger",
                                   "options": {"baseURL": base, "apiKey": "{env:TIGER_KILO_KEY}"},
                                   "models": {settings.model: {"name": settings.model,
                                                               "limit": {"context": settings.num_ctx,
                                                                         "output": output}}}}},
            "model": f"tiger/{settings.model}", "small_model": f"tiger/{settings.model}",
            **({} if bare else {"mcp": {"tiger": {"type": "local", "command": ["tiger", "mcp", str(work)]
                                                  + (["--tools", tools] if tools else []),
                                                  "enabled": True, "timeout": KILO_MCP_TIMEOUT}}}),
            "permission": {"edit": "allow" if bare else "deny", "webfetch": "deny", "external_directory": "deny",
                           "bash": {"*": "deny", **{c: "allow" for c in
                                                    ([f"{c} *" for c in bare_shell()] + [*bare_shell()] if bare
                                                     else KILO_BASH + (tuple(f"{c} *" for c in isolated.Isolated.PYTHON)
                                                                       if isolated.on() else ()))}}},
            "tools": {t: False for t in KILO_TOOLS_OFF}, "autoupdate": False, "share": "disabled"}


def kilo_environment(settings, home: Path, work: Path, judging: Path) -> dict:
    """Kilo's environment: its configuration, data and state in home (none of the user's), the key of the LLM server,
    the judge found in judging, its project in work, and this Python's tiger first on the PATH."""
    env = {k: v for k, v in os.environ.items() if not k.startswith(("KILO", "OPENCODE"))}
    return env | {"XDG_CONFIG_HOME": str(home / "config"), "XDG_DATA_HOME": str(home / "data"),
                  "XDG_CACHE_HOME": str(home / "cache"), "XDG_STATE_HOME": str(home / "state"),
                  "TIGER_KILO_KEY": settings.key or "ollama", checks.JUDGE_ROOT_ENV: str(judging),
                  "PWD": str(work),  # Kilo takes its project from PWD, not from the process's working directory
                  "PATH": f"{Path(sys.executable).parent}{os.pathsep}{os.environ.get('PATH', '')}"}


def kilo(root: Node, settings, minutes: float, say: Callable[[str], None] = lambda text: None,
         bare: bool = False, template: bool = False) -> Run:
    """Kilo (an OpenCode fork) headless on a copy of root's tree, as claude_code runs Claude Code: without the
    holdout, the judge out of its folder, its own configuration (no user settings or plugins), tiger's tools through
    MCP and AGENTS.md (claude_code.guide). Its events (kilo.jsonl in root) give its steps, tokens and tool calls.
    bare (KILO_BARE): as bare Claude Code, Claude Code's prompt, Kilo's own tools and a shell, no MCP or AGENTS.md.
    template (KILO_TEMPLATE): the problem in problem.lp, a template whose body is solution.lp (tiger.problem_lp), its
    guide and prompt saying so; problem.md has the front matter only."""
    from tiger import claude_code as guides, problem_lp
    run = Run(problem="", run=0, folder=str(root.path),
              agent=(KILO_BARE + ("+clingo" if clingo_only() else "")) if bare else KILO_TEMPLATE if template else "kilo",
              started=datetime.now().isoformat(timespec="seconds"))
    command = kilo_command()
    output = int(os.environ.get(CLAUDE_OUTPUT_ENV, "8000") or 0) or 32000
    with tempfile.TemporaryDirectory(prefix="tiger-kilo-") as temporary:
        work, judging = agent_copy(root, Path(temporary))
        if bare:
            (work / "scratch").mkdir(exist_ok=True)
        elif template:
            problem_lp.place(work)
            (work / "AGENTS.md").write_text(problem_lp.guide(guides.guide(root, "mcp")))
        else:
            (work / "AGENTS.md").write_text(guides.guide(root, "mcp"))
        home = Path(temporary) / "home"
        (home / "config" / "kilo").mkdir(parents=True)
        (home / "config" / "kilo" / "kilo.jsonc").write_text(json.dumps(kilo_config(settings, work, output, bare),
                                                                        indent=2))
        env = kilo_environment(settings, home, work, judging)
        log = root.path / "kilo.jsonl"
        say(f"Kilo ({command}) with {settings.model} on {settings.url}, in {work}; its events: {log}")
        start = time.monotonic()
        snapshots: list[tuple[float, str]] = []
        message = bare_prompt() if bare else ((problem_lp.PROMPT if template else KILO_PROMPT)
                                              + (isolated.Isolated.NOTE if isolated.on() else ""))
        before = isolated.wrap(command, Path(temporary), env, tiger=not (bare and clingo_only())) if isolated.on() else []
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
        end_left_in(Path(temporary))
        if (work / "solution.lp").exists():
            shutil.copy(work / "solution.lp", root.path / "solution.lp")
        bring_back(work, root)
    read_kilo(run, log)
    sessions_done(f"{root.path.name} {run.agent}")  # the GPU is free: the replay of the snapshots is clingo only
    run.first_pass = first_passing(root, snapshots)
    if not bare:
        keep_passing(root, snapshots, run, lambda text: None)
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
    shell starts commands outside the agent's group (Claude Code's Bash, Kilo's bash): killing the agent's group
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
    """What to tell Kilo when it stopped with time left: its answer was cut (KILO_CUT), or examples fail (as the Stop
    hook tells Claude Code); '' when every example passes."""
    finishes = [e for e in kilo_events(log) if e.get("type") == "step_finish"]
    if finishes and (finishes[-1].get("part") or {}).get("reason") == "length":
        return KILO_CUT
    if not bare and (node.solution is None or not node.solution.strip()):
        return "solution.lp is not written yet: write it with write_solution and make the examples pass."
    return claude_nudge(node, judging, plain=bare and clingo_only())


def claude_nudge(node: Node, judging: Path, plain: bool = False) -> str:
    """What to tell Claude Code (or bare Kilo) when it stopped with time left and examples fail; '' when every
    example passes. plain (clingo_only()): the failing examples' names only, no word of tiger's."""
    if node.solution is None or not node.solution.strip():
        return "solution.lp is not written yet: write it and make the examples pass."
    with judge_root(judging):  # the judge is out of the folder, as for the agent's own checks
        outcomes = checks.check_all(node)
    failing = [o for o in outcomes if not o.ok]
    if not failing:
        return ""
    if plain:
        return (f"{len(failing)} of {len(outcomes)} examples fail on solution.lp, so the work is not done: "
                + ", ".join(sorted(o.example for o in failing)) + ". Fix the program and go on.")
    from tiger import context
    return (f"{len(failing)} of {len(outcomes)} examples fail on solution.lp, so the work is not done:\n"
            + context.outcome_lines(failing) + "\nRun the parts in question, fix the program, and go on.")


def stream_sessions(log: Path) -> set[str]:
    """Every session id in a Claude Code stream."""
    ids = set()
    for event in kilo_events(log):
        if event.get("session_id"):
            ids.add(event["session_id"])
    return ids


def stream_session(log: Path) -> str | None:
    """The session id of the last result in a Claude Code stream (to resume it)."""
    session = None
    for event in kilo_events(log):
        if event.get("type") == "result":
            session = event.get("session_id") or session
    return session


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
    """With tiger's tools (Kilo's, claude-asp's), as tiger keeps its own solution: when the final solution.lp of root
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


NOISE = ("thinking_tokens",)  # subtypes of the stream's system events left out of the log: progress, one per token


def quiet(log: Path) -> None:
    """The stream without its progress events (thousands of them, one per token of reasoning)."""
    kept = []
    for line in log.read_text().splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            kept.append(line)
            continue
        if not (event.get("type") == "system" and event.get("subtype") in NOISE):
            kept.append(line)
    log.write_text("\n".join(kept) + "\n")


def tool_line(block: dict) -> str:
    name = block.get("name", "?")
    given = block.get("input", {})
    detail = given.get("command") or given.get("file_path") or given.get("pattern") or ""
    return f"{name} {' '.join(str(detail).split())[:100]}".rstrip()


def follow(log: Path, seen: int, say: Callable[[str], None]) -> int:
    """Says the tool calls in the lines of the stream after the first seen; returns how many lines there are."""
    lines = log.read_text().splitlines()
    complete = lines if log.read_text().endswith("\n") else lines[:-1]  # the last one may be half written
    for line in complete[seen:]:
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if event.get("type") == "assistant":
            for block in event.get("message", {}).get("content", []):
                if block.get("type") == "tool_use":
                    say(tool_line(block))
    return max(seen, len(complete))


def last_message(log: Path) -> str:
    for line in reversed(log.read_text().splitlines()):
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if event.get("type") == "result":
            return " ".join(str(event.get("result") or "").split())
    return ""


def read_stream(run: Run, log: Path, say: Callable[[str], None]) -> None:
    """Turns, tokens and tool calls of a Claude Code stream (stream-json): the totals from its result event (the
    usage of each message in the stream is partial); its error, if it ended with one. Lines that are not JSON are
    Claude Code's notices (an unrecognized model name, for one): an error only when there is no result."""
    notices, result, calls = [], None, set()
    asked: dict[str, str] = {}  # the shell commands that search or read templates, by id: their results come later
    for line in log.read_text().splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            if line.strip():
                notices.append(line.strip()[:200])
            continue
        if event.get("type") == "assistant":
            message = event.get("message", {})
            usage = message.get("usage") or {}
            calls.add(message.get("id") or len(calls))  # a line per content block: one call is one message id
            run.llm_calls = len(calls)
            run.tokens += usage.get("output_tokens") or 0
            run.prompt_tokens += (usage.get("input_tokens") or 0) + (usage.get("cache_read_input_tokens") or 0)
            for block in message.get("content", []):
                if block.get("type") == "tool_use":
                    name = block.get("name", "?")
                    run.tools[name] = run.tools.get(name, 0) + 1
                    say(tool_line(block))
                    if tool := template_use.in_shell(str((block.get("input") or {}).get("command", ""))):
                        asked[str(block.get("id"))] = tool
        elif event.get("type") == "user":
            content = event.get("message", {}).get("content")
            for block in content if isinstance(content, list) else []:
                if isinstance(block, dict) and (tool := asked.pop(str(block.get("tool_use_id")), None)):
                    answer = block.get("content")
                    answer = answer if isinstance(answer, str) else " ".join(
                        str(c.get("text", "")) for c in answer or [] if isinstance(c, dict))
                    template_use.count_call(run.template_tools, tool, answer.strip(), bool(block.get("is_error")))
        elif event.get("type") == "result":
            result = event
    for tool in asked.values():  # no result: the session ended first
        template_use.count_call(run.template_tools, tool, "")
    if result is None:
        run.error = run.error or ("; ".join(notices) or "Claude Code gave no result")[:200]
        return
    run.steps = result.get("num_turns") or run.steps
    run.llm_seconds = round((result.get("duration_api_ms") or 0) / 1000, 1)
    if usage := result.get("usage"):
        run.tokens = usage.get("output_tokens") or run.tokens
        run.prompt_tokens = ((usage.get("input_tokens") or 0) + (usage.get("cache_read_input_tokens") or 0)
                             + (usage.get("cache_creation_input_tokens") or 0)) or run.prompt_tokens
    if result.get("is_error") or result.get("subtype", "success") != "success":
        run.error = run.error or str(result.get("result") or result.get("subtype"))[:200]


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
                      f"{instances[0]} of {instances[1]}. Runs that decomposed: {decomposed} of {len(mine)}. Tokens "
                      f"generated: {sum(r.tokens for r in mine)}; read: {sum(r.prompt_tokens for r in mine)}; minutes: "
                      f"{sum(r.seconds for r in mine) / 60:.1f}. "
                      + template_use.total([r.templates for r in mine], [r.template_tools for r in mine])]
    return "\n".join(lines) + "\n"
