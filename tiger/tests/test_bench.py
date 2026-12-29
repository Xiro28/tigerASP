"""tiger bench: the trees made from the benchmark problems, a run with a scripted LLM, the judge expectation."""

import shutil
from pathlib import Path

import pytest
import yaml

from tiger import bench, checks
from tiger.session import Session
from tiger.node import Node, init
from tiger.tests.test_session import Tools
from tiger.tests.test_cli import run

SUDOKU = bench.PROBLEMS / "sudoku"


def expect(node: Node, kind: str, name: str) -> dict:
    return yaml.safe_load((node.path / kind / f"{name}.expect.yaml").read_text())


def test_a_tree_from_a_problem_with_a_reference(tmp_path):
    root = bench.make_tree(SUDOKU, tmp_path / "sudoku")
    assert root.outputs == ["assign/3"] and "assign/3" not in root.inputs and root.inputs
    seen = {e.name for e in root.examples}
    assert "example" in seen and len(seen) == 3 and not seen & {e.name for e in root.holdout}
    kind = "examples" if "u1_conflict" in seen else "holdout"  # no answer set, by the reference
    assert expect(root, kind, "u1_conflict")["sat"] is False
    assert all(expect(root, "holdout", e.name)["timeout"] == bench.HOLDOUT_TIMEOUT for e in root.holdout)
    reference = (SUDOKU / "reference.lp").read_text()  # the reference passes every example and the holdout
    assert all(o.ok for o in checks.check_all(root, code=reference))
    assert all(o.ok for o in checks.check_all(root, code=reference, holdout=True))


def test_a_problem_may_hide_the_templates_that_solve_it(tmp_path):
    root = bench.make_tree(bench.PROBLEMS / "graeco_latin_scratch", tmp_path / "gl")
    assert root.meta["hide_templates"] == ["@dumbo/*Latin*", "@dumbo/Sudoku"]
    assert "hide_templates" not in bench.make_tree(bench.PROBLEMS / "graeco_latin", tmp_path / "plain").meta


def test_a_tree_from_official_solutions(tmp_path):
    root = bench.make_tree(bench.PROBLEMS / "hot_pots", tmp_path / "pots")
    assert "example" not in {e.name for e in root.examples}  # nothing says what it must give: left out
    name = root.examples[0].name
    official = (bench.PROBLEMS / "hot_pots" / "instances" / f"{name}.expected").read_text()
    assert expect(root, "examples", name) == {"all": [bench.facts_of(official.replace(".", " ").split())]}


def test_a_tree_scored_by_the_contests_checker(tmp_path):
    root = bench.make_tree(bench.PROBLEMS / "hashi", tmp_path / "hashi")
    assert expect(root, "examples", "example") == {"judge": "judge.py example"}
    assert (root.path / "judge.py").exists()
    root.write_solution("bridge(1,1,1,2,1) :- island(1,1,1).\n")  # nonsense: the checker rejects it
    [outcome] = [o for o in checks.check_all(root) if o.example == "example"]
    assert outcome.status == "fail" and ("judge" in outcome.reason)


def test_the_judge_expectation(tmp_path):
    root = init(tmp_path / "r", "R", ["n/1"], ["p/1"])
    (root.path / "even.py").write_text("import sys\natoms = sys.stdin.read().split()\n"
                                       "sys.exit(0 if all(int(a[2:-1]) % 2 == 0 for a in atoms) else print('odd') or 1)\n")
    (root.path / "examples" / "e.in.lp").write_text("n(1..4).\n")
    (root.path / "examples" / "e.expect.yaml").write_text("judge: even.py\n")
    root.write_solution("p(X) :- n(X), X \\ 2 = 0.\n")
    assert checks.status(root) == "solved"
    root.write_solution("p(X) :- n(X).\n")
    [o] = checks.check_all(root)
    assert o.status == "fail" and "the judge rejects an answer set: odd" in o.reason
    root.write_solution(":- n(1).\n")
    assert "needs an answer set" in checks.check_all(root)[0].reason
    assert checks.contradictions(checks.spec_of_data({"sat": False, "judge": "x.py"}))


def test_a_run_and_its_summary(tmp_path):
    root = bench.make_tree(SUDOKU, tmp_path / "sudoku")
    reference = (SUDOKU / "reference.lp").read_text()
    llm = Tools([("write", {"program": reference})], [("done", {"reason": "it passes"})])
    result = bench.solve(root, Session(llm, turns=10), sessions=2, minutes=5)
    result.problem, result.run = "sudoku", 1
    bench.measure(result, root)
    assert result.stopped == "done" and result.status == "solved" and result.holdout_correct
    assert result.actions == {"draft": 1} and result.steps == 2 and result.sessions == 1
    assert result.tools == {"write": 1, "done": 1}
    text = bench.summary([result], {"model": "scripted"})
    assert result.first_pass is not None and result.first_pass < 60  # its first attempt passed every example
    assert "| sudoku | tiger | 1 |" in text and "✓" in text and "holdout all correct in 1 of 1 runs" in text
    assert "tiger: passed every example in 1 of 1 runs, after 0." in text


def test_bench_command_lists_and_prepares(tmp_path):
    listed = run("bench", "--list")
    assert "minizinc_derby" in listed and "left out" not in listed  # every problem is scored
    run("bench", "-p", "sudoku", "--prepare", tmp_path / "trees")
    assert Node(tmp_path / "trees" / "sudoku").holdout
    run("bench", "-p", "nonexistent", code=2)


FAKE_CLAUDE = '''#!/usr/bin/env python3
import json, os, shutil, sys
from pathlib import Path
here = Path.cwd()
seen = {"holdout": (here / "holdout").exists(), "config": os.environ["CLAUDE_CONFIG_DIR"],
        "base": os.environ["ANTHROPIC_BASE_URL"], "model": sys.argv[sys.argv.index("--model") + 1],
        "dontAsk": "dontAsk" in sys.argv,
        "told": sys.argv[sys.argv.index("--append-system-prompt") + 1] if "--append-system-prompt" in sys.argv else ""}
shutil.copy(os.environ["REFERENCE"], here / "solution.lp")
first = sorted((here / "examples").glob("*.expect.yaml"))[0]
first.write_text("sat: false\\n")  # an example changed: it must not count
print(json.dumps({"type": "assistant", "message": {"id": "m1", "usage": {"input_tokens": 100, "output_tokens": 0},
      "content": [{"type": "thinking", "thinking": "a block of the same call"}]}}))
print(json.dumps({"type": "assistant", "message": {"id": "m1", "usage": {"input_tokens": 100, "output_tokens": 7},
      "content": [{"type": "tool_use", "name": "Bash", "input": {"command": "tiger check ."}}]}}))
print("[claude-code:unrecognized_model] a notice, not an error")
print(json.dumps({"type": "result", "subtype": "success", "num_turns": 3, "duration_api_ms": 1500, "is_error": False,
      "usage": {"input_tokens": 50, "cache_read_input_tokens": 200, "output_tokens": 70}, "result": json.dumps(seen)}))
Path(os.environ["SEEN"]).write_text(json.dumps(seen))
'''


def test_claude_code_on_a_copy_of_the_tree(tmp_path, monkeypatch):
    import json
    from tiger.llm import Settings
    fake = tmp_path / "claude"
    fake.write_text(FAKE_CLAUDE)
    fake.chmod(0o755)
    monkeypatch.setenv(bench.CLAUDE_ENV, str(fake))
    monkeypatch.setenv("REFERENCE", str(SUDOKU / "reference.lp"))
    monkeypatch.setenv("SEEN", str(tmp_path / "seen.json"))
    root = bench.make_tree(SUDOKU, tmp_path / "sudoku")
    said = []
    result = bench.claude_code(root, Settings(model="m", url="http://server"), 1, say=said.append)
    seen = json.loads((tmp_path / "seen.json").read_text())
    assert seen == {"holdout": False, "config": seen["config"], "base": seen["base"], "model": "m", "dontAsk": True,
                    "told": bench.CLAUDE_TOOLS_NOTE}  # how to call tools: a small model wrote them as text
    assert seen["base"].startswith("http://127.0.0.1:")  # the recording proxy, in front of http://server
    assert "messages: []" in (root.path / "claude-code.yaml").read_text()  # it made no LLM call
    assert not seen["config"].startswith(str(Path.home()))  # a configuration of its own
    assert result.stopped == "done" and result.steps == 3 and result.llm_calls == 1 and result.tokens == 70
    assert result.prompt_tokens == 250 and "notice" not in result.error
    assert result.tools == {"Bash": 1} and "Bash tiger check ." in said
    assert said[0].startswith("Claude Code (") and said[-2].startswith("its last message: {")
    assert said[-1] == "error: it changed the examples example (scored on the original ones)"
    assert "changed the examples" in result.error
    bench.measure(result, root)
    assert result.holdout_correct and result.status == "solved"  # scored on the original examples
    assert (root.path / "claude-code.jsonl").exists()
    text = bench.summary([result], {})
    assert "| claude-code |" in text and "holdout all correct in 1 of 1" in text
    assert result.first_pass is not None  # its solution.lp, seen by the snapshots, passed every example


LAZY_CLAUDE = '''#!/usr/bin/env python3
import json, os, shutil, sys
from pathlib import Path
with open(os.environ["ASKED"], "a") as asked:
    asked.write(json.dumps(sys.argv[1:3] + (sys.argv[sys.argv.index("--resume"):][:2] if "--resume" in sys.argv else [])) + "\\n")
if "--resume" in sys.argv:  # asked again: it writes the solution now
    shutil.copy(os.environ["REFERENCE"], Path.cwd() / "solution.lp")
print(json.dumps({"type": "result", "subtype": "success", "num_turns": 1, "is_error": False, "session_id": "s1",
      "result": "Edit[ARGS]{...}"}))
'''


def test_claude_code_that_stops_early_is_asked_again(tmp_path, monkeypatch):
    """Bare Claude Code that ends its turn with the work undone (a tool call written as text, for one) is asked
    again in its session, as Kilo is, until the examples pass."""
    import json
    from tiger.llm import Settings
    fake = tmp_path / "claude"
    fake.write_text(LAZY_CLAUDE)
    fake.chmod(0o755)
    monkeypatch.setenv(bench.CLAUDE_ENV, str(fake))
    monkeypatch.setenv("REFERENCE", str(SUDOKU / "reference.lp"))
    monkeypatch.setenv("ASKED", str(tmp_path / "asked"))
    marker = tmp_path / "session-done"
    monkeypatch.setenv(bench.SESSION_DONE_ENV, str(marker))
    replay = bench.first_passing
    monkeypatch.setattr(bench, "first_passing", lambda *a: (marker.exists() or None) and replay(*a))  # the GPU is
    # free before the snapshots are replayed (clingo only, minutes on a hard problem)
    root = bench.make_tree(SUDOKU, tmp_path / "sudoku")
    said = []
    result = bench.claude_code(root, Settings(model="m", url="http://server"), 1, say=said.append)
    assert result.first_pass is not None and marker.read_text() == "sudoku claude-code\n"
    asked = [json.loads(line) for line in (tmp_path / "asked").read_text().splitlines()]
    assert len(asked) == 2 and asked[0][1] == bench.CLAUDE_PROMPT
    assert asked[1][1].startswith("solution.lp is not written yet") and asked[1][2:] == ["--resume", "s1"]
    assert any(t.startswith("asked again (1)") for t in said)
    bench.measure(result, root)
    assert result.stopped == "done" and result.holdout_correct


HOOKED_CLAUDE = '''#!/usr/bin/env python3
import json, os, tempfile
from pathlib import Path
(Path(tempfile.gettempdir()) / "tiger-claude-s9.json").write_text(json.dumps({"stops": 1}))  # as the Stop hook does
print(json.dumps({"type": "result", "subtype": "success", "num_turns": 1, "is_error": False, "session_id": "s9",
      "result": "done"}))
'''


def test_claude_asp_leaves_no_hook_state(tmp_path, monkeypatch):
    """What the hooks of claude-asp remember of its session (its refused stops) is removed with its run: the
    rounds of 22-23 Dec left a file in /tmp for each."""
    import tempfile
    from tiger.llm import Settings
    fake = tmp_path / "claude"
    fake.write_text(HOOKED_CLAUDE)
    fake.chmod(0o755)
    temp = tmp_path / "tmp"
    temp.mkdir()
    monkeypatch.setenv("TMPDIR", str(temp))
    monkeypatch.setattr(tempfile, "tempdir", str(temp))
    monkeypatch.setenv(bench.CLAUDE_ENV, str(fake))
    root = bench.make_tree(SUDOKU, tmp_path / "sudoku")
    bench.claude_code(root, Settings(model="m", url="http://server"), 1, asp=True)
    assert not list(temp.glob("tiger-claude-*"))


FORTRESS = bench.PROBLEMS / "fortress"
BORDER = "wall(1,C) :- grid_size(R,K), C = 1..K. wall(R,C) :- grid_size(R,C0), C = C0, R = 1..R.\n"


def test_a_valid_answer_worse_than_the_best_known_fails(tmp_path):
    """fortress: only the best solution scores (instances/NAME.best, with a margin), as in the contest."""
    root = bench.make_tree(FORTRESS, tmp_path / "f")
    assert (root.path / bench.JUDGE_FOLDER / "instances" / "example.best").exists()
    assert expect(root, "examples", "example")["timeout"] == bench.HOLDOUT_TIMEOUT  # a best known: the holdout's time
    border = ("wall(1,C) :- grid_size(_,K), C = 1..K. wall(R,C) :- grid_size(R,K), C = 1..K.\n"
              "wall(R,1) :- grid_size(H,_), R = 1..H. wall(R,C) :- grid_size(H,C), R = 1..H.\n")
    [o] = [o for o in checks.check_all(root, code=border) if o.example == "example"]
    assert o.status == "fail" and "not as good as the best known: walls 88" in o.reason and "walls 34" in o.reason


def test_the_checker_has_the_files_it_reads(tmp_path):
    """fence_for_fans' check.py reads optimum.txt next to it: a judge without it rejected every answer."""
    root = bench.make_tree(bench.PROBLEMS.parent / "validazione" / "fence_for_fans", tmp_path / "f")
    assert (root.path / bench.JUDGE_FOLDER / "optimum.txt").exists()
    [o] = [o for o in checks.check_all(root, code="fence(1,1,1,2).\n") if o.example == "example"]
    assert o.status == "fail" and "FileNotFoundError" not in o.reason and "Traceback" not in o.reason, o.reason


def test_a_judge_takes_the_best_answer_set_found_when_the_optimum_is_not_proven(tmp_path, monkeypatch):
    from tiger import asp
    hard = "".join(f"n({i}).\n" for i in range(1, 81)) + (
        "{ p(X) : n(X) }.\n:- #count { X : p(X) } < 40.\n:~ p(X), p(Y), X < Y, (X+Y) \\ 7 = 0. [1,X,Y]\n")
    result = asp.solve(hard, 1, 1, ("--opt-mode=optN",))
    assert result.status == "TIMEOUT" and result.models and result.models[-1].cost  # the best found, kept
    root = init(tmp_path / "r", "R", ["n/1"], ["p/1"])
    (root.path / "ok.py").write_text("import sys\nsys.exit(0)\n")
    (root.path / "examples" / "e.in.lp").write_text("n(1).\n")
    (root.path / "examples" / "e.expect.yaml").write_text("judge: ok.py\n")
    root.write_solution("p(1).\n")
    found = asp.Result("TIMEOUT", [asp.Model(["n(1)", "p(1)"], [3], False)], ["no answer within 20s"])
    monkeypatch.setattr(asp, "solve", lambda *a, **k: found)
    [o] = checks.check_all(root)
    assert o.status == "pass"
    (root.path / "examples" / "e.expect.yaml").write_text("all: [\"p(1).\"]\n")  # no judge: the optimum is required
    o = checks.check_all(root)[0]
    assert o.status == "timeout", o


def test_the_derby_is_judged_by_the_entertainment_of_the_order(tmp_path):
    import subprocess, sys
    root = bench.make_tree(bench.PROBLEMS / "minizinc_derby", tmp_path / "derby")
    official = (bench.PROBLEMS / "minizinc_derby" / "instances" / "c2.expected").read_text().split()
    assert not list((root.path / ".judge").rglob("*.expected"))  # the official orders stay out of reach
    assert (root.path / ".judge" / "instances" / "c2.optimum").read_text() == "27\n"

    def judge(atoms):
        return subprocess.run([sys.executable, str(root.path / "judge.py"), "c2"], input="\n".join(atoms),
                              capture_output=True, text=True)

    assert judge(official).returncode == 0
    assert judge(official[::-1]).returncode == 0 or "the optimum is 27" in judge(official[::-1]).stdout
    plain = judge([f"position({i},{i})." for i in range(1, 11)])
    assert plain.returncode == 1 and "the entertainment of the order is 16, the optimum is 27" in plain.stdout
    assert "each position used once" in judge(official[:-1]).stdout


@pytest.mark.skipif(not Path("/proc").is_dir(), reason="Linux only")
def test_end_left_in_kills_what_works_in_the_folder_only(tmp_path):
    import subprocess
    inside, outside = tmp_path / "run" / "problem", tmp_path / "other"
    inside.mkdir(parents=True)
    outside.mkdir()
    # detached as an agent's shell detaches its commands: the run's group does not reach them
    left = subprocess.Popen(["sleep", "60"], cwd=inside, start_new_session=True)
    other = subprocess.Popen(["sleep", "60"], cwd=outside, start_new_session=True)
    try:
        assert bench.end_left_in(tmp_path / "run") == [left.pid]
        assert left.wait(timeout=5) == -9
        assert other.poll() is None
    finally:
        other.kill()
        other.wait()


def test_mcp_conversations_are_not_counted_again(tmp_path):
    """mcp-*.yaml, brought back from an agent's copy, holds calls the agent's own log already counts."""
    from tiger.node import CONVERSATIONS
    root = bench.make_tree(SUDOKU, tmp_path / "sudoku")
    llm = Tools([("write", {"program": (SUDOKU / "reference.lp").read_text()})], [("done", {"reason": "it passes"})])
    result = bench.solve(root, Session(llm, turns=10), sessions=2, minutes=5)
    [session] = (root.path / CONVERSATIONS).glob("*-session.yaml")
    shutil.copy(session, root.path / CONVERSATIONS / "mcp-20261222-220314-1.yaml")
    bench.measure(result, root)
    assert result.tools == {"write": 1, "done": 1} and result.steps == 2


def test_every_converter_writes_the_contests_input_of_its_facts():
    """input_text(facts(x)) is x, line by line (the checkers read lines): the judge reads the contest's input, and
    an agent's own input comes as facts."""
    import importlib.util
    for convert in sorted(bench.PROBLEMS.parent.glob("*/*/convert.py")):
        if "def input_text" not in convert.read_text():
            assert "score: checker" not in (convert.parent / "meta.yaml").read_text(), convert  # a judge needs it
            continue
        spec = importlib.util.spec_from_file_location("convert", convert)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        for given in sorted((convert.parent / "instances").glob("*.in")):
            text = given.read_text()
            lines = lambda t: [line.split() for line in t.splitlines() if line.strip()]
            mine = module.input_text(module.facts(text)).replace(getattr(module, "OWN", "%"), "")
            assert lines(mine) == [line for line in lines(text) if line[0] != "%"], given


def test_an_input_of_the_agents_own_without_a_known_optimum_is_judged_for_validity_only(tmp_path):
    root = bench.make_tree(bench.PROBLEMS.parent / "validazione" / "city_lifelines", tmp_path / "c")
    mine = "intersections(4). street(1,2). street(2,3). street(3,4). request(1,1,2). request(2,3,4)."
    judge = lambda atoms: checks.judge_of_facts(root, mine, atoms)
    assert judge(["route(1,1,2)", "route(2,3,4)"])[0] and judge(["route(1,1,2)"])[0]  # not the maximum: not known
    assert not judge(["route(1,1,3)"])[0]
    assert checks.judge_of_facts(root, mine.replace("intersections(4)", "intersections(3)"), []) is None  # no input
    assert checks.best_known(root)


def test_run_says_what_the_judge_thinks_of_an_input_of_the_agents_own(tmp_path):
    """crazy_frog: an encoding that passed its examples had no answer set on a hidden instance; on an input of its
    own, run says whether the judge accepts the solution's answer set."""
    from tiger.tools import run_program
    root = bench.make_tree(bench.PROBLEMS / "crazy_frog", tmp_path / "f")
    mine = "size(2). start(1,1).\n"
    right = "jump(1,1,2). jump(2,2,2). jump(3,2,1).\n"
    said = run_program(root, right, mine, judge=True)
    assert "the problem's judge accepts answer set 1" in said, said
    said = run_program(root, "jump(1,1,2).\n", mine, judge=True)
    assert "the problem's judge rejects answer set 1: Cell (2, 1) was not visited." in said, said
    assert "judge" not in run_program(root, right, mine)  # rules other than the solution: no verdict
    assert "judge" not in run_program(root, right, "example", judge=True)  # an example: check judges it
    assert "judge" not in run_program(root, right, "size(2).\n", judge=True)  # no input of the problem


def test_with_tigers_tools_the_last_passing_solution_is_kept(tmp_path):
    """Kilo with tiger's tools made a passing solution faster until its time was up, and its last version failed
    every example: as tiger keeps its own solution, the last version that passed them all is scored."""
    root = bench.make_tree(SUDOKU, tmp_path / "sudoku")
    good, broken = (SUDOKU / "reference.lp").read_text(), "x(1,1,1).\n"
    run = bench.Run(problem="sudoku", run=1, folder=str(root.path), agent="kilo")
    (root.path / "solution.lp").write_text(broken)
    bench.keep_passing(root, [(10.0, "y.\n"), (20.0, good), (30.0, good + "% faster?\n"), (40.0, broken)], run)
    assert (root.path / "solution.lp").read_text() == good + "% faster?\n" and run.kept == 30.0
    run = bench.Run(problem="sudoku", run=2, folder=str(root.path), agent="kilo")
    (root.path / "solution.lp").write_text(good)
    bench.keep_passing(root, [(20.0, "y.\n"), (40.0, good)], run)  # the final one passes: kept as it is
    assert (root.path / "solution.lp").read_text() == good and run.kept is None


def test_arguments_given_as_the_json_text_of_an_object_are_the_object(tmp_path):
    """A model whose tool calls come encoded twice (qwen3.8 on vLLM: an edit's arguments as one string): the tool
    reads the object; arguments that are no object go back to the model to fix, and the run goes on."""
    import json
    root = bench.make_tree(SUDOKU, tmp_path / "sudoku")
    reference = (SUDOKU / "reference.lp").read_text()
    llm = Tools([("write", "not an object")], [("write", json.dumps({"program": reference}))],
                [("done", {"reason": "it passes"})])
    result = bench.solve(root, Session(llm, turns=10), sessions=1, minutes=5)
    bench.measure(result, root)
    assert result.stopped == "done" and result.holdout_correct and result.tools.get("write") == 2  # the first refused


def test_bare_agents_without_tiger(tmp_path, monkeypatch):
    """TIGER_BARE_SHELL=clingo (the ablation without tiger): no tiger command in the bare agents' shell or prompt, and
    the nudge names the failing examples only; the default is the shell, prompt and nudge as before."""
    import pytest
    from tiger.llm import Settings
    assert bench.bare_shell() == bench.CLAUDE_BASH and bench.bare_prompt() == bench.CLAUDE_PROMPT
    monkeypatch.setenv(bench.BareShell.ENV, "clingo")
    assert "clingo" in bench.bare_shell() and not any("tiger" in c for c in bench.bare_shell())
    assert "tiger" not in bench.bare_prompt() and "clingo" in bench.bare_prompt()
    allowed = bench.kilo_config(Settings(model="m", url="http://server"), tmp_path, 8000, bare=True)["permission"]["bash"]
    assert allowed["clingo *"] == "allow" and not any("tiger" in c for c in allowed)
    root = bench.make_tree(SUDOKU, tmp_path / "sudoku")
    node = root
    (node.path / "solution.lp").write_text("a.\n")
    told = bench.claude_nudge(node, node.root.path, plain=True)
    assert "examples fail" in told and "tiger" not in told and told.endswith("Fix the program and go on.")
    monkeypatch.setenv(bench.BareShell.ENV, "nothing")
    with pytest.raises(ValueError):
        bench.clingo_only()
