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
number in `models`); `judge: judge.py NAME` for the checker. A problem scored on its derby is left out.

Results in results/tiger-bench/<time>-<label>/: summary.md, runs.jsonl, and the tree of every run (the agent's
conversations, attempts and subproblems, as `tiger status` shows them).
"""

import json
import os
import shutil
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

from tiger import asp, attempts, checks
from tiger.node import EXAMPLES, HOLDOUT, Node

PROBLEMS = Path(__file__).resolve().parent.parent / "benchmarks" / "problems"
RESULTS = Path(__file__).resolve().parent.parent / "results" / "tiger-bench"
SEEN = 2  # instances shown with the example: the smallest and the largest
REFERENCE_MODELS = 50  # answer sets of the reference enumerated
REFERENCE_ALL = 10  # with at most this many, the expectation lists them all
REFERENCE_TIMEOUT = 60.0
HOLDOUT_TIMEOUT = 60  # seconds per clingo call on a holdout instance
JUDGE_FOLDER = ".judge"
HOLDOUT_ONLY = "h_"  # instances named h_*: never shown as examples (added to make the holdout larger)
LEFT_OUT = {"derby": "scored on the entertainment of an order (bench.py): no expectation says it"}

JUDGE = '''"""The contest's checker of {problem}, as tiger's judge: the atoms of an answer set on stdin, one per line; the
instance as the argument. Exit 0 when the checker accepts it (written by tiger bench)."""
import importlib.util, subprocess, sys, tempfile
from pathlib import Path

FOLDER = Path(__file__).resolve().parent / ".judge"  # the checker, convert.py and the contest's inputs
instance = sys.argv[1]
atoms = [line.strip() for line in sys.stdin if line.strip()]
spec = importlib.util.spec_from_file_location("convert", FOLDER / "convert.py")
convert = importlib.util.module_from_spec(spec)
spec.loader.exec_module(convert)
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
    sys.exit(0)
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


def make_tree(folder: Path, dest: Path) -> Node:
    """The tree of a benchmark problem (LeftOut when tiger cannot score it)."""
    meta = yaml.safe_load((folder / "meta.yaml").read_text()) or {}
    instances = sorted((folder / "instances").glob("*.lp"))
    example = folder / "instances" / "example.lp"
    seen = ([example] if example.exists() else []) + seen_instances(folder)
    holdout = [f for f in instances if f not in seen]
    plan = [(f, EXAMPLES, e) for f in seen if (e := expectation(folder, meta, f)) is not None]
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
        (dest / "judge.py").write_text(JUDGE.format(problem=folder.name))
        (dest / JUDGE_FOLDER / "instances").mkdir(parents=True)
        for name in ("convert.py", "checker.py", "check.py"):
            if (folder / name).exists():
                shutil.copy(folder / name, dest / JUDGE_FOLDER / name)
        for f, _, e in plan:
            if "judge" in e:
                shutil.copy(f.with_suffix(".in"), dest / JUDGE_FOLDER / "instances" / f"{f.stem}.in")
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

    @property
    def holdout_correct(self) -> bool:
        return self.holdout_total > 0 and self.holdout_passed == self.holdout_total


def tree_nodes(root: Node) -> list[Node]:
    return [root, *root.descendants()]


def measure(run: Run, root: Node) -> None:
    """What the tree holds at the end: its status, scores, size, attempts and LLM calls."""
    from tiger import tree
    from tiger.llm import CONVERSATION_SUFFIXES, load_conversation, tool_calls_of
    run.status = "accepted" if tree.accepted(root) else checks.status(root)  # accepted: fails only examples the
    # model kept against a solution that passes every example of the human
    outcomes = checks.check_all(root)
    run.examples = f"{sum(o.ok for o in outcomes)}/{len(outcomes)}"
    holdout = checks.check_all(root, holdout=True)
    run.holdout_passed, run.holdout_total = sum(o.ok for o in holdout), len(holdout)
    if run.agent == "tiger" and run.started:  # the first attempt of the root that passed every example
        passing = [a for a in attempts.all_of(root) if a.info.get("total") and a.info.get("passed") == a.info["total"]]
        if passing:
            first = min(datetime.fromisoformat(str(a.info["time"])) for a in passing)
            run.first_pass = max(0.0, (first - datetime.fromisoformat(run.started)).total_seconds())
    nodes = tree_nodes(root)
    run.nodes = len(nodes)
    run.depth = max(len(n.template_name.split("/")) - 1 for n in nodes)
    for n in nodes:
        for a in attempts.all_of(n):
            run.attempts += 1
            action = a.info.get("action", "?")
            run.actions[action] = run.actions.get(action, 0) + 1
        folder = n.path / "conversations"
        for f in sorted(folder.iterdir()) if folder.is_dir() else []:
            if f.suffix not in CONVERSATION_SUFFIXES:
                continue
            saved = load_conversation(f)
            if not isinstance(saved, dict):  # not a conversation: the todo list (todo.yaml), ...
                continue
            for call in saved.get("calls", []):
                run.llm_calls += 1
                run.prompt_tokens += call.get("prompt_tokens") or 0
                run.tokens += call.get("tokens") or 0
                run.llm_seconds += call.get("seconds") or 0
            for message in saved.get("messages", []):  # its tool calls (check, run, submit, ...)
                for call in tool_calls_of(message):
                    run.tools[call.name] = run.tools.get(call.name, 0) + 1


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
CLAUDE_PROMPT = """Write an answer set program for clingo 5.8, in the file solution.lp of this folder, that solves the \
problem described in problem.md. Its front matter gives the interface: the input predicates, given as facts by \
each instance, and the output predicates, which the program must define.

The examples are in examples/: NAME.in.lp holds the input facts of an instance, NAME.expect.yaml what the answer \
sets of the program, projected on the output predicates, must be: sat (there is an answer set, or none), models \
(how many), contains (outputs that must be answer sets), rejects (outputs that must not), all (exactly these \
outputs), optimum (the optimal cost, when the program optimizes), brave / cautious / never (atoms true in some / \
every / no answer set), judge (the problem's own checker must accept every answer set). The program is scored on \
other instances too, which you do not see: it must be correct in general, not only on the examples.

Run `tiger check .` to test solution.lp on every example (it says which expectation fails and why); you can also \
run `clingo` directly. Put files of your own (test instances, other encodings) in scratch/: only this folder can \
be written, and the shell runs clingo, tiger check and commands that only read (cat, ls, head, grep, diff, ...). Do not change \
problem.md or the examples. Stop when every example passes."""

# Claude Code's shell in tiger bench: clingo, tiger check, and commands that only read (each part of a command with
# && ; | is checked on its own). Not find, timeout, loops, echo or an interpreter: they can run or write anything.
CLAUDE_BASH = ("clingo", "time clingo", "tiger check", "cat", "ls", "head", "tail", "wc", "grep", "sort", "uniq",
               "diff", "which", "pwd", "cd")


def claude_command() -> str:
    found = os.environ.get(CLAUDE_ENV) or shutil.which("claude")
    if not found and (home := Path.home() / ".local" / "bin" / "claude").exists():
        found = str(home)
    if not found:
        raise LeftOut(f"no claude command: set {CLAUDE_ENV}")
    return found


def claude_environment(settings, config: Path) -> dict[str, str]:
    """Claude Code on the LLM server of settings (its Anthropic-compatible API: Ollama 0.14 or later), with a
    configuration of its own (no user settings, memory, CLAUDE.md, plugins or MCP servers)."""
    env = {k: v for k, v in os.environ.items() if not k.startswith(("ANTHROPIC_", "CLAUDE_"))}
    env |= {"ANTHROPIC_BASE_URL": settings.url, "ANTHROPIC_AUTH_TOKEN": settings.key or "ollama",
            "ANTHROPIC_API_KEY": "", "ANTHROPIC_MODEL": settings.model, "ANTHROPIC_SMALL_FAST_MODEL": settings.model,
            "ANTHROPIC_DEFAULT_OPUS_MODEL": settings.model, "ANTHROPIC_DEFAULT_SONNET_MODEL": settings.model,
            "ANTHROPIC_DEFAULT_HAIKU_MODEL": settings.model, "CLAUDE_CONFIG_DIR": str(config),
            "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1", "DISABLE_AUTOUPDATER": "1",
            "PATH": f"{Path(sys.executable).parent}{os.pathsep}{os.environ.get('PATH', '')}"}  # tiger, clingo
    return env


def claude_code(root: Node, settings, minutes: float, say: Callable[[str], None] = lambda text: None) -> Run:
    """Claude Code on a copy of root's tree, outside the repository and without the holdout (nor the judge's
    holdout inputs), in dontAsk mode: it may read and write in that folder and run clingo and `tiger check`. Its
    solution.lp (and the attempts `tiger check` recorded) come back to root; the examples it may have changed do
    not. Its stream (claude-code.jsonl in root, without its progress events) gives its turns, tokens and tool calls;
    a recording proxy between it and the LLM server gives its conversation, prompts included (claude-code.yaml)."""
    from tiger.llm import to_yaml
    from tiger.proxy import Recorder, anthropic_conversation
    run = Run(problem="", run=0, folder=str(root.path), agent="claude-code",
              started=datetime.now().isoformat(timespec="seconds"))
    command = claude_command()
    holdout = {e.name for e in root.holdout}
    with tempfile.TemporaryDirectory(prefix="tiger-cc-") as temporary:
        work = Path(temporary) / "problem"
        shutil.copytree(root.path, work, ignore=shutil.ignore_patterns(HOLDOUT, "conversations"))
        for name in holdout:
            (work / JUDGE_FOLDER / "instances" / f"{name}.in").unlink(missing_ok=True)
        config = Path(temporary) / "config"
        config.mkdir()
        (work / "scratch").mkdir(exist_ok=True)
        allowed = [f"Read(/{work}/**)", f"Edit(/{work}/**)", f"Write(/{work}/**)", "Glob", "Grep", "TodoWrite",
                   *(f"Bash({c}:*)" for c in CLAUDE_BASH)]
        args = [command, "-p", CLAUDE_PROMPT, "--model", settings.model, "--output-format", "stream-json", "--verbose",
                "--permission-mode", "dontAsk", "--strict-mcp-config", "--allowedTools", *allowed]
        log = root.path / "claude-code.jsonl"
        say(f"Claude Code ({command}) with {settings.model} on {settings.url}, in {work}; its stream: {log}")
        start = time.monotonic()
        with log.open("w") as out, Recorder(settings.url) as proxy:
            env = claude_environment(settings, config) | {"ANTHROPIC_BASE_URL": proxy.url}
            process = subprocess.Popen(args, cwd=work, env=env, stdout=out,
                                       stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, text=True)
            seen = 0  # the lines of the stream said so far: its tool calls are said while it runs
            run.stopped = "done"
            snapshots: list[tuple[float, str]] = []  # solution.lp each time it changed, with the seconds since start
            while process.poll() is None:
                snapshot(work / "solution.lp", snapshots, start)
                if time.monotonic() - start > minutes * 60:
                    process.kill()
                    process.wait()
                    run.stopped = "minutes"
                    break
                time.sleep(1)
                seen = follow(log, seen, say)
            follow(log, seen, say)
            snapshot(work / "solution.lp", snapshots, start)
        run.seconds = round(time.monotonic() - start, 1)
        recorded = anthropic_conversation(proxy.exchanges)
        (root.path / "claude-code.yaml").write_text(to_yaml(recorded))
        quiet(log)
        if (work / "solution.lp").exists():
            shutil.copy(work / "solution.lp", root.path / "solution.lp")
        if (work / "attempts").is_dir():
            shutil.copytree(work / "attempts", root.path / "attempts", dirs_exist_ok=True)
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
    run.first_pass = first_passing(root, snapshots)
    if final := last_message(log):
        say(f"its last message: {final[:300]}")
    if run.error:
        say(f"error: {run.error}")
    return run


def snapshot(file: Path, snapshots: list[tuple[float, str]], start: float) -> None:
    """solution.lp now, when it changed since the last snapshot."""
    try:
        code = file.read_text()
    except OSError:
        return
    if code.strip() and (not snapshots or snapshots[-1][1] != code):
        snapshots.append((round(time.monotonic() - start, 1), code))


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
        elif event.get("type") == "result":
            result = event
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
             "attempts | actions | LLM calls | tokens out | minutes |",
             "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in runs:
        mark = " ✓" if r.holdout_correct else ""
        actions = "; ".join(", ".join(f"{k} {v}" for k, v in sorted(d.items())) for d in (r.actions, r.tools) if d)
        lines.append(f"| {r.problem} | {r.agent} | {r.run} | {r.holdout_passed}/{r.holdout_total}{mark} | {r.examples} | {r.status} "
                     f"| {r.stopped}{' (' + r.error[:60] + ')' if r.error else ''} "
                     f"| {'-' if r.first_pass is None else f'{r.first_pass / 60:.1f}'} | {r.steps} | {r.nodes} | {r.depth} "
                     f"| {r.attempts} | {actions} | {r.llm_calls} | {r.tokens} | {r.seconds / 60:.1f} |")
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
                      f"{sum(r.seconds for r in mine) / 60:.1f}."]
    return "\n".join(lines) + "\n"
