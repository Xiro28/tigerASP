"""Kilo on tiger's screen (tiger/kilo.py): a fake kilo writes Kilo's events, and a display records what it is shown."""

import json
import sys

import yaml

from tiger import bench, kilo
from tiger.display import Display
from tiger.node import CONVERSATIONS, Node, init

# A fake `kilo run`: its events on stdout, as Kilo writes them. The first run writes a wrong solution.lp; asked again
# in its session it writes the right one. With SLOW, the first run waits (to be stopped by what the user writes).
FAKE = '''#!PYTHON
import json, os, sys, time
from pathlib import Path
args = sys.argv[1:]
here = Path(args[args.index("--dir") + 1])
config = Path(os.environ["XDG_CONFIG_HOME"]) / "kilo" / "kilo.jsonc"
with open(os.environ["CALLS"], "a") as calls:
    seen = {f: (here / f).read_text() for f in ("problem.md", "problem.lp", "AGENTS.md") if (here / f).exists()}
    calls.write(json.dumps({"args": args, "config": json.loads(config.read_text()), "seen": seen,
                            "cache": os.environ.get("XDG_CACHE_HOME")}) + "\\n")
if os.environ.get("LOADING"):  # a slow start, then a model the server loads: Kilo's own log says it asked
    time.sleep(1.5)
    log = Path(os.environ["XDG_DATA_HOME"]) / "kilo" / "log"
    log.mkdir(parents=True, exist_ok=True)
    with open(log / "opencode.log", "a") as f:
        f.write("level=INFO message=stream providerID=tiger\\n")
    time.sleep(1.5)
def say(kind, **part):
    print(json.dumps({"type": kind, "sessionID": "ses_1", "part": part}), flush=True)
again = "--session" in args
say("step_start")
say("text", text="I write the program." if not again else "I fix it.")
if os.environ.get("SLOW") and not again:
    time.sleep(30)
program = "a(X) :- p(X)." if again else "a(1)."
(here / "solution.lp").write_text(program + "\\n")
say("tool_use", tool="tiger_write_solution",
    state={"status": "completed", "input": {"program": program}, "output": "tiger ran solution.lp"})
say("step_finish", reason="stop", tokens={"output": 5})
'''


class Recorder(Display):
    def __init__(self, heard=()):
        self.events, self.waiting = [], list(heard)

    def session(self, node, level, conversation, went_on=""):
        self.events.append(("session", conversation))

    def turn(self, number, turns, context=0):
        self.events.append(("turn", number, turns))

    def answer(self, message):
        self.events.append(("answer", message.get("content")))

    def call(self, name, arguments):
        self.events.append(("call", name))

    def result(self, name, text):
        self.events.append(("result", name, text))

    def note(self, text):
        self.events.append(("note", text))

    def preparing(self, text):
        self.events.append(("preparing", text))

    def end(self, report):
        self.events.append(("end", report.ended))

    def heard(self):
        said, self.waiting = self.waiting, []
        return said


def problem(tmp_path) -> Node:
    n = init(tmp_path / "n", "N", ["p/1"], ["a/1"])
    (n.path / "examples" / "e.in.lp").write_text("p(1). p(2).\n")
    (n.path / "examples" / "e.expect.yaml").write_text(yaml.safe_dump({"all": ["a(1). a(2)."]}))
    return n


def fake(tmp_path, monkeypatch, slow=False):
    script = tmp_path / "kilo"
    script.write_text(FAKE.replace("PYTHON", sys.executable))
    script.chmod(0o755)
    monkeypatch.setenv(bench.KILO_ENV, str(script))
    monkeypatch.setenv("CALLS", str(tmp_path / "calls"))
    if slow:
        monkeypatch.setenv("SLOW", "1")
    return lambda: [json.loads(line) for line in (tmp_path / "calls").read_text().splitlines()]


def settings():
    from types import SimpleNamespace
    return SimpleNamespace(url="http://server:11434", model="m", num_ctx=8192, key="")


def test_kilo_is_shown_as_a_session_and_asked_again_until_the_examples_pass(tmp_path, monkeypatch):
    n = problem(tmp_path)
    calls = fake(tmp_path, monkeypatch)
    monkeypatch.delenv("TIGER_MCP_TOOLS", raising=False)
    display = Recorder()
    report = kilo.solve(n, settings(), display)
    assert report.ended == "done" and report.turns == 2 and report.tools == {"write_solution": 2}
    events = display.events
    assert events[0][0] == "session" and events[0][1].startswith(f"{CONVERSATIONS}/kilo-")
    assert ("turn", 1, 0) in events and ("answer", "I write the program.") in events
    assert ("call", "write_solution") in events  # tiger's tool, as tiger names it
    assert any(e[0] == "note" and e[1].startswith("asked again: 1 of 1 examples fail") for e in events)
    assert events[-1] == ("end", "done") and n.solution == "a(X) :- p(X).\n"
    made = calls()
    assert len(made) == 2 and "--session" not in made[0]["args"] and made[1]["args"][-3:-1] == ["--session", "ses_1"]
    config = made[0]["config"]
    assert config["mcp"]["tiger"]["command"] == ["tiger", "mcp", str(n.path), "--tools", "v2"]  # on this folder, v2
    assert len(config["instructions"]) == 1  # tiger's guide, from a file out of the folder
    assert not (n.path / "AGENTS.md").exists()
    [log] = (n.path / CONVERSATIONS).glob("kilo-*.jsonl")
    assert sum(1 for line in log.read_text().splitlines() if '"tool_use"' in line) == 2


def test_the_toolset_is_v2_unless_the_switch_says_otherwise(tmp_path, monkeypatch):
    n = problem(tmp_path)
    calls = fake(tmp_path, monkeypatch)
    monkeypatch.setenv("TIGER_MCP_TOOLS", "")
    kilo.solve(n, settings(), Recorder())
    assert calls()[0]["config"]["mcp"]["tiger"]["command"] == ["tiger", "mcp", str(n.path)]  # the seven tools


def test_what_the_user_writes_stops_the_step_and_goes_on_in_the_session(tmp_path, monkeypatch):
    n = problem(tmp_path)
    calls = fake(tmp_path, monkeypatch, slow=True)
    display = Recorder(heard=["use p/1 for every a"])
    report = kilo.solve(n, settings(), display)
    assert report.ended == "done"
    made = calls()
    assert len(made) == 2 and made[1]["args"][-1] == "use p/1 for every a"
    assert ("note", "what you wrote goes to Kilo") in display.events


def test_tool_names_and_errors():
    from tiger.session import Report
    display, report = Recorder(), Report(None)
    kilo.show({"type": "tool_use", "part": {"tool": "read", "state": {"input": {"filePath": "x"}, "error": "no"}}},
              display, report)
    kilo.show({"type": "error", "error": {"name": "APIError", "message": "server down"}}, display, report)
    assert display.events == [("call", "read"), ("result", "read", "no"), ("note", "Kilo: server down")]


def test_kilo_on_the_screen(tmp_path, monkeypatch):
    """The same run on tiger's screen: its calls are blocks, its end the screen's end."""
    import asyncio
    from tiger.tui import TigerApp
    n = problem(tmp_path)
    fake(tmp_path, monkeypatch)

    async def drive():
        app = TigerApp(lambda display: kilo.solve(n, settings(), display), about="solve · kilo")
        async with app.run_test() as pilot:
            for _ in range(200):
                await pilot.pause(0.05)
                if app.finished:
                    break
            await pilot.pause(0.1)
            out = io.StringIO()
            app.record(Console(file=out, width=100))
            return app, out.getvalue()

    import io
    from rich.console import Console
    app, record = asyncio.run(drive())
    assert app.finished and app.outcome.ended == "done"
    assert "write_solution" in record and "I fix it." in record and "asked again" in record


def test_kilo_template_finds_the_problem_in_problem_lp(tmp_path, monkeypatch):
    """tiger bench's kilo-template: problem.md moved to problem.lp in Kilo's copy, its guide and prompt saying so;
    the tree's own problem.md as it was."""
    from tiger import problem_lp
    n = problem(tmp_path)
    before = (n.path / "problem.md").read_text()
    calls = fake(tmp_path, monkeypatch)
    run = bench.kilo(n, settings(), 1, template=True)
    assert run.agent == bench.KILO_TEMPLATE and n.solution == "a(X) :- p(X).\n"
    first = calls()[0]
    assert first["args"][-1] == problem_lp.PROMPT
    seen = first["seen"]
    assert seen["problem.lp"].startswith("% N\n\n__template__(\"N\").") and '__test__("e")' in seen["problem.lp"]
    assert seen["problem.md"].endswith(problem_lp.POINTER) and problem_lp.GUIDE_TO in seen["AGENTS.md"]
    assert (n.path / "problem.md").read_text() == before and not (n.path / "problem.lp").exists()


def test_kilo_keeps_its_cache_and_the_screen_says_what_it_waits_for(tmp_path, monkeypatch):
    """Kilo's cache (its catalog of models) is kept between sessions in tiger's cache; until its first event the
    screen says what it waits for: Kilo starting, then (its log says it asked) the model's first answer."""
    n = problem(tmp_path)
    calls = fake(tmp_path, monkeypatch)
    monkeypatch.setenv("TIGER_CACHE", str(tmp_path / "cache"))
    monkeypatch.setenv("LOADING", "1")
    display = Recorder()
    kilo.solve(n, settings(), display)
    assert {c["cache"] for c in calls()} == {str(tmp_path / "cache" / "kilo")}
    said = [e[1] for e in display.events if e[0] == "preparing"]
    assert said[:2] == ["starting Kilo and tiger's tools",
                        "waiting for the model's first answer (a server loading the model takes a while)"]
    first_turn = next(i for i, e in enumerate(display.events) if e[0] == "turn")
    assert all(e[0] != "preparing" for e in display.events[first_turn:first_turn + 3])


def test_a_draft_already_there_is_checked_and_kilo_is_told(tmp_path, monkeypatch):
    """A folder with a solution.lp already: checked first (the screen shows it), and Kilo's first message says how it
    does and to start from it, not to write it again."""
    calls = fake(tmp_path, monkeypatch)
    n = problem(tmp_path)
    n.write_solution("a(X) :- p(X).\n")  # passes the example
    display = Recorder()
    kilo.solve(n, settings(), display)
    first = calls()[0]["args"][-1]
    assert "solution.lp is already written: it passes every example" in first
    assert ("preparing", "checking the draft on the examples") in display.events
    m = problem(tmp_path / "m")
    m.write_solution("a(1).\n")  # fails it
    kilo.solve(m, settings(), Recorder())
    first = calls()[-2]["args"][-1] if "--session" in calls()[-1]["args"] else calls()[-1]["args"][-1]
    assert "0 of 1 examples pass (failing: e). Start from it" in first
    assert kilo.draft_note([]) == ""
