"""Kilo working a node, on tiger's screen: `tiger solve PATH --agent kilo`.

Kilo (`kilo run`, headless, configured as tiger bench configures it: the LLM server of tiger's settings, tiger's tools
through tiger's MCP server, Kilo's own editing tools denied, a shell for clingo and commands that only read) works in
the node's folder, with the v2 toolset unless TIGER_MCP_TOOLS says otherwise (the toolset round crk1 measured), and its events (JSON lines) are shown as a tiger session shows its own: a turn per step, its text as
answers, each tool call with its result. tiger's guide (claude_code.guide, MCP variant) reaches it as an instruction
file of its configuration, not as AGENTS.md: nothing is written in the folder but what the tools write.

What the user writes in the screen's box stops the step running and goes to Kilo as the next message of the same
session; Ctrl-C stops it. A run that stops with examples failing (or an answer cut) is asked again, as in tiger bench
(bench.kilo_nudge), KILO_NUDGES times at most.

Kilo's events are kept with the node's conversations, kilo-TIME.jsonl; tiger's MCP server keeps its record next to
them (mcp-TIME-PID.yaml, and the attempts).

A folder with a solution.lp already (a session started again, a draft of the user's) is checked first, as tiger's
own sessions check their draft: Kilo's first message says how it does and to start from it (28 Dec 2026: told nothing,
Kilo wrote a program from scratch over one that passed every example).

Kilo's cache (its catalog of models, 7 MB fetched from the network, and the caches of what it runs, dumbo-asp's
templates) is kept between sessions in cache_folder(); its configuration, data and state are the session's own. Until
Kilo's first answer the screen says what it waits for: Kilo starting, then the model's first answer (a model the
server has to load first takes tens of seconds; 28 Dec 2026: Ollama loaded it again after 5 minutes unused, 27 s).
"""

import json
import os
import subprocess
import tempfile
import time
from datetime import datetime
from pathlib import Path

from tiger.node import CONVERSATIONS, Node

PREFIX = "tiger_"  # Kilo's name of an MCP tool: the server's name, then the tool's


def cache_folder() -> Path:
    """Kilo's cache, kept between sessions: kilo/ in tiger's cache (TIGER_CACHE, default ~/.cache/tiger)."""
    return Path(os.environ.get("TIGER_CACHE") or Path.home() / ".cache" / "tiger") / "kilo"


def asked_model(home: Path) -> int:
    """How many requests Kilo has sent to the model so far, as its log (in its data folder) says."""
    count = 0
    for log in (home / "data" / "kilo" / "log").glob("*.log"):
        try:
            count += log.read_text(errors="replace").count("message=stream ")
        except OSError:
            pass
    return count


def draft_note(outcomes: list) -> str:
    """What Kilo's first message says of the solution.lp already there, by its outcomes on the examples."""
    if not outcomes:
        return ""
    failing = [o.example for o in outcomes if not o.ok]
    if not failing:
        return ("solution.lp is already written: it passes every example. Check it on inputs of your own, one of them "
                "larger; change it only where one comes out wrong.")
    return (f"solution.lp is already written: {len(outcomes) - len(failing)} of {len(outcomes)} examples pass "
            f"(failing: {', '.join(sorted(failing))}). Start from it: fix what fails, do not write it again.")


def tool_name(name: str) -> str:
    """tiger's tools as tiger names them (tiger_write_solution: write_solution); Kilo's own as they are."""
    return name.removeprefix(PREFIX)


def show(event: dict, display, report) -> None:
    """One of Kilo's events on the display: a step is a turn, a text an answer, a tool call its call and result."""
    kind, part = event.get("type"), event.get("part") or {}
    if kind == "step_start":
        report.turns += 1
        display.turn(report.turns, 0)
    elif kind == "text" and (text := (part.get("text") or "").strip()):
        display.answer({"content": text})
    elif kind == "reasoning" and (text := (part.get("text") or "").strip()):
        display.answer({"thinking": text})
    elif kind == "tool_use":
        name = tool_name(part.get("tool") or "?")
        state = part.get("state") or {}
        display.call(name, state.get("input") or {})
        display.result(name, str(state.get("output") or state.get("error") or ""))
        report.tools[name] = report.tools.get(name, 0) + 1
    elif kind == "error":
        error = event.get("error") or part
        display.note(f"Kilo: {error.get('message') or error.get('name') or error}"
                     if isinstance(error, dict) else f"Kilo: {error}")


def follow(log: Path, seen: int, display, report) -> int:
    """The events written to log after the first seen, shown; returns how many there are (a line half written waits
    for the next look)."""
    text = log.read_text()
    lines = text.splitlines()
    if not text.endswith("\n"):
        lines = lines[:-1]
    for line in lines[seen:]:
        try:
            show(json.loads(line), display, report)
        except json.JSONDecodeError:
            pass
    return max(seen, len(lines))


def solve(node: Node, settings, display, message: str = "", minutes: float = 0.0):
    """Kilo on node until every example passes (or it was asked again KILO_NUDGES times, stopped, out of minutes):
    a session.Report, as a tiger session's. message: what to say after the task (a hint)."""
    from tiger import bench, claude_code, mcp_server
    from tiger.session import Report
    report = Report(node)
    folder = node.path / CONVERSATIONS
    folder.mkdir(parents=True, exist_ok=True)
    log = folder / f"kilo-{datetime.now():%Y%m%d-%H%M%S}.jsonl"
    report.conversation = f"{CONVERSATIONS}/{log.name}"
    display.session(node, 0, report.conversation)
    output = int(os.environ.get(bench.CLAUDE_OUTPUT_ENV, "8000") or 0) or 32000
    start = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="tiger-kilo-") as temporary:
        home = Path(temporary) / "home"
        (home / "config" / "kilo").mkdir(parents=True)
        guide = Path(temporary) / "AGENTS.md"
        guide.write_text(claude_code.guide(node, "mcp"))
        tools = mcp_server.toolset(os.environ.get(mcp_server.Toolsets.ENV, "v2"))
        config = bench.kilo_config(settings, node.path, output, tools=tools) | {"instructions": [str(guide)]}
        (home / "config" / "kilo" / "kilo.jsonc").write_text(json.dumps(config, indent=2))
        env = bench.kilo_environment(settings, home, node.path, node.root.path)
        cache = cache_folder()
        cache.mkdir(parents=True, exist_ok=True)
        env["XDG_CACHE_HOME"] = str(cache)  # not the session's own: no catalog fetched again at each start
        errors = Path(temporary) / "stderr"
        note = ""
        if node.solution is not None and node.solution.strip():  # a draft already: checked, and Kilo told so
            display.preparing("checking the draft on the examples")
            from tiger import checks
            outcomes = checks.check_all(node)
            display.examples(node, outcomes)
            note = draft_note(outcomes)
        text = bench.KILO_PROMPT + "".join(f"\n\n{t}" for t in (note, message) if t.strip())
        session, nudges, seen = None, 0, 0
        log.write_text("")
        while True:
            args = [bench.kilo_command(), "run", "--pure", "--format", "json", "--dir", str(node.path)]
            if session:
                args += ["--session", session]
            heard: list[str] = []
            with log.open("a") as out, errors.open("w") as err:
                process = subprocess.Popen([*args, text], cwd=node.path, env=env, stdout=out, stderr=err,
                                           stdin=subprocess.DEVNULL, text=True, start_new_session=True)
                before, waiting, asked = seen, "", asked_model(home)  # until Kilo's first event: what it waits for
                while process.poll() is None:
                    time.sleep(0.5)
                    seen = follow(log, seen, display, report)
                    if seen == before:
                        now = ("waiting for the model's first answer (a server loading the model takes a while)"
                               if asked_model(home) > asked else "starting Kilo and tiger's tools")
                        if now != waiting:
                            waiting = now
                            display.preparing(now)
                    if display.stop_wanted():
                        report.ended = "stopped"
                    elif minutes and time.monotonic() - start > minutes * 60:
                        report.ended = "minutes"
                    elif heard := display.heard():
                        pass
                    else:
                        continue
                    bench.kill_group(process)
                    break
            seen = follow(log, seen, display, report)
            if report.ended:
                break
            session = session or bench.kilo_session(log)
            if heard:  # the user's words: the next message of the same session
                text = "\n".join(heard)
                display.note("what you wrote goes to Kilo")
                continue
            if session is None:  # Kilo said nothing: it did not start
                report.ended = "error"
                report.reason = " ".join(errors.read_text().split())[-300:] or "Kilo did not start"
                break
            text = bench.kilo_nudge(log, node, node.root.path)
            if not text:
                report.ended = "done"
                break
            if nudges >= bench.KILO_NUDGES:
                report.ended = "turns"
                report.reason = text.splitlines()[0]
                break
            nudges += 1
            display.note(f"asked again: {text.splitlines()[0]}")
    report.seconds = round(time.monotonic() - start, 1)
    display.end(report)
    return report
