"""The agent of tigerASP v4 on a small problem (reachability), with a fake LLM that answers each step as scripted: one
JSON object per message, a tool call or the answer, each with its next_step."""

import json

import pytest

import agent as loop
from agent import ASP_TOOLS, READ_TOOLS, Agent, Code, schema_of
from core.folder import Folder
from core.llm import LLM
from support import runner, stats
from support.heat import heats
from core.templater import expand

PROBLEM = "Given edge(X,Y) and start(S), compute reach(X): the nodes reached from S following the edges.\nOutput: reach/1."
FACTS = "start(a). edge(a,b). edge(b,c). edge(d,a)."
EXPECTED = "reach(a) reach(b) reach(c)"
RIGHT = "reach(X) :- start(X).\nreach(Y) :- reach(X), edge(X,Y)."
WRONG = "reach(X) :- start(X)."
BROKEN = "reach(X) :- start(X)"
REACH = '__apply_template__("@lib/reachability", (link, edge), (start, start), (reach, reach)).'
SPEC = {"predicates": [{"name": "edge", "arguments": ["Node", "Node"], "role": "input", "meaning": "an edge", "defined_by": []},
                       {"name": "start", "arguments": ["Node"], "role": "input", "meaning": "a start node", "defined_by": []},
                       {"name": "reach", "arguments": ["Node"], "role": "output", "meaning": "a node reached", "defined_by": ["R1"]}],
        "requirements": [{"id": "R1", "kind": "derived", "text": "reach holds for each start node and for the end of an edge from a node in reach"},
                         {"id": "R2", "kind": "show", "text": "show reach"}],
        "notes": "recursion"}


def said(content: dict) -> dict:
    """An assistant message holding one JSON object."""
    return {"role": "assistant", "content": json.dumps(content)}


def answer(next_step: str = "DONE", **fields) -> dict:
    return said({"tool": "answer", "next_step": next_step, **fields})


def call(tool: str, next_step: str, **args) -> dict:
    return said({"tool": tool, "next_step": next_step, **args})


MARKS = {"twice in a row the evidence points": "DECOMPOSE", "This is the step ANALYZE": "ANALYZE", "This is the step PLAN": "PLAN", "Write the code now": "WRITE", "Fix the error": "FIX",
         "Find the rule at fault": "DEBUG", "Make its grounding smaller": "GROUND"}


def current(messages: list[dict]) -> str:
    """The step a conversation is in: the last task of a step it got."""
    return next((step for m in reversed(messages) if m["role"] == "user" for mark, step in MARKS.items() if mark in m["content"]), "WRITE")


class FakeLLM:
    """Answers each step as scripted: codes (the encodings, in order)."""

    model, temperature, seed, tokens, calls, base_url = "fake", 0.0, 0, 0, 0, "http://fake"

    def _headers(self):
        return {}

    tagged, timed, note = LLM.tagged, LLM.timed, LLM.note  # the usage, as the real one (support/stats.py)

    def __init__(self, codes=(RIGHT,), part=""):
        self.codes, self.asked, self.schemas, self.turn_thinks, self.part = list(codes), [], [], [], part
        self.tag, self.usage = {}, []

    def chat(self, messages, think=None, schema=None):
        self.calls += 1
        last = messages[-1]
        self.asked.append(last.get("content", ""))
        if schema and "anyOf" in schema:
            self.schemas.append(schema)
            self.turn_thinks.append(think)
            return self.agent(messages, schema["anyOf"][-1]["properties"])
        return {"role": "assistant", "content": ""}

    def agent(self, messages, fields):
        """The agent's steps: ANALYZE reads problem.md and moves to PLAN, which answers the plan; the encoding runs clingo
        once before answering."""
        task, last = messages[1]["content"], messages[-1]["content"]
        if "twice in a row the evidence points" in last:
            return answer("DECOMPOSE", strategy="the requirement again", code=self.part)
        if "This is the step ANALYZE" in last:
            return call("cat", "PLAN", path="problem.md")
        if "This is the step PLAN" in last:
            return answer("PLAN", **SPEC)
        if "This step writes the encoding of the problem" in task and not last.startswith("Result of clingo"):
            return call("clingo", current(messages), code=self.codes[0], instance="i1")
        if "This step writes the encoding of the problem" in task or "does not run" in task:
            named = {"requirement": "R1"} if "requirement" in fields else {}  # DEBUG names the requirement it fixes
            return answer(strategy="a try", **named, code=self.codes.pop(0) if len(self.codes) > 1 or "does not run" not in task else RIGHT)
        return answer(text="?")


@pytest.fixture
def one_attempt(monkeypatch):
    """The round stops after its first failed attempt."""
    monkeypatch.setattr(loop, "MAX_ATTEMPTS", 1)


@pytest.fixture
def folder(tmp_path, monkeypatch):
    (tmp_path / "problem.md").write_text(PROBLEM)
    (tmp_path / "instances").mkdir()
    (tmp_path / "instances" / "i1.lp").write_text(FACTS)
    (tmp_path / "instances" / "i1.expected").write_text(EXPECTED)
    return Folder(tmp_path)


def events(folder, kind):
    return [e for e in (json.loads(line) for line in (folder.path / "history.jsonl").read_text().splitlines()) if e["kind"] == kind]


def saved(folder, k):
    return folder.read(folder.encoding_info(k)["conversation"])


# ---------------------------------------------------------------- the loop and its steps


def test_a_right_direct_encoding_ends_the_round(folder):
    llm = FakeLLM()
    assert Agent(folder, llm).solve() == 1
    assert folder.run(1)["status"] == "correct" and folder.encoding_info(1)["strategy"] == "a try" and not folder.failures()
    assert any("status: SAT" in m for m in llm.asked)  # the clingo tool ran the code on the instance
    assert [e["text"] for e in events(folder, "state")] == ["direct: ANALYZE", "direct: PLAN (the model moved)", "direct: WRITE",
                                                            "direct: DONE"]
    plan = (folder.path / "notes" / "direct.md").read_text()  # the spec the model answered, as the later steps read it
    assert plan.startswith("## Predicates\n- edge(Node, Node): input. an edge") and "- reach(Node): output, defined by R1. a node reached" in plan
    assert "- R2 (show): show reach" in plan and plan.endswith("## Notes\nrecursion")
    assert json.loads((folder.path / "notes" / "spec.json").read_text())["requirements"][0]["id"] == "R1"
    assert not (folder.path / "votes").exists() and not (folder.path / "portions").exists()  # no votes, nothing decomposed


def test_every_message_is_a_tool_or_the_answer_with_its_next_step(folder):
    llm = FakeLLM()
    Agent(folder, llm).solve()
    analyze, plan, write = (llm.schemas[k]["anyOf"] for k in (0, 1, 2))
    tools = ["cat", "grep", "echo", "clingo", "search_templates"]
    assert [o["properties"]["tool"]["const"] for o in analyze] == tools[:3]  # ANALYZE: only reads
    assert analyze[0]["properties"]["next_step"]["enum"] == ["ANALYZE", "PLAN"]
    assert plan[-1]["required"] == ["tool", "next_step", "predicates", "requirements", "notes"] and plan[0]["properties"]["next_step"]["enum"] == ["PLAN"]
    assert [o["properties"]["tool"]["const"] for o in write] == tools + ["answer"]
    assert all(o["required"][:2] == ["tool", "next_step"] for o in write)
    assert write[-1]["required"] == ["tool", "next_step", "strategy", "code"]
    assert write[0]["properties"]["next_step"]["enum"] == ["WRITE", "FIX", "DONE"]  # nothing wrong yet: no DEBUG, no GROUND
    system = saved(folder, 1)[0]["content"]
    assert '"next_step"' in system and '- cat: Read a whole file' in system and '"path" (optional): a file or folder in it' in system


def test_once_the_plan_is_written_the_history_is_the_task_and_the_plan(folder):
    Agent(folder, FakeLLM()).solve()
    analysis = folder.read(str(next((folder.path / "conversations").glob("*_direct_plan_1.json")).relative_to(folder.path)))
    users = [m["content"] for m in analysis if m["role"] == "user"]
    assert "This is the step ANALYZE" in users[0] and "This step writes the encoding" in users[0] and "DECOMPOSE" not in users[0]
    assert users[1].startswith("Result of cat:\n") and "This is the step PLAN" in users[2]  # PLAN still has what was read
    write = saved(folder, 1)  # after the plan: the history starts again from the task and the plan
    assert [m["role"] for m in write][:2] == ["system", "user"] and not any("Result of cat" in m["content"] for m in write)
    assert "This step writes the encoding" in write[1]["content"] and "Your plan (saved in" in write[1]["content"]
    assert "- R1 (derived): reach holds" in write[1]["content"] and "Write the code now" in write[1]["content"]
    assert "Writing an encoding, step by step" in write[1]["content"] and folder.encoding_info(1)["state"] == "WRITE"


class ReplanningLLM(FakeLLM):
    """In WRITE it asks to go back to ANALYZE: the code keeps it in WRITE."""

    def agent(self, messages, fields):
        if "Write the code now" in messages[-1]["content"] and not any("Result of cat" in m["content"] for m in messages):
            return call("cat", "ANALYZE", path="problem.md")
        return super().agent(messages, fields)


def test_after_the_plan_there_is_no_way_back_to_analyze(folder):
    llm = ReplanningLLM()
    assert Agent(folder, llm).solve() == 1
    write = saved(folder, 1)
    assert any("Result of cat" in m["content"] for m in write)
    assert not any("This is the step ANALYZE" in m["content"] for m in write)  # it stayed in WRITE
    steps = [s["anyOf"][0]["properties"]["next_step"]["enum"] for s in llm.schemas]
    assert steps[:2] == [["ANALYZE", "PLAN"], ["PLAN"]]
    assert all("ANALYZE" not in e and "PLAN" not in e for e in steps[2:]) and "DONE" in steps[-1]


def test_the_schema_bounds_the_steps_and_no_text_field():
    schema = schema_of([Code, *READ_TOOLS, *ASP_TOOLS], ("WRITE", "DONE"))
    code, cat = schema["anyOf"][0]["properties"], schema["anyOf"][2]["properties"]
    assert "maxLength" not in code["code"] and "maxLength" not in cat["path"]
    assert code["next_step"]["enum"] == ["WRITE", "DONE"]


def test_the_failures_stay_until_the_new_plan(folder):
    agent = Agent(folder, FakeLLM())
    for k in (1, 2):
        agent.failed(folder.add_encoding(WRONG, {"phase": "direct", "strategy": f"try {k}"}), {"status": "wrong", "instances": {}}, "direct")
    assert "F1: encoding 1, try 1" in agent.attempts("direct") and "F2" in agent.attempts("direct")
    agent.since["direct"] = 1  # a new plan after F1
    assert "F1" not in agent.attempts("direct") and "F2: encoding 2, try 2" in agent.attempts("direct")
    assert agent.attempts("direct").startswith("Attempts done: 2. List of failures since your last plan")


def test_a_clingo_error_is_fixed_and_is_not_an_attempt(folder):
    assert Agent(folder, FakeLLM(codes=[BROKEN, RIGHT])).solve() == 2
    assert folder.run(1)["status"] == "error" and folder.run(2)["status"] == "correct" and not folder.failures()


def test_a_wrong_encoding_is_an_attempt_and_it_is_fixed(folder):
    assert Agent(folder, FakeLLM(codes=[WRONG, RIGHT])).solve() == 2
    assert [f["id"] for f in folder.failures("direct")] == ["F1"] and "encoding 1, a try -> wrong" in folder.failures()[0]["text"]
    assert folder.kept() == 2


def test_after_wrong_results_debug_and_after_a_clingo_error_fix_with_their_procedures(folder):
    assert Agent(folder, FakeLLM(codes=[WRONG, BROKEN, RIGHT])).solve() == 3
    assert [folder.encoding_info(k)["state"] for k in (1, 2, 3)] == ["WRITE", "DEBUG", "FIX"]
    debug = saved(folder, 2)  # the history of WRITE, then the DEBUG step
    assert [m["role"] for m in debug[:4]] == ["system", "user", "assistant", "user"] and debug[0]["role"] == "system"
    assert sum(m["role"] == "system" for m in debug) == 1
    written, answered, task = debug[1]["content"], json.loads(debug[2]["content"]), debug[3]["content"]
    assert "Your plan (saved in" in written and "## Requirements" in written and "The files of the problem folder" not in written
    assert "This is the step" not in written and answered["tool"] == "answer" and answered["code"] == WRONG  # WRITE: its task and its code
    assert "Result of" not in written + task  # not the tool calls of WRITE
    assert "The files of the problem folder" in task and "Finding why an encoding is wrong, step by step" in task
    assert "Your plan (saved in" not in task and "runs but gives wrong results" in task
    fix = saved(folder, 3)  # the same history: WRITE and DEBUG, then FIX
    assert [json.loads(m["content"]).get("code") for m in fix if m["role"] == "assistant" and '"answer"' in m["content"]][:2] == [WRONG, BROKEN]
    assert "Fixing a clingo error, step by step" in json.dumps(fix) and "Fix the error, changing only what it needs" in json.dumps(fix)


class DoneEarlyLLM(FakeLLM):
    """It says DONE with a wrong encoding: the run corrects it."""

    def agent(self, messages, fields):
        found = super().agent(messages, fields)
        content = json.loads(found["content"])
        return said(content | {"next_step": "DONE"}) if content["tool"] == "answer" else found


def test_the_run_corrects_the_step_the_model_proposes(folder):
    assert Agent(folder, DoneEarlyLLM(codes=[WRONG, RIGHT])).solve() == 2
    assert folder.run(1)["status"] == "wrong" and folder.encoding_info(2)["state"] == "DEBUG"


class MovingLLM(FakeLLM):
    """After the first clingo result of a conversation, a clingo call with next_step GROUND."""

    def agent(self, messages, fields):
        results = [m for m in messages if m["role"] == "user" and m["content"].startswith("Result of clingo")]
        if len(results) == 1 and messages[-1] is results[0]:
            return call("clingo", "GROUND", code=RIGHT, instance="")
        return super().agent(messages, fields)


def test_a_tool_call_with_another_next_step_moves_the_conversation(folder):
    llm = MovingLLM(codes=[WRONG, RIGHT])
    assert Agent(folder, llm).solve() == 2
    assert [e["text"] for e in events(folder, "state")].count("direct: GROUND (the model moved)") == 1
    assert folder.encoding_info(1)["state"] == "WRITE"  # before a failed attempt there is nothing to debug: it stays
    assert "GROUND" not in llm.schemas[2]["anyOf"][0]["properties"]["next_step"]["enum"]
    users = [m["content"] for m in saved(folder, 2) if m["role"] == "user"]  # after one, DEBUG moves to GROUND
    assert any("Make its grounding smaller" in u for u in users)  # with the procedure of the wrong run
    assert folder.encoding_info(2)["state"] == "GROUND"


def test_every_turn_reasons_at_think_and_there_is_no_think_tool(folder, one_attempt):
    llm = FakeLLM()
    llm.think = "high"
    k = Agent(folder, llm).solve()
    assert k == 1 and set(llm.turn_thinks) == {"high"} and not any('"think"' in json.dumps(s) for s in llm.schemas)
    system = folder.read(folder.encoding_info(1)["conversation"])[0]["content"]
    assert "Before each message you may reason" in system and "call think first" not in system
    assert not any(w in system for w in ("ASP", "clingo", "__apply_template__", "dumbo"))  # no ASP before a code step
    for step in ("This is the step ANALYZE", "This is the step PLAN"):  # reasoned in plain words, without ASP
        assert any("in plain words" in q for q in llm.asked if step in q)
    analyze = [json.dumps(s) for s in llm.schemas if '"ANALYZE"' in json.dumps(s)]
    assert analyze and not any('"clingo"' in s or '"search_templates"' in s for s in analyze)  # ANALYZE: read only
    plan = [json.dumps(s) for s in llm.schemas if '"requirements"' in json.dumps(s) and '"ANALYZE"' not in json.dumps(s)]
    assert plan and all('"search_templates"' in s and '"clingo"' not in s for s in plan)  # PLAN: also the pieces of code
    asked = next(q for q in llm.asked if "This is the step PLAN" in q)
    assert "tested pieces of code" in asked and "search_templates" in asked and "ASP" not in asked and "__apply_template__" not in asked
    assert any('"clingo"' in json.dumps(s) and '"code"' in json.dumps(s) for s in llm.schemas)  # WRITE runs clingo
    assert any(q.startswith("The code is Answer Set Programming") or "The code is Answer Set Programming" in q for q in llm.asked)

def test_the_usage_is_tagged_and_the_statistics_say_what_the_agent_did(folder, one_attempt):
    llm = FakeLLM(codes=[WRONG, WRONG])
    Agent(folder, llm).solve()
    runs = [(u["where"], u["state"]) for u in llm.usage if u["kind"] == "run"]
    assert runs == [("direct", "WRITE")]
    assert {(u["where"], u["state"], u["tool"]) for u in llm.usage if u["kind"] == "tool"} >= {("direct", "ANALYZE", "cat")}
    found = stats.run_stats(folder, llm.usage + [{"kind": "llm", "where": "direct", "state": "PLAN", "seconds": 2.0, "read": 900,
                                                  "generated": 50, "cut": True, "empty": True}], 1000)
    assert found["encodings"] == 1 and found["attempts"] == 1 and found["portions"] == found["decompose_encodings"] == 0
    assert found["read"] == 900 and found["max_window"] == 0.9 and found["over_half"] == 1 and found["cut"] == found["empty"] == 1
    assert found["steps"]["PLAN"]["llm_s"] == 2.0 and found["tools"]["cat"] >= 1 and "pieces" not in found
    table = "\n".join(stats.tables([{"config": "agent", "problem": "p", "run": 1, "llm_calls": 1, "stats": found}]))
    assert "| p | 1 | 1 | 1 | 0 | 0 (0) | 1 |" in table and "| PLAN | 1 | 900 | 50 | 900 | 2 | 2 | 0 | 0 | 1 | 1 |" in table


def test_the_unsat_trace_says_which_atom_the_goal_needs_and_what_its_rules_read():
    program = "pos(1..3).\nreached(X+1) :- reached(X), step(X).\nreached(1).\nstep(0).\n:- not reached(3).\n#show reached/1."
    unsat = runner.unsat_causes(program, "", {}, runner.own_rules(program))
    assert [c["rule"] for c in unsat["found"]] == ["#false :- not reached(3)."] and unsat["found"][0]["line"] == 5
    needed = unsat["found"][0]["needed"]
    assert needed == [{"atom": "reached(3)", "derived": False, "same": ["reached(1)"], "reads": {"step/1": ["step(0)"]}, "rules": 2}]  # itself left out; the fact counts
    said = runner.unsat_text({"instance": "c1"} | unsat)
    assert "- it needs reached(3), which is never derived in any answer set. reached derives 1 atoms: reached(1)." in said
    assert "The rules defining it read step/1: 1 atoms: step(0)." in said


def test_the_heat_counts_the_changes_of_each_part_through_the_ast():
    first = "p(X) :- q(X).\n:- p(X), r(X)."
    renamed = "p(Y) :- q(Y).\n:- p(Y), r(Y)."  # only the variables: no change
    changed = "p(X) :- q(X), s(X).\n:- p(X), r(X).\nt(1)."
    again = "p(X) :- q(X).\n:- p(X), r(X).\nt(1).\n%broken\nu(X :- ."  # does not parse: skipped
    found = heats([first, renamed, changed, again, "p(X) :- q(X).\n:- p(X), r(X).\nt(2)."])
    assert found[1]["lines"] == {} and found[2]["lines"] == {1: 1, 3: 1} and found[3] == {"lines": {}, "hottest": [], "compared": 3}
    assert found[4]["lines"] == {1: 2, 3: 2} and [h["part"] for h in found[4]["hottest"]] == ["p", "t"]
    assert all(h["changes"] == 2 for h in found[4]["hottest"]) and found[4]["compared"] == 4


def test_the_command_run_runs_an_encoding_again(folder):
    agent = Agent(folder, FakeLLM(codes=[WRONG, RIGHT]))
    agent.solve()
    assert agent.run(1)["status"] == "wrong" and agent.run()["encoding"] == 2
    with pytest.raises(ValueError):
        agent.run(7)


class SilentOnceLLM(FakeLLM):
    """The first direct encoding comes without code; then the right one."""

    seeds: list

    def agent(self, messages, fields):
        self.seeds = getattr(self, "seeds", []) + [self.seed]
        if messages[-1]["content"].startswith("Result of clingo") and not getattr(self, "silent", False):
            self.silent = True
            return answer(strategy="ready", code="")
        return super().agent(messages, fields)


def test_an_answer_without_code_gets_the_same_task_again(folder):
    llm = SilentOnceLLM()
    assert Agent(folder, llm).solve() == 2
    assert folder.run(1)["error"] == "your answer has no code" and folder.run(2)["status"] == "correct"
    assert folder.encoding_info(2)["step"] == "code" and not folder.failures()
    assert not any("does not run" in a for a in llm.asked) and 1 in llm.seeds and llm.seed == 0


class CutOnceLLM(FakeLLM):
    """The first message after the move to WRITE is cut (not one JSON object); then the step goes on."""

    def agent(self, messages, fields):
        if "Write the code now" in messages[-1]["content"] and not getattr(self, "cut", False):
            self.cut = True
            return {"role": "assistant", "content": '{"tool": "clingo", "next_step": "WRITE", "code": "reach(X) :- st'}
        return super().agent(messages, fields)


def test_a_cut_message_runs_nothing_and_is_asked_again(folder):
    assert Agent(folder, CutOnceLLM()).solve() == 1 and folder.run(1)["status"] == "correct"
    assert any(m["content"] == loop.UNREAD for m in saved(folder, 1) if m["role"] == "user")


class EndlessLLM(FakeLLM):
    """It only reads files: after TOOL_CALLS calls only the answer can be written."""

    def agent(self, messages, fields):
        if messages[-1]["content"] == loop.LAST:
            return answer(strategy="last", code=RIGHT)
        n = sum(m["role"] == "assistant" for m in messages)
        return call("cat", "WRITE", path=f"problem.md#{n}")


def test_after_the_limit_of_tool_calls_only_the_answer(folder, monkeypatch):
    monkeypatch.setattr(loop, "TOOL_CALLS", 3)
    llm = EndlessLLM()
    assert Agent(folder, llm).solve() == 1 and folder.encoding_info(1)["strategy"] == "last"
    assert [o["properties"]["tool"]["const"] for o in llm.schemas[-1]["anyOf"]] == ["answer"]


class RepeatingLLM(FakeLLM):
    """A clingo call made twice, then the right encoding."""

    def agent(self, messages, fields):
        done = sum(1 for m in messages if m["content"].startswith("Result of"))  # the echo of ANALYZE is the first
        script = [("clingo", {"code": RIGHT, "instance": "i1"}), ("clingo", {"code": RIGHT, "instance": "i1"})]
        if done == 0:
            return super().agent(messages, fields)
        if done <= len(script):
            name, arguments = script[done - 1]
            return call(name, "WRITE", **arguments)
        return answer(strategy="a try", code=RIGHT)


def test_a_repeated_call_runs_again(folder):
    assert Agent(folder, RepeatingLLM()).solve() == 1
    results = [m["content"].removeprefix("Result of ").split(":\n", 1) for m in saved(folder, 1) if m["content"].startswith("Result of ")]
    clingo = [c for n, c in results if n == "clingo"]
    assert "status: SAT" in clingo[0] and clingo[1] == clingo[0]  # the same call, run again


def test_the_clingo_reminder_is_in_write_debug_and_ground_only(folder):
    agent, reminder = Agent(folder, FakeLLM()), "- Names:"
    assert reminder not in agent.system()
    assert all(reminder in agent.decide("direct", s) and "The clingo reminder" in agent.decide("direct", s) for s in ("WRITE", "DEBUG", "GROUND"))
    assert all(reminder not in agent.decide("direct", s) for s in ("ANALYZE", "PLAN", "FIX"))


def test_a_file_read_again_says_how_many_times_the_step_read_it(folder):
    from collections import Counter
    agent, reads = Agent(folder, FakeLLM()), Counter()
    read = lambda path: agent.execute(loop.Cat(tool="cat", next_step="ANALYZE", path=path), agent.llm, reads)
    first, second, third = read("problem.md"), read("./problem.md"), read("problem.md")
    assert first.startswith(folder.problem().rstrip() + "\n\nFiles read in this step")
    assert second.startswith("(you have read this file 2 times in this step)\n" + folder.problem().rstrip())
    assert third.startswith("(you have read this file 3 times in this step)\n")
    instance = read("instances/i1.lp")  # another file: its own count
    assert instance.startswith((folder.path / "instances" / "i1.lp").read_text().rstrip() + "\n\n")


def test_every_cat_ends_with_the_checklist_of_the_files_read(folder):
    from collections import Counter
    agent, reads = Agent(folder, FakeLLM()), Counter()
    read = lambda path: agent.execute(loop.Cat(tool="cat", next_step="ANALYZE", path=path), agent.llm, reads)
    checklist = read("problem.md").split("\n\nFiles read in this step", 1)[1]
    assert "[x] problem.md" in checklist and "[ ] instances/i1.lp" in checklist
    checklist = read("instances/i1.lp").split("\n\nFiles read in this step", 1)[1]
    assert "[x] problem.md" in checklist and "[x] instances/i1.lp" in checklist
    assert "Files read in this step" not in agent.execute(loop.Grep(tool="grep", next_step="ANALYZE", pattern="x"), agent.llm, reads)


# ---------------------------------------------------------------- the tools


def test_the_tools_read_and_write_only_the_folder_and_run_the_templates(folder):
    tool = Agent(folder, FakeLLM()).tool
    assert tool("echo", {"path": "problem.md", "text": "x"}).endswith("cannot be written")
    assert tool("echo", {"path": "instances/i2.lp", "text": "x"}).endswith("cannot be written")
    assert "written by the framework" in tool("echo", {"path": "encodings/encoding_1.lp", "text": "x"})
    assert tool("echo", {"path": "notes/plan.md", "text": "plan"}).startswith("written") and tool("cat", {"path": "notes/plan.md"}) == "plan"
    assert "outside the folder" in tool("cat", {"path": "../x"}) and "instances/i1.lp:1:" in tool("grep", {"pattern": "edge\\(d"})
    assert "written by the framework" in tool("echo", {"path": "portions/P1.json", "text": "x"})
    found = tool("clingo", {"code": REACH + "\n" + "#show reach/1.", "instance": "i1"})
    assert "status: SAT" in found and "reach(c)" in found
    assert tool("clingo", {"path": "problem.md", "instance": "i1"}).startswith("status: ERROR")


def test_nothing_outside_the_folder_is_read_by_grep_include_or_script(folder):
    tool = Agent(folder, FakeLLM()).tool
    (folder.path / ".checker").write_text("/somewhere/else")
    assert tool("grep", {"pattern": "some", "path": ".checker"}).startswith("there is no file")
    assert ".checker" not in tool("grep", {"pattern": "."})
    for code in ['#include "instances/i1.lp".', '#script (python)\nimport os\n#end.', '#include <incmode>.']:
        assert tool("clingo", {"code": REACH + "\n" + code, "instance": "i1"}).startswith(f"#{'script' if 'script' in code else 'include'} is not allowed")
    assert "status: SAT" in tool("clingo", {"code": REACH + "\n% no #include here", "instance": "i1"})  # a comment is no directive
    folder.add_encoding(REACH + '\n#include "instances/i1.lp".', {"step": "WRITE"})
    assert runner.run_encoding(folder, 1)["error"].startswith("#include is not allowed")


def test_cat_gives_a_file_whole_and_cuts_only_a_very_long_one(folder):
    tool = Agent(folder, FakeLLM()).tool
    tool("echo", {"path": "notes/long.lp", "text": "\n".join(f"p({i})." for i in range(1, 1001))})
    assert tool("cat", {"path": "notes/long.lp"}).endswith("p(1000).")  # 1000 lines, about 9,000 characters: whole
    tool("echo", {"path": "notes/huge.lp", "text": "\n".join(f"p({i})." for i in range(1, 5001))})
    huge = tool("cat", {"path": "notes/huge.lp"})
    assert huge.startswith("p(1).") and "p(5000)." not in huge and huge.endswith("read the rest with grep)")
    assert "the file has 5000 lines" in huge


def test_the_procedure_of_a_step_is_in_its_message_and_there_are_no_skills(folder):
    agent = Agent(folder, FakeLLM())
    system = agent.system()
    assert "read_skill" not in system and "Skills" not in system and "Fixing a clingo error" not in system
    assert "Write the code now" in agent.decide("direct", "WRITE") and "Writing an encoding, step by step" in agent.decide("direct", "WRITE")
    assert "Applying a template, step by step" not in agent.decide("direct", "WRITE")
    folder.write("notes/direct.md", "## Plan\nthe reached nodes: @lib/reachability")  # a plan that names a template
    assert "Applying a template, step by step" in agent.decide("direct", "WRITE")
    assert "Finding why an encoding is wrong" in agent.decide("direct", "DEBUG")
    assert "Shrinking the grounding" in agent.decide("direct", "GROUND")
    assert "Fixing a clingo error" in agent.decide("direct", "FIX")


def test_the_templates_the_plan_names_come_with_their_interface_under_the_plan(folder):
    agent = Agent(folder, FakeLLM())
    folder.write("notes/direct.md", "## Plan\nthe reached nodes: @lib/reachability")
    assert "The templates of the library" not in agent.told("direct", "WRITE", "S", plan=False)
    opening = agent.told("direct", "WRITE", "S")
    assert '- "@lib/reachability": ' in opening and "Reads link(X,Y), start(X); defines reach(X)." in opening
    folder.write("notes/direct.md", "## Plan\nUse @LIB/Hamiltonian cycle, then @dumbo/all simple directed paths of given length.")
    assert [t.call for t in agent.named(agent.plan("direct"))] == ["@lib/hamiltonian cycle", "@dumbo/all simple directed paths of given length"]
    folder.write("notes/direct.md", "## Plan\nno template, and @lib/no such template")
    assert agent.named(agent.plan("direct")) == [] and "The templates of the library" not in agent.told("direct", "WRITE", "S")


def test_the_procedures_of_a_step(folder):
    slow = {"status": "wrong", "instances": {"a": {"errors": ["the grounding takes more than 30 s: ..."]}, "b": {"errors": ["wrong"]},
                                             "c": {"errors": ["x", "the solving takes more than 30 s and is stopped"]}}}
    assert loop.run_procedures(slow) == ["ground", "debug"] and loop.run_procedures({"status": "error"}) == []
    assert loop.state_of(loop.run_procedures(slow), "WRITE") == "GROUND" and loop.state_of(["debug"], "WRITE") == "DEBUG"
    assert loop.state_of(["debug"], "WRITE") == "DEBUG"
    assert loop.state_of([], "WRITE") == "WRITE"
    assert loop.error_procedures({"error": "line 3: error: unsafe variables in: ..."}) == ["fix"]
    assert loop.error_procedures({"error": "x", "templates": ["@lib/reachability"]}) == ["fix", "templates"]
    assert loop.error_procedures({"error": "these __apply_template__ calls are not ended by a full stop ..."}) == ["templates"]
    assert loop.procedure_text(["write"]).startswith("Writing an encoding, step by step") and loop.procedure_text([]) == ""


def test_the_direct_task_does_not_ask_to_search_again_what_gave_nothing(folder):
    agent = Agent(folder, FakeLLM())
    searched = {"tool": "search_templates", "next_step": "ANALYZE", "keywords": "graph, reachability"}
    path = folder.save_conversation("code", [{"role": "assistant", "content": json.dumps(searched)}])
    folder.add_encoding(WRONG, {"phase": "direct", "conversation": path, "templates": []})
    task = agent.code_text("DEBUG")
    assert "Find the templates" not in task and "(keywords: graph, reachability)" in task
    folder.add_encoding(WRONG, {"phase": "direct", "conversation": path, "templates": ["@dumbo/reachability"]})
    assert "keywords" not in agent.code_text("DEBUG")


# ---------------------------------------------------------------- runs and templates


def test_a_run_ties_the_ground_rules_to_the_rules_of_the_encoding(folder):
    from support.runner import own_rules
    code = '__apply_template__("@dumbo/x", (a, b)).\n{ move(K) : step(K) } 1.\nbig(X,Y) :- step(X), step(Y).\n:- big(X,X), move(X).\n'
    rules = own_rules(code)
    assert sorted(rules) == [":-big", ":-move", "big", "move"] and rules["big"][0][0] == 3
    assert Agent(folder, FakeLLM()).solve() == 1
    heaviest = folder.run(1)["instances"]["i1"]["heaviest"]
    assert heaviest and all(h["lines"] for h in heaviest)


def test_an_unsat_run_names_the_constraint_without_which_it_has_answer_sets(folder):
    from support import runner
    k = folder.add_encoding(RIGHT + "\n:- reach(c).\n:- reach(X), not reach(X).", {"step": "code", "phase": "direct"})
    result = runner.run_encoding(folder, k)
    assert result["unsat"]["instance"] == "i1" and result["unsat"]["of"] == 2
    assert [(c["line"], c["rule"]) for c in result["unsat"]["found"]] == [(3, "#false :- reach(c).")]
    assert "line 3: #false :- reach(c)." in runner.report(result)


def test_a_call_without_its_full_stop_and_a_template_not_of_the_library_are_said_plainly():
    _, error, _ = expand(REACH.rstrip(".") + "\nok :- reach(c).")
    assert error.startswith("these __apply_template__ calls are not ended by a full stop") and "line 1:" in error
    _, error, _ = expand('__apply_template__("tiger/S1", (link, edge)).')
    assert error.startswith("there is no template tiger/S1: the templates of the library are")
    code, error, origins = expand(REACH + "\nok :- reach(c).")
    assert not error and origins["reach"] == "reachability" and origins["ok"] == "encoding"


def test_a_clingo_error_is_said_on_the_lines_of_the_encoding(folder):
    from support import runner
    k = folder.add_encoding(REACH + "\n\nworse(X) :- reach(X), Z > 1.\n", {"phase": "direct"})
    result = runner.run_encoding(folder, k)
    assert result["status"] == "error" and result["templates"] == [] and "line 3:" in result["error"]


class AnalyzingLLM(FakeLLM):
    """It stays in ANALYZE for three commands, then moves to PLAN; with stay, it never moves."""

    def __init__(self, stay=False, **kw):
        super().__init__(**kw)
        self.stay = stay

    def agent(self, messages, fields):
        if current(messages) == "ANALYZE":
            reads = sum(m["content"].startswith("Result of") for m in messages if m["role"] == "user")
            return call("cat", "ANALYZE" if self.stay or reads < 3 else "PLAN", path="problem.md")
        return super().agent(messages, fields)


def test_analyze_stays_until_the_model_moves_to_plan(folder):
    assert Agent(folder, AnalyzingLLM()).solve() == 1
    plan = folder.read(str(next((folder.path / "conversations").glob("*_direct_plan_1.json")).relative_to(folder.path)))
    assert sum(m["content"].startswith("Result of cat") for m in plan if m["role"] == "user") == 4
    assert [e["text"] for e in events(folder, "state")][:2] == ["direct: ANALYZE", "direct: PLAN (the model moved)"]


def test_after_tool_calls_in_analyze_the_code_moves_to_plan(folder, monkeypatch):
    monkeypatch.setattr(loop, "TOOL_CALLS", 5)
    assert Agent(folder, AnalyzingLLM(stay=True)).solve() == 1
    assert "direct: PLAN (5 calls of analysis)" in [e["text"] for e in events(folder, "state")]


# ---------------------------------------------------------------- plans from one analysis, seeds, the limit of tokens


class SeedsLLM(FakeLLM):
    """Records the seed of every message by the task of its conversation."""

    def agent(self, messages, fields):
        self.seen = getattr(self, "seen", []) + [(current(messages), self.seed)]
        return super().agent(messages, fields)


def test_every_conversation_on_the_code_has_a_seed_of_its_own(folder):
    llm = SeedsLLM(codes=[WRONG, WRONG, RIGHT])
    assert Agent(folder, llm).solve() == 3
    assert [seed for step, seed in llm.seen if step in ("WRITE", "DEBUG")] == [0, 0, 1, 1, 2, 2]  # clingo, then the answer
    assert llm.seed == 0


def test_a_clingo_error_made_before_in_the_same_rule_is_shown_as_repeated(folder):
    agent = Agent(folder, FakeLLM())
    unsafe = "node(X) :- size(N), X < N."
    for k, code in enumerate(["reach(X) :- start(X).\n" + unsafe, unsafe, "% other\nreach(X) :- start(X).\n" + unsafe], 1):
        n = folder.add_encoding(code, {"phase": "direct", "strategy": f"try {k}"})
        line = code.splitlines().index(unsafe) + 1
        folder.save_run(n, {"encoding": n, "status": "error", "error": f"line {line}: error: unsafe variables in: node(X)", "instances": {}})
    text = agent.subject("direct", "FIX")
    assert "This is the same error, in the same rule, as in 2 earlier encodings" in text
    assert "encodings/encoding_1.lp, encodings/encoding_2.lp" in text and unsafe in text
    other = folder.add_encoding("p(X) :- q(Y).", {"phase": "direct"})
    folder.save_run(other, {"encoding": other, "status": "error", "error": "line 1: error: unsafe variables in: p(X)", "instances": {}})
    assert "same error" not in agent.subject("direct", "FIX")  # another error: nothing repeated


def test_a_call_sent_as_a_native_tool_call_is_read_as_the_text():
    # gpt-oss, asked for JSON text with no tools, may answer with a native tool call and no text
    sent = {"role": "assistant", "content": "", "thinking": "Let's read it.",
            "tool_calls": [{"id": "call_1", "function": {"index": 0, "name": "cat",
                                                         "arguments": {"tool": "cat", "path": "problem.md", "next_step": "ANALYZE"}}}]}
    message = loop.native_call(sent)
    assert "tool_calls" not in message and message["thinking"] == "Let's read it."
    call = loop.read(message["content"], loop.READ_TOOLS)
    assert call.tool == "cat" and call.path == "problem.md" and call.next_step == "ANALYZE"
    named = loop.native_call(sent | {"tool_calls": [{"function": {"name": "cat", "arguments": '{"path": "problem.md", "next_step": "ANALYZE"}'}}]})
    assert loop.read(named["content"], loop.READ_TOOLS).path == "problem.md"
    assert loop.native_call({"role": "assistant", "content": '{"tool": "cat"}'})["content"] == '{"tool": "cat"}'
    # gpt-oss often leaves next_step out of a native call: it stays in the step it is in
    bare = loop.native_call(sent | {"tool_calls": [{"function": {"name": "search_templates", "arguments": {"keywords": "stack, move"}}}]}, "ANALYZE")
    call = loop.read(bare["content"], loop.READ_TOOLS + loop.ASP_TOOLS)
    assert call.tool == "search_templates" and call.keywords == "stack, move" and call.next_step == "ANALYZE"


# ---------------------------------------------------------------- the plan as a spec


def test_the_spec_is_checked_on_the_instances_what_they_must_give_and_the_library():
    from core import spec as specs
    good = loop.Planned(tool="answer", next_step="PLAN", **SPEC)
    assert specs.issues(good, [FACTS], [EXPECTED], {"@lib/reachability"}) == []
    none = json.loads(json.dumps(SPEC))
    none["requirements"][0]["piece"] = "none"  # the model's way of saying there is none
    assert specs.issues(loop.Planned(tool="answer", next_step="PLAN", **none), [FACTS], [EXPECTED], set()) == []
    bad = json.loads(json.dumps(SPEC))
    bad["predicates"][0]["name"] = "edges"  # not what the instances give
    bad["predicates"][2]["defined_by"] = ["R2"]  # a show does not define
    bad["requirements"][0]["piece"] = "@lib/no such piece"
    bad["requirements"].pop()  # nothing shows reach
    found = specs.issues(loop.Planned(tool="answer", next_step="PLAN", **bad), [FACTS], [EXPECTED], {"@lib/reachability"})
    assert "input edges/2 is not in the instances, which give edge/2, start/1" in found
    assert "the instances give edge/2, which is not an input of the spec" in found
    assert "reach/1 is defined by R2, which is not a requirement" in found
    assert "output reach/1 is shown by no requirement of kind show" in found
    assert "R1: there is no piece @lib/no such piece in the library (search it, or leave piece empty)" in found
    other = dict(SPEC, predicates=[p for p in SPEC["predicates"] if p["name"] != "reach"])  # the output the instances must give
    assert "the instances must give reach/1 (their .expected files), which is not an output of the spec" in \
        specs.issues(loop.Planned(tool="answer", next_step="PLAN", **other), [FACTS], [EXPECTED], set())


def test_the_issues_of_the_spec_go_back_to_plan_in_the_same_conversation(folder):
    class Sloppy(FakeLLM):
        """Its first spec names an input the instances do not give."""
        def agent(self, messages, fields):
            if "This is the step PLAN" in messages[-1]["content"]:
                wrong = json.loads(json.dumps(SPEC))
                wrong["predicates"][0]["name"] = "edges"
                return answer("PLAN", **wrong)
            if "found these issues" in messages[-1]["content"]:
                return answer("PLAN", **SPEC)
            return super().agent(messages, fields)
    agent = Agent(folder, Sloppy())
    assert agent.solve() == 1
    plan = folder.read(next(f"conversations/{f.name}" for f in (folder.path / "conversations").glob("*_plan_2.json")))
    issues = next(m["content"] for m in plan if m["role"] == "user" and "found these issues" in m["content"])
    assert "- input edges/2 is not in the instances" in issues and plan[-1]["role"] == "assistant"
    assert "- edge(Node, Node): input" in agent.plan("direct")  # the corrected spec
    assert agent.planning["direct"] == plan  # the conversation of ANALYZE and PLAN is kept


# ---------------------------------------------------------------- DECOMPOSE: a requirement the evidence points to twice


BLOCKED = "% R1: reach\nreach(X) :- start(X).\nreach(Y) :- reach(X), edge(X,Y).\n% R2: never c\n:- reach(c).\n% R3: show\n#show reach/1."


def test_a_requirement_the_evidence_points_to_twice_is_written_again_alone_from_the_plan(folder):
    llm = FakeLLM(codes=[BLOCKED, BLOCKED], part="% R2: never d\n:- reach(d).")
    agent = Agent(folder, llm)
    assert agent.solve() == 3
    first, second = folder.run(1)["blame"], folder.run(2)["blame"]
    assert first["requirements"] == second["requirements"] == ["R2"] and first["how"] == "unsat"
    assert "R2: its constraint #false :- reach(c). (line 5) rejects every answer set on instance i1" in first["evidence"][0]
    assert folder.encoding_info(2)["state"] == "DEBUG"  # the first fix is in the shared history, told where it goes wrong
    assert any("The framework looked for the requirement at fault" in m["content"] for m in saved(folder, 2) if m["role"] == "user")
    info = folder.encoding_info(3)
    assert info["state"] == "DECOMPOSE" and info["part"] == "R2" and folder.run(3)["status"] == "correct"
    code = folder.encoding(3)
    assert ":- reach(d)." in code and ":- reach(c)." not in code and code.startswith("% R1: reach") and "% R3: show" in code
    assert (folder.path / "parts" / "R2.lp").read_text().startswith("% R2: never c\n:- reach(d).")
    asked = saved(folder, 3)
    assert asked[:len(agent.planning["direct"])] == agent.planning["direct"]  # from the analysis and the plan, nothing read again
    task = asked[len(agent.planning["direct"])]["content"]
    assert "twice in a row the evidence points to requirement R2" in task and "Writing one requirement again" in task
    assert "It reads reach/1" in task and "defines nothing (only constraints)" in task


def test_the_blocks_of_an_encoding_and_what_changed():
    from core import blame
    assert blame.blocks(BLOCKED) == {"R1": (1, 3), "R2": (4, 5), "R3": (6, 7)}
    assert blame.block_of(BLOCKED, 5) == "R2" and blame.interface(BLOCKED, "R1") == (["edge/2", "start/1"], ["reach/1"])
    other = blame.replaced(BLOCKED, "R2", ":- reach(d).")
    assert blame.changed(BLOCKED, other) == ["R2"] and blame.changed(BLOCKED, BLOCKED.replace("never c", "never c, ever")) == []
    assert blame.forced("p(1) q(a,(1,2))").splitlines()[:2] == ["__expected(p(1)).", "__expected(q(a,(1,2)))."]


def test_a_requirement_debug_names_twice_without_fixing_it_is_decomposed(folder):
    weak = "% R1: reach\nreach(X) :- start(X).\n% R2: show\n#show reach/1."  # no constraint to blame: only DEBUG's word
    llm = FakeLLM(codes=[weak, weak, weak], part="reach(X) :- start(X).\nreach(Y) :- reach(X), edge(X,Y).")
    assert Agent(folder, llm).solve() == 4
    assert folder.run(1)["blame"]["requirements"] == []  # the first encoding: nothing points anywhere yet
    assert folder.encoding_info(2)["requirement"] == "R1" and folder.run(2)["blame"] == {"requirements": ["R1"], "how": "named", "evidence": []}
    assert [folder.encoding_info(k)["state"] for k in (2, 3, 4)] == ["DEBUG", "DEBUG", "DECOMPOSE"]
    assert folder.encoding_info(4)["part"] == "R1" and folder.run(4)["status"] == "correct"
    task = next(m["content"] for m in saved(folder, 4) if m["role"] == "user" and "twice in a row" in m["content"])
    assert "- encoding 2: DEBUG wrote it to fix R1 (a try), and it is still wrong" in task
    debug = next(m["content"] for m in saved(folder, 2) if m["role"] == "user" and "Find the rule at fault" in m["content"])
    assert '- "requirement": the requirement of your plan' in debug


def test_an_empty_answer_is_asked_again_at_once_without_reasoning(folder):
    class Empty(FakeLLM):
        """Its first answer in WRITE is empty (all reasoning), unless it may not reason."""
        def chat(self, messages, think=None, schema=None):
            if schema and "Write the code now" in messages[-1]["content"] and think != "false" and not self.__dict__.get("emptied"):
                self.emptied, self.calls = True, self.calls + 1
                self.turn_thinks.append(think)
                return {"role": "assistant", "content": "", "thinking": "the reach of the start, then along the edges"}
            return super().chat(messages, think, schema)
    llm = Empty()
    assert Agent(folder, llm).solve() == 1 and folder.run(1)["status"] == "correct"
    assert "false" in llm.turn_thinks  # the turn again, without reasoning again
    asked = next(q for q in llm.asked if q.startswith("You reasoned as follows"))  # but from the reasoning it did
    assert "the reach of the start, then along the edges" in asked and "without reasoning again" in asked
    conversation = saved(folder, 1)
    assert not any(m["role"] == "assistant" and not m["content"] for m in conversation)  # the empty one is not kept
    assert not any(m["role"] == "user" and m["content"].startswith("You reasoned as follows") for m in conversation)
    assert any(m.get("thinking") == "the reach of the start, then along the edges" for m in conversation)  # its reasoning, kept
    assert any("an empty answer, asked again from its reasoning" in e["text"] for e in events(folder, "error"))
    assert len(folder.encodings()) == 1 and not folder.failures()  # neither an encoding nor an attempt
