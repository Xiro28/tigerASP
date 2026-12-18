"""The agent of tigerASP v4 on a small problem (reachability), with a fake LLM that answers each step as scripted: one
JSON object per message, a tool call or the answer, each with its next_step."""

import json

import httpx
import pytest

import agent as loop
from agent import Agent, Code, TOOLS, schema_of
from core import decomposition as decomposing
from core.decomposer import Subtask
from core.folder import Folder
from core.llm import LLM
from support import runner, stats
from support.heat import heats
from core.asp import run_limited
from core.templater import expand, template_text
from core import vote
from core.vote import choose
from core.template_search import PROBLEM as PROBLEM_QUERY

PROBLEM = "Given edge(X,Y) and start(S), compute reach(X): the nodes reached from S following the edges.\nOutput: reach/1."
FACTS = "start(a). edge(a,b). edge(b,c). edge(d,a)."
EXPECTED = "reach(a) reach(b) reach(c)"
RIGHT = "reach(X) :- start(X).\nreach(Y) :- reach(X), edge(X,Y)."
WRONG = "reach(X) :- start(X)."
BROKEN = "reach(X) :- start(X)"
DECOMPOSITION = """<output>reach/1</output>
<subtask>
{"goal": "the nodes reached from the origin", "description": "reached(X) for every node X on a path from origin(O)",
 "in": "link/2, origin/1", "visible": "reached/1", "rename": {"link": "edge", "origin": "start", "reached": "reach"}}
</subtask>"""
TESTS = """<tests>[{"case": "a path", "facts": "origin(a). link(a,b). link(c,a).", "answers": ["reached(a) reached(b)"]}]</tests>"""
S1 = "reached(X) :- origin(X).\nreached(Y) :- reached(X), step(X,Y).\nstep(X,Y) :- link(X,Y)."
FINAL = '__apply_template__("tiger/S1", (link, edge), (origin, start), (reached, reach)).'
ANALYSIS = "## Input\nedge/2, start/1\n## Output\nreach/1\n## Choices\nnone\n## Derived\nreach\n## Conditions\nnone\n## Plan\nrecursion"


def said(content: dict) -> dict:
    """An assistant message holding one JSON object."""
    return {"role": "assistant", "content": json.dumps(content)}


def answer(next_step: str = "DONE", **fields) -> dict:
    return said({"tool": "answer", "next_step": next_step, **fields})


def call(tool: str, next_step: str, **args) -> dict:
    return said({"tool": tool, "next_step": next_step, **args})


MARKS = {"This is the step ANALYZE": "ANALYZE", "This is the step PLAN": "PLAN", "Write the code now": "WRITE", "Fix the error": "FIX",
         "Find the rule at fault": "DEBUG", "Make its grounding smaller": "GROUND"}


def current(messages: list[dict]) -> str:
    """The step a conversation is in: the last task of a step it got."""
    return next((step for m in reversed(messages) if m["role"] == "user" for mark, step in MARKS.items() if mark in m["content"]), "WRITE")


class FakeLLM:
    """Answers by role and step, as scripted: codes (the direct encodings, in order); the vote on the plans chooses the
    first."""

    model, temperature, seed, tokens, calls, base_url = "fake", 0.0, 0, 0, 0, "http://fake"

    def _headers(self):
        return {}

    tagged, timed, note = LLM.tagged, LLM.timed, LLM.note  # the usage, as the real one (support/stats.py)

    def __init__(self, codes=(RIGHT,), difficulty=1):
        self.codes, self.asked, self.schemas, self.difficulty, self.turn_thinks, self.limits = list(codes), [], [], difficulty, [], []
        self.tag, self.usage = {}, []

    def ask(self, system, user, think=None, schema=None):
        self.calls += 1
        self.asked.append(user)
        if schema:
            return json.dumps({"difficulty": self.difficulty} if "difficulty" in schema["properties"] else {"best": 1})
        return "OK"  # the checker of the decomposition, on each subtask alone

    def chat(self, messages, tools, think=None, schema=None, limit=True):
        self.calls += 1
        system, last = messages[0]["content"], messages[-1]
        self.asked.append(last.get("content", ""))
        if schema and "anyOf" in schema:
            self.schemas.append(schema)
            self.turn_thinks.append(think)
            self.limits.append(limit)
            return self.agent(messages, schema["anyOf"][-1]["properties"])
        if system.startswith("You split a problem"):
            return {"role": "assistant", "content": "OK" if "Above are your evaluations" in last["content"] else DECOMPOSITION}
        if system.startswith("You write the tests"):
            return {"role": "assistant", "content": TESTS}
        return {"role": "assistant", "content": "Guess the colour of every node.", "thinking": "long reasoning"}  # think

    def tool_calls(self, message):  # the decomposer and the test generator (native tool calls)
        return [(c.get("id", ""), c["function"]["name"], c["function"]["arguments"]) for c in message.get("tool_calls") or []]

    def tool_reply(self, call_id, name, text):
        return {"role": "tool", "content": text, "tool_name": name}

    def agent(self, messages, fields):
        """The agent's steps: ANALYZE reads problem.md and moves to PLAN, which answers the plan; the direct encoding runs clingo once before
        answering; the decisions answer with S1."""
        task, last = messages[1]["content"], messages[-1]["content"]
        if "implement" in fields:
            return answer(implement=["S1"], skipped=[])
        if "subtask" in fields and "code" not in fields:
            return answer(subtask="S1")
        if "This is the step ANALYZE" in last:
            return call("cat", "PLAN", path="problem.md")
        if "This is the step PLAN" in last:
            return answer("PLAN", plan=ANALYSIS)
        if "This step writes the encoding of the problem" in task and not last.startswith("Result of clingo"):
            return call("clingo", current(messages), code=self.codes[0], instance="i1")
        if "This step writes the encoding of the problem" in task or "does not run" in task:
            return answer(strategy="a try", code=self.codes.pop(0) if len(self.codes) > 1 or "does not run" not in task else RIGHT)
        if "This step implements subtask S1" in task:
            return answer(strategy="reachability", code=S1, **({"wrong_test": ""} if "wrong_test" in fields else {}),
                          **({"tests": []} if "tests" in fields else {}))
        if "This step writes the final encoding" in task:
            return answer(strategy="the template of S1", code=FINAL)
        return answer(text="?")


@pytest.fixture
def one_attempt(monkeypatch):
    """The direct encoding decomposes after its first failed attempt."""
    monkeypatch.setattr(loop, "DIRECT_ATTEMPTS", 1)


@pytest.fixture
def folder(tmp_path, monkeypatch):
    monkeypatch.setenv("DECOMPOSER_REVIEWS", "1")
    monkeypatch.setattr(loop, "PLANS", 1)  # one plan, no vote among plans (test_plans_* ask more)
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
    assert (folder.path / "notes" / "direct.md").read_text() == ANALYSIS  # the plan the model answered
    assert folder.read("votes/vote_1.json")["field"] == "difficulty" and folder.read("votes/vote_2.json") is None  # one plan: no vote on plans


def test_every_message_is_a_tool_or_the_answer_with_its_next_step(folder):
    llm = FakeLLM()
    Agent(folder, llm).solve()
    analyze, plan, write = (llm.schemas[k]["anyOf"] for k in (0, 1, 2))
    tools = ["cat", "grep", "echo", "clingo", "search_templates", "think"]
    assert [o["properties"]["tool"]["const"] for o in analyze] == tools[:-1]  # ANALYZE: only commands, no think
    assert any("think is not available in this step" in a for a in llm.asked)
    assert analyze[0]["properties"]["next_step"]["enum"] == ["ANALYZE", "PLAN"]
    assert plan[-1]["required"] == ["tool", "next_step", "plan"] and plan[0]["properties"]["next_step"]["enum"] == ["PLAN"]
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
    assert ANALYSIS in write[1]["content"] and "Write the code now" in write[1]["content"]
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
    schema = schema_of([Code, *TOOLS], ("WRITE", "DONE"))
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
    assert folder.kept() == 2 and folder.read("votes/vote_2.json") is None  # no vote after a failure: it goes on fixing


def test_after_wrong_results_debug_and_after_a_clingo_error_fix_with_their_procedures(folder):
    assert Agent(folder, FakeLLM(codes=[WRONG, BROKEN, RIGHT])).solve() == 3
    assert [folder.encoding_info(k)["state"] for k in (1, 2, 3)] == ["WRITE", "DEBUG", "FIX"]
    debug = saved(folder, 2)  # the history of WRITE, then the DEBUG step
    assert [m["role"] for m in debug[:4]] == ["system", "user", "assistant", "user"] and debug[0]["role"] == "system"
    assert sum(m["role"] == "system" for m in debug) == 1
    written, answered, task = debug[1]["content"], json.loads(debug[2]["content"]), debug[3]["content"]
    assert "Your plan (saved in" in written and ANALYSIS in written and "The files of the problem folder" not in written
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
    assert any(u.startswith("Make its grounding smaller") for u in users)  # with the procedure of the wrong run
    assert folder.encoding_info(2)["state"] == "GROUND"


def test_after_the_direct_attempts_the_decomposition_leads_to_templates_and_a_final_encoding(folder, one_attempt):
    llm = FakeLLM(codes=[WRONG, WRONG])
    k = Agent(folder, llm).solve()
    assert k == 2 and folder.encoding_info(2)["phase"] == "final" and folder.run(2)["status"] == "correct"
    assert [s.id for s in folder.decomposition().subtasks] == ["S1"] and folder.read("subtasks/chosen.json") == ["S1"]
    assert folder.read("templates/S1.json")["passed"] and folder.tests("S1")[0]["answers"] == [["reached(a)", "reached(b)"]]
    assert '__template__("tiger/S1")' in folder.templates()["tiger/S1"]
    task = saved(folder, 2)[1]["content"]  # the final encoding gets the wiring of the decomposer, at the head of its code
    assert '% S1: the nodes reached from the origin\n__apply_template__("tiger/S1", (link, edge), (origin, start), (reached, reach)).' in task
    assert folder.encoding(2).startswith(decomposing.WIRING) and folder.encoding(2).count(decomposing.WIRING) == 1
    assert "S1" in folder.run(2)["instances"]["i1"]["by_origin"]  # the ground rules of the template, by origin
    assert any("Attempts done: 1. List of failures:\n- F1: encoding 1" in m for m in llm.asked)  # the decomposer got the failures


def test_a_hard_plan_decomposes_at_once(folder):
    llm = FakeLLM(codes=[WRONG], difficulty=5)
    k = Agent(folder, llm).solve()
    assert k == 1 and folder.encoding_info(1)["phase"] == "final" and not folder.failures("direct")
    vote = folder.read("votes/vote_1.json")
    assert vote["field"] == "difficulty" and vote["decision"] == 5 and vote["after"] == "plan"
    assert "The plan chosen for its encoding:" in next(q for q in llm.asked if "Estimate, from this plan" in q)
    assert stats.run_stats(folder, llm.usage, 1000)["decomposed_after"] == 0


def test_with_decompose_off_a_hard_plan_is_written_directly_and_stops_after_the_direct_attempts(folder, one_attempt, monkeypatch):
    monkeypatch.setattr(loop, "DECOMPOSE", False)
    llm = FakeLLM(codes=[WRONG, WRONG], difficulty=5)
    k = Agent(folder, llm).solve()
    assert k == 1 and folder.encoding_info(1)["phase"] == "direct" and folder.decomposition() is None
    assert not any("Estimate, from this plan" in q for q in llm.asked)  # no difficulty vote
    assert any("stop (DECOMPOSE=off)" in e["text"] for e in events(folder, "decision"))


def test_without_adaptive_the_turns_do_not_reason_and_think_is_a_tool(folder, one_attempt):
    llm = FakeLLM()
    Agent(folder, llm).solve()
    assert set(llm.turn_thinks) == {"false"} and set(llm.limits) == {True} and any('"think"' in json.dumps(s) for s in llm.schemas)
    assert not any("in plain words" in q for q in llm.asked)


def test_with_adaptive_every_turn_reasons_at_think_and_there_is_no_think_tool(folder, one_attempt, monkeypatch):
    monkeypatch.setattr(loop, "ADAPTIVE", True)
    llm = FakeLLM()
    llm.think = "high"
    k = Agent(folder, llm).solve()
    assert k == 1 and set(llm.turn_thinks) == {"high"} and set(llm.limits) == {False} and not any('"think"' in json.dumps(s) for s in llm.schemas)
    system = folder.read(folder.encoding_info(1)["conversation"])[0]["content"]
    assert "Before each message you may reason" in system and "call think first" not in system
    assert not any(w in system for w in ("ASP", "clingo", "__apply_template__", "dumbo"))  # no ASP before a code step
    for step in ("This is the step ANALYZE", "This is the step PLAN"):  # reasoned in plain words, without ASP
        assert any("in plain words" in q for q in llm.asked if step in q)
    reading = [json.dumps(s) for s in llm.schemas if '"ANALYZE"' in json.dumps(s) or '"plan"' in json.dumps(s)]
    assert reading and not any('"clingo"' in s or '"search_templates"' in s for s in reading)  # ANALYZE, PLAN: read only
    assert any('"clingo"' in json.dumps(s) and '"code"' in json.dumps(s) for s in llm.schemas)  # WRITE runs clingo
    assert any(q.startswith("The code is Answer Set Programming") or "The code is Answer Set Programming" in q for q in llm.asked)

def test_the_usage_is_tagged_and_the_statistics_say_what_the_agent_did(folder, one_attempt):
    llm = FakeLLM(codes=[WRONG, WRONG])
    Agent(folder, llm).solve()
    runs = [(u["where"], u["state"]) for u in llm.usage if u["kind"] == "run"]
    assert runs[0] == ("direct", "WRITE") and ("final", "WRITE") in runs and any(w == "S1" for w, _ in runs)  # tests of S1
    assert {(u["where"], u["state"], u["tool"]) for u in llm.usage if u["kind"] == "tool"} >= {("direct", "ANALYZE", "cat")}
    found = stats.run_stats(folder, llm.usage + [{"kind": "llm", "where": "direct", "state": "PLAN", "seconds": 2.0, "read": 900,
                                                  "generated": 50, "cut": True, "empty": True}], 1000)
    assert found["decomposed_after"] == 1
    assert found["direct_encodings"] == 1 and found["final_encodings"] == 1 and found["subtasks_implemented"] == 1
    assert found["subtasks_again"] == 0 and found["subtasks_passed"] == 1 and found["subtask_conversations"] == 1
    assert found["read"] == 900 and found["max_window"] == 0.9 and found["over_half"] == 1 and found["cut"] == found["empty"] == 1
    assert found["steps"]["PLAN"]["llm_s"] == 2.0 and found["pieces"]["subtask"]["run_s"] >= 0 and found["tools"]["cat"] >= 1
    table = "\n".join(stats.tables([{"config": "agent", "problem": "p", "run": 1, "llm_calls": 1, "stats": found}]))
    assert "| p | 1 | 1 attempts | 1 | 1 | 1 | 0 | 1 |" in table and "| PLAN | 1 | 900 | 50 | 900 | 2 | 2 | 0 | 0 | 1 | 1 |" in table


def test_the_rules_of_a_template_are_tied_to_their_line_in_it(folder, one_attempt):
    Agent(folder, FakeLLM(codes=[WRONG, WRONG])).solve()
    inside = runner.template_rules(FINAL, folder.templates())
    assert [(e["template"], e["line"]) for e in inside] == [("S1", 1), ("S1", 2), ("S1", 3)]
    assert inside[0]["keys"] == {"reach"} and inside[1]["rule"] == "reached(Y) :- reached(X); __step(X,Y)."  # the template's own text
    assert inside[2]["keys"] == {"__step"} and inside[2]["applied"] == "__step(X,Y) :- edge(X,Y)."  # with the call's renamings
    step = "__step_6763378d_28d0_4585_ba72_6475e9e079b0"  # as the ground counts name it
    heavy = runner.heaviest_inside(runner.Counter({"reach": 7, step: 3}), inside)
    assert heavy[0] == {"template": "S1", "line": 1, "rule": "reached(X) :- origin(X).", "ground": 7} and heavy[-1]["ground"] == 3
    assert "S1 line 3 of templates/S1.lp (__step(X,Y) :- link(X,Y).): 3" in runner.inside_text(heavy)
    said = runner.unsat_text({"instance": "c1", "tried": 1, "of": 1, "found": [{"rule": "x", "line": None, "template": "S1",
                                                                              "template_line": 2, "template_rule": "y."}]})
    assert said.endswith("in the template S1, line 2 of templates/S1.lp: y.")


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


def test_the_command_code_reuses_the_decomposition(folder, one_attempt):
    agent = Agent(folder, FakeLLM(codes=[WRONG]))
    assert agent.solve() == 2 and folder.encoding_info(2)["phase"] == "final" and folder.run(2)["status"] == "correct"
    assert "direct: DECOMPOSE" in [e["text"] for e in events(folder, "state")]
    assert agent.code() == 3  # the templates are kept: only the final encoding is written again
    assert len([f for f in (folder.path / "conversations").glob("*_S1.json") if "tests" not in f.name]) == 1  # S1 implemented once
    decomposer = (folder.path / sorted(str(p.relative_to(folder.path)) for p in (folder.path / "conversations").glob("*_decompose.json"))[0]).read_text()
    assert "The plan written before" in decomposer and "## Plan" in decomposer  # the plan of the direct encoding
    final = saved(folder, 2)
    assert "The decomposition (subtasks/), output reach/1:\n- S1: the nodes reached" in final[1]["content"]  # the decomposition is its plan
    assert [e["text"] for e in events(folder, "state") if e["text"].startswith("final")][0] == "final: WRITE"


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


class ThinkingLLM(FakeLLM):
    """The agent calls think after the move to WRITE; the reasoning flag of every call is recorded."""

    def __init__(self):
        super().__init__()
        self.thinks, self.sent = [], []

    def chat(self, messages, tools, think=None, schema=None, limit=True):
        from core.llm import without_old_reasoning
        self.thinks.append((think, messages[-1].get("content", "")))
        self.sent += [m for m in without_old_reasoning(messages)]
        if messages[-1]["content"].startswith("Reason on this question"):
            assert not schema and "which guess?" in messages[-1]["content"]
        return super().chat(messages, tools, think, schema)

    def agent(self, messages, fields):
        if "Write the code now" in messages[-1]["content"]:
            return call("think", "WRITE", question="which guess?")
        if messages[-1]["content"].startswith("Result of think:"):
            assert messages[-1]["content"] == "Result of think:\nGuess the colour of every node."
            return answer(strategy="thought", code=RIGHT)
        return super().agent(messages, fields)


def test_the_agent_reasons_only_with_the_think_tool(folder):
    llm = ThinkingLLM()
    assert Agent(folder, llm).solve() == 1
    reasoned = [text for think, text in llm.thinks if think != "false"]
    assert len(reasoned) == 1 and reasoned[0].startswith("Reason on this question")
    reply = next(m for m in saved(folder, 1) if m["content"].startswith("Result of think:"))
    assert reply["thinking"] == "long reasoning"  # saved for the page
    assert all("thinking" not in m for m in llm.sent if m["content"].startswith("Result of think:"))  # never sent again


class RepeatingLLM(FakeLLM):
    """Two thinks and a clingo call made twice, then the right encoding."""

    def agent(self, messages, fields):
        done = sum(1 for m in messages if m["content"].startswith("Result of"))  # the echo of ANALYZE is the first
        script = [("think", {"question": "which guess?"}), ("think", {"question": "which check?"}),
                  ("clingo", {"code": RIGHT, "instance": "i1"}), ("clingo", {"code": RIGHT, "instance": "i1"})]
        if done == 0:
            return super().agent(messages, fields)
        if done <= len(script):
            name, arguments = script[done - 1]
            return call(name, "WRITE", **arguments)
        return answer(strategy="a try", code=RIGHT)


def test_a_repeated_call_runs_again(folder):
    assert Agent(folder, RepeatingLLM()).solve() == 1
    results = [m["content"].removeprefix("Result of ").split(":\n", 1) for m in saved(folder, 1) if m["content"].startswith("Result of ")]
    assert [c for n, c in results if n == "think"] == ["Guess the colour of every node."] * 2  # two thinks, both run
    clingo = [c for n, c in results if n == "clingo"]
    assert "status: SAT" in clingo[0] and clingo[1] == clingo[0]  # the same call, run again


def test_the_clingo_reminder_is_in_write_only(folder):
    agent, reminder = Agent(folder, FakeLLM()), "- Names:"
    assert reminder not in agent.system() and reminder not in agent.voter()
    assert reminder in agent.decide("direct", "WRITE") and "The clingo reminder" in agent.decide("direct", "WRITE")
    assert all(reminder not in agent.decide("direct", s) for s in ("ANALYZE", "PLAN", "FIX", "DEBUG", "GROUND"))


def test_a_file_read_again_says_how_many_times_the_step_read_it(folder):
    from collections import Counter
    agent, reads = Agent(folder, FakeLLM()), Counter()
    read = lambda path: agent.execute(loop.Cat(tool="cat", next_step="ANALYZE", path=path), agent.llm, [], reads)[0]
    first, second, third = read("problem.md"), read("./problem.md"), read("problem.md")
    assert first == folder.problem() and second == "(you have read this file 2 times in this step)\n" + folder.problem()
    assert third.startswith("(you have read this file 3 times in this step)\n")
    assert read("instances/i1.lp") == (folder.path / "instances" / "i1.lp").read_text()  # another file: its own count


# ---------------------------------------------------------------- the tools


def test_the_tools_read_and_write_only_the_folder_and_run_the_templates(folder):
    tool = Agent(folder, FakeLLM()).tool
    assert tool("echo", {"path": "problem.md", "text": "x"}).endswith("cannot be written")
    assert tool("echo", {"path": "instances/i2.lp", "text": "x"}).endswith("cannot be written")
    assert "written by the framework" in tool("echo", {"path": "encodings/encoding_1.lp", "text": "x"})
    assert tool("echo", {"path": "notes/plan.md", "text": "plan"}).startswith("written") and tool("cat", {"path": "notes/plan.md"}) == "plan"
    assert "outside the folder" in tool("cat", {"path": "../x"}) and "instances/i1.lp:1:" in tool("grep", {"pattern": "edge\\(d"})
    s1 = Subtask("S1", "reach", "", ["link/2", "origin/1"], ["reached/1"], code=S1)
    folder.save_template(s1, template_text(s1), {})
    shown = tool("cat", {"path": "templates/S1.lp"})
    assert "__template__" not in shown and "__doc__" not in shown and "__end__" not in shown and "__step(X,Y) :- link(X,Y)." in shown
    found = tool("grep", {"pattern": "__", "path": "templates"})
    assert "__step" in found and "__template__" not in found and "__doc__" not in found and "__end__" not in found
    found = tool("clingo", {"code": FINAL + "\n" + "#show reach/1.", "instance": "i1"})
    assert "status: SAT" in found and "reach(c)" in found
    assert tool("clingo", {"path": "problem.md", "instance": "i1"}).startswith("status: ERROR")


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
    assert agent.decide("direct", "WRITE").startswith("Write the code now") and "Writing an encoding, step by step" in agent.decide("direct", "WRITE")
    assert "Applying a template, step by step" in agent.decide("final", "WRITE")
    assert "Finding why an encoding is wrong" in agent.decide("direct", "DEBUG")
    assert "Shrinking the grounding" in agent.decide("direct", "GROUND")
    assert "Fixing a clingo error" in agent.decide("direct", "FIX")


def test_the_procedures_of_a_step(folder):
    slow = {"status": "wrong", "instances": {"a": {"errors": ["the grounding takes more than 30 s: ..."]}, "b": {"errors": ["wrong"]}}}
    assert loop.run_procedures(slow) == ["ground", "debug"] and loop.run_procedures({"status": "error"}) == []
    assert loop.state_of(loop.run_procedures(slow), "WRITE") == "GROUND" and loop.state_of(["debug"], "WRITE") == "DEBUG"
    assert loop.state_of([], "WRITE") == "WRITE"
    assert loop.error_procedures({"error": "line 3: error: unsafe variables in: ..."}) == ["fix"]
    assert loop.error_procedures({"error": "x", "templates": ["tiger/S2"]}) == ["fix", "templates"]
    assert loop.error_procedures({"error": "these __apply_template__ calls are not ended by a full stop ..."}) == ["templates"]
    assert decomposing.subtask_error_procedures(["you must define reached/1"]) == []
    assert decomposing.subtask_error_procedures(["the code does not parse: x"]) == ["fix"]
    assert loop.procedure_text(["write"]).startswith("Writing an encoding, step by step") and loop.procedure_text([]) == ""


def test_the_direct_task_does_not_ask_to_search_again_what_gave_nothing(folder):
    agent = Agent(folder, FakeLLM())
    assert "Find the templates you need with search_templates" in agent.code_text("ANALYZE")
    searched = {"tool": "search_templates", "next_step": "ANALYZE", "keywords": "graph, reachability"}
    path = folder.save_conversation("code", [{"role": "assistant", "content": json.dumps(searched)}])
    folder.add_encoding(WRONG, {"phase": "direct", "conversation": path, "templates": []})
    task = agent.code_text("DEBUG")
    assert "Find the templates" not in task and "(keywords: graph, reachability)" in task
    folder.add_encoding(WRONG, {"phase": "direct", "conversation": path, "templates": ["@dumbo/reachability"]})
    assert "keywords" not in agent.code_text("DEBUG")


# ---------------------------------------------------------------- runs, templates and votes


def test_a_helper_of_a_template_is_local_and_each_rule_has_its_origin():
    s1 = Subtask("S1", "reach", "", ["link/2", "origin/1"], ["reached/1"], code=S1)
    code, error, origins = expand(FINAL + "\nok :- reach(c).", {"tiger/S1": template_text(s1)})
    assert not error and "__step_" in code and "reach(Y) :- reach(X)" in code
    assert origins["reach"] == "S1" and origins["ok"] == "encoding" and any(n.startswith("__step_") and o == "S1" for n, o in origins.items())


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


def test_a_call_without_its_full_stop_and_a_nested_template_are_said_plainly():
    s1 = Subtask("S1", "reach", "", ["link/2", "origin/1"], ["reached/1"], code=S1)
    templates = {"tiger/S1": template_text(s1)}
    _, error, _ = expand(FINAL.rstrip(".") + "\nok :- reach(c).", templates)
    assert error.startswith("these __apply_template__ calls are not ended by a full stop") and "line 1:" in error
    nested = Subtask("S1", "reach", "", ["link/2", "origin/1"], ["reached/1"], code=template_text(s1))
    _, error, _ = expand(FINAL, {"tiger/S1": template_text(nested)})
    assert "a template cannot hold another one" in error


def test_a_clingo_error_is_said_on_the_lines_of_the_encoding_and_names_its_template(folder):
    from support import runner
    from core.llm import prompt
    s2 = Subtask("S2", "bad", "", ["link/2"], ["bad/1"], code="bad(X) :- link(X,_), Y > 1.")
    folder.save_template(s2, template_text(s2), {})
    k = folder.add_encoding('__apply_template__("tiger/S2", (link, edge), (bad, bad)).\n\nworse(X) :- bad(X), Z > 1.\n', {"phase": "final"})
    result = runner.run_encoding(folder, k)
    assert result["status"] == "error" and result["templates"] == ["tiger/S2"]
    assert "in the rules of template tiger/S2 (applied at line 1):" in result["error"] and "line 3:" in result["error"]
    task = prompt("agent", "error", path="encodings/encoding_1.lp", clingo_error=result["error"], from_template=True, names="tiger/S2")
    assert "The error is in the rules of a template (tiger/S2)" in task and "cat templates/<id>.lp" in task


# ---------------------------------------------------------------- the decomposition


def test_the_wiring_of_a_decomposition_is_checked_in_code():
    from core.decomposer import Decomposition, connection_issues, parse
    step = Subtask("S2", "one step", "", ["pos/2", "action/1"], ["next_pos/2"], rename={"pos": "pos", "action": "act", "next_pos": "moved"})
    found = Decomposition([step], ["moved/2"])  # robeep, v3n: a template of one step applied on pos/3 of every step
    issues = connection_issues(found, ["pos/3", "act/2"])
    assert any(i.startswith("pos is used with different arities") for i in issues) and any(i.startswith("act is used") for i in issues)
    assert connection_issues(Decomposition([Subtask("S1", "g", "", ["link/2"], ["reached/1"])], ["reach/1"]), ["edge/2"]) == [
        '"rename" has no link: rename every in and visible onto the predicate of the problem it is applied on'.join(["S1: ", ""]),
        '"rename" has no reached: rename every in and visible onto the predicate of the problem it is applied on'.join(["S1: ", ""]),
        "S1: its in link/2 is renamed onto link/2, which nothing gives: not the instance (edge/2), no subtask, no adapter. "
        "Rename it onto one of them, or write the adapter that gives it",
        "no subtask defines the output reach/1: rename the visible of the subtask that gives it onto reach, or write the adapter that gives it"]
    adapted = Subtask("S1", "g", "", ["link/2"], ["reached/1"], rename={"link": "link", "reached": "reach"}, adapters="link(A,B) :- road(A,B,_).")
    assert connection_issues(Decomposition([adapted], ["reach/1"]), ["road/3"]) == []  # the adapter gives link/2 from road/3
    unsafe = Subtask("S1", "g", "", ["link/2"], ["reached/1"], rename={"link": "link", "reached": "reach"}, adapters="link(A,B) :- road(A,_,_).")
    assert any("its adapters do not run in clingo" in i for i in connection_issues(Decomposition([unsafe], ["reach/1"]), ["road/3"]))
    two = parse(DECOMPOSITION.replace("</subtask>", """</subtask>
<subtask>{"reuse": "S1", "rename": {"link": "rail", "origin": "start", "reached": "by_rail"}}</subtask>"""))
    assert [s.reuse for s in two.subtasks] == ["", "S1"] and two.subtasks[1].inputs == ["link/2", "origin/1"]
    assert connection_issues(two, ["edge/2", "start/1", "rail/2"]) == []


def test_the_final_encoding_starts_with_the_wiring(folder):
    from core.decomposer import Decomposition
    agent = Agent(folder, FakeLLM(codes=[]))
    s1 = Subtask("S1", "the nodes reached from the origin", "", ["link/2", "origin/1"], ["reached/1"], code=S1,
                 rename={"link": "road", "origin": "start", "reached": "reach"}, adapters="road(A,B) :- edge(A,B).")
    s2 = Subtask("S2", "no cycle", "", ["reached/1"], [], rename={"reached": "reach"})
    folder.save_decomposition(Decomposition([s1, s2], ["reach/1"]))
    folder.save_template(s1, template_text(s1), {"passed": True})
    block = decomposing.wiring(agent)
    assert block.splitlines()[1:4] == ["% S1: the nodes reached from the origin", "road(A,B) :- edge(A,B).",
                                       '__apply_template__("tiger/S1", (link, road), (origin, start), (reached, reach)).']
    assert "% S2: no cycle (no template: the encoding writes its rules)" in block
    assert decomposing.missing(agent) == "- S2: no cycle It reads reach/1; it defines nothing (a constraint)."
    written = decomposing.wired(agent, block + "\n#show reach/1.")  # the wiring written again is dropped
    assert written.count(decomposing.WIRING) == 1 and written.endswith("#show reach/1.\n")
    program, error, _ = expand(written, folder.templates())
    assert not error and run_limited(program + "\n" + FACTS, models=1)["answers"][0] == ["reach(a)", "reach(b)", "reach(c)"]
    assert "reach/1, defined by the template of S1 in the wiring" in decomposing.redefined(agent, "reach(X) :- start(X).")
    assert "road/2, defined by the adapters of S1" in decomposing.redefined(agent, block + "\nroad(A,B) :- edge(B,A).")
    assert decomposing.redefined(agent, block + "\n:- reach(X), not start(X), not edge(_,X).\n#show reach/1.") == ""


def test_a_wiring_left_with_issues_is_written_by_the_final_encoding(folder):
    from core.decomposer import Decomposition
    agent = Agent(folder, FakeLLM(codes=[]))
    s1 = Subtask("S1", "the nodes reached from the origin", "", ["link/2", "origin/1"], ["reached/1"], code=S1,
                 rename={"link": "road", "origin": "start", "reached": "reach"}, adapters="road(A,B) :- edge(A,_).")
    issue = "S1: its adapters do not run in clingo: unsafe variables in: road(A,B):-edge(A,#Anon0)."
    folder.save_decomposition(Decomposition([s1], ["reach/1"], issues=[issue]))
    folder.save_template(s1, template_text(s1), {"passed": True})
    assert decomposing.broken(folder.decomposition()) == ["S1"] and "tiger/S1" not in decomposing.wiring(agent)
    task = decomposing.final_text(agent)
    assert "- S1: the nodes reached from the origin Template tiger/S1. Meant: link/2 -> road/2" in task and issue in task
    assert decomposing.redefined(agent, "reach(X) :- start(X).") == ""  # its predicates are the encoding's to define


def decomposed_folder(folder, tests):
    """The folder with a decomposition of one subtask, S1, its template and its tests."""
    from core.decomposer import Decomposition
    from core.validate import read_test
    s1 = Subtask("S1", "the nodes reached from the origin", "", ["link/2", "origin/1"], ["reached/1"], code=S1)
    found = Decomposition([s1], ["reach/1"])
    folder.save_decomposition(found)
    folder.save_template(s1, template_text(s1), {})
    s1.tests = [read_test(t) for t in tests]
    folder.save_tests(s1)
    return found, s1


def test_the_round_ends_with_the_best_encoding(folder):
    from support import runner
    agent = Agent(folder, FakeLLM(codes=[]))
    found = []
    for code in (BROKEN, WRONG, BROKEN, WRONG):
        k = folder.add_encoding(code, {"step": "final", "phase": "final"})
        agent.keep_best(k, runner.run_encoding(folder, k))
        found.append(folder.kept())
    assert found == [1, 2, 2, 4]  # one that runs beats one that does not; a tie goes to the newer
    assert decomposing.kept(agent) == 4 and folder.program(4).strip() == WRONG  # scored as it ran


def test_a_subtask_without_a_template_leaves_the_templates_to_use(folder):
    agent = Agent(folder, FakeLLM(codes=[]))
    s1 = Subtask("S1", "reach", "", ["link/2", "origin/1"], ["reached/1"], code=S1)
    folder.save_template(s1, template_text(s1), {})
    folder.write_json("subtasks/chosen.json", ["S1", "S2"])
    decomposing.done(agent, Subtask("S2", "never written", "", [], []), False)
    assert folder.read("subtasks/chosen.json") == ["S1"]
    decomposing.done(agent, s1, False)  # its tests fail, but its template is there: it stays
    assert folder.read("subtasks/chosen.json") == ["S1"]
    assert "nor call these templates again for the same subtask:\n(none)" in decomposing.final_text(agent)  # no decomposition: no wiring


def test_a_final_encoding_that_does_not_run_is_put_on_no_subtask(folder, monkeypatch):
    found, _ = decomposed_folder(folder, [])
    agent = Agent(folder, FakeLLM(codes=[]))
    monkeypatch.setattr(loop, "ERROR_FIXES", 0)  # a clingo error is an attempt at once
    broken, right = folder.add_encoding(BROKEN, {"phase": "final"}), folder.add_encoding(FINAL, {"phase": "final"})
    results = iter([(broken, {"status": "error", "error": "syntax", "instances": {}}, "DONE"), (right, {"status": "correct"}, "DONE")])
    monkeypatch.setattr(agent, "encoded", lambda *a: next(results))
    monkeypatch.setattr(decomposing, "blame", lambda *a: pytest.fail("blamed after a clingo error"))
    assert decomposing.final(agent, found) == right
    assert [f["subtask"] for f in folder.failures("final")] == [None]


class BlamedLLM(FakeLLM):
    """The blamed subtask answers with its code and a test of its own, or says a test is wrong; the test generator
    corrects that test."""

    def __init__(self, tests=(), wrong_test=""):
        super().__init__()
        self.tests, self.wrong_test, self.tasks = list(tests), wrong_test, []

    def chat(self, messages, tools, think=None, schema=None, limit=True):
        if messages[0]["content"].startswith("You write the tests") and "Its developer says" in messages[-1]["content"]:
            return {"role": "assistant", "content": '<tests>[{"case": "fixed", "facts": "origin(a). link(a,b).", "answers": ["reached(a) reached(b)"]}]</tests>'}
        return super().chat(messages, tools, think, schema)

    def agent(self, messages, fields):
        task = messages[1]["content"]
        if "This step implements subtask S1" in task and "This is the step ANALYZE" not in messages[-1]["content"]:
            self.tasks.append(task)
            extra = ({"wrong_test": self.wrong_test} if "wrong_test" in fields else {}) | ({"tests": self.tests} if "tests" in fields else {})
            return answer(strategy="reachability", code=S1, **extra)
        return super().agent(messages, fields)


def test_a_blamed_subtask_starts_from_its_code_and_the_run_and_adds_the_case_its_tests_miss(folder):
    from support import runner
    _, s1 = decomposed_folder(folder, [{"case": "a path", "facts": "origin(a). link(a,b).", "answers": ["reached(a) reached(b)"]}])
    llm = BlamedLLM(tests=[{"case": "a cycle", "facts": "origin(a). link(a,b). link(b,a).", "answers": ["reached(a) reached(b)"]}])
    agent = Agent(folder, llm)
    k = folder.add_encoding(FINAL, {"phase": "final"})
    result = runner.run_encoding(folder, k)
    assert decomposing.implement(agent, s1, llm, decomposing.blamed_fields(agent, k, result, s1, "the agent put it there"))
    task = llm.tasks[0]
    assert 'applied this template with __apply_template__("tiger/S1", (link, edge), (origin, start), (reached, reach)).' in task
    assert "(the agent put it there)" in task and "Your last code for it" in task and "reached(Y) :- reached(X)" in task
    assert [t["case"] for t in folder.tests("S1")] == ["a path", "a cycle"]


def test_a_test_said_wrong_is_checked_again_by_the_test_generator(folder):
    _, s1 = decomposed_folder(folder, [{"case": "wrong", "facts": "origin(a). link(a,b).", "answers": ["reached(a)"]}])
    llm = BlamedLLM(wrong_test="wrong: b is reached from a")
    assert decomposing.implement(Agent(folder, llm), s1, llm)
    assert '("wrong_test")' in llm.tasks[0]
    assert folder.tests("S1")[0]["answers"] == [["reached(a)", "reached(b)"]] and not folder.failures()
    assert list((folder.path / "conversations").glob("*_tests_S1_check.json"))


def test_a_subtask_blamed_for_a_run_too_large_starts_in_ground(folder):
    from support import runner
    _, s1 = decomposed_folder(folder, [{"case": "a path", "facts": "origin(a). link(a,b).", "answers": ["reached(a) reached(b)"]}])
    llm = BlamedLLM()
    agent = Agent(folder, llm)
    k = folder.add_encoding(FINAL, {"phase": "final"})
    result = runner.run_encoding(folder, k)
    assert decomposing.implement(agent, s1, llm, decomposing.blamed_fields(agent, k, result, s1, "it makes most of the ground rules"),
                                 ["ground"])
    assert "Shrinking the grounding, step by step" in json.dumps(folder.read(sorted(
        str(p.relative_to(folder.path)) for p in (folder.path / "conversations").glob("*S1*"))[-1]))
    assert [e["text"] for e in events(folder, "state")] == ["S1: GROUND", "S1: DONE"]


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


class PlansLLM(FakeLLM):
    """Each plan says its seed; the vote among the plans chooses the second."""

    def agent(self, messages, fields):
        if "This is the step PLAN" in messages[-1]["content"] or messages[-1]["content"].startswith("A plan was already written"):
            return answer("PLAN", plan=f"{ANALYSIS}\nseed {self.seed}")
        return super().agent(messages, fields)

    def ask(self, system, user, think=None, schema=None):
        if schema and "best" in schema["properties"]:
            self.calls += 1
            self.asked.append(user)
            return json.dumps({"best": 2})
        return super().ask(system, user, think, schema)


def test_plans_go_on_from_one_analysis_and_a_vote_chooses_the_best(folder, monkeypatch):
    monkeypatch.setattr(loop, "PLANS", 3)
    llm = PlansLLM()
    assert Agent(folder, llm).solve() == 1
    plans = [folder.read(f"conversations/{p.name}") for p in sorted((folder.path / "conversations").glob("*_direct_plan_*.json"))]
    assert len(plans) == 3 and all(p[:4] == plans[0][:4] for p in plans)  # the same analysis, then each its plan
    assert [json.loads(p[-1]["content"])["plan"].split("seed ")[-1] for p in plans] == ["0", "1", "2"]
    asks = [[m["content"] for m in p if m["role"] == "user" and m["content"].startswith("A plan was already written")] for p in plans]
    assert asks[0] == [] and f"{ANALYSIS}\nseed 0" in asks[1][0] and "Write a different plan" in asks[1][0]
    assert f"{ANALYSIS}\nseed 1" in asks[2][0] and "seed 0" not in asks[2][0]  # each plan sees the one before it
    assert sum("This is the step ANALYZE" in m for m in llm.asked) == 1  # one analysis
    best = folder.read("votes/vote_1.json")
    assert best["after"] == "plans" and best["decision"] == 2 and best["counts"] == {"1": 0, "2": 3, "3": 0}
    question = next(m for m in llm.asked if '"best"' in m)
    assert PROBLEM in question and "### Plan 1" in question and "### Plan 3" in question
    assert (folder.path / "notes" / "direct.md").read_text().endswith("seed 1") and folder.read("votes/vote_2.json")["field"] == "difficulty"
    assert "direct: PLAN (plan 2)" in [e["text"] for e in events(folder, "state")]


def test_the_choice_is_the_option_with_most_votes_the_first_on_a_tie():
    class Voter:
        def __init__(self, said):
            self.said = iter(said)

        def ask(self, system, question, think=None, schema=None):
            assert think == vote.VOTE_THINK == "low"  # a vote reasons a little
            assert schema["properties"]["best"]["enum"] == [1, 2, 3]
            return next(self.said)

    found = choose(Voter(['{"best": 3}', '{"best": 2}', '{"best": 3}']), "s", "q", "best", 3)
    assert found["decision"] == 3 and found["answers"] == [3, 2, 3]
    found = choose(Voter(['{"best": 3}', '{"best": 2}', '{"best": 7}']), "s", "q", "best", 3)
    assert found["decision"] == 2 and found["answers"] == [3, 2, None]  # a tie: the first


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


def test_a_reasoning_cut_by_the_limit_of_tokens_says_so(folder):
    class CutLLM(FakeLLM):
        max_tokens, cut = 8192, True

        def chat(self, messages, tools, think=None, schema=None, limit=True):
            return {"role": "assistant", "content": "", "thinking": "first this, then that"}

    result, kept = Agent(folder, CutLLM()).think(CutLLM(), [{"role": "system", "content": "s"}], "why?")
    assert result.startswith("(your reasoning was cut at 8192 tokens") and result.endswith("first this, then that")
    assert kept == {"thinking": "first this, then that"}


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
    call = loop.read(message["content"], loop.ANALYZE_TOOLS)
    assert call.tool == "cat" and call.path == "problem.md" and call.next_step == "ANALYZE"
    named = loop.native_call(sent | {"tool_calls": [{"function": {"name": "cat", "arguments": '{"path": "problem.md", "next_step": "ANALYZE"}'}}]})
    assert loop.read(named["content"], loop.ANALYZE_TOOLS).path == "problem.md"
    assert loop.native_call({"role": "assistant", "content": '{"tool": "cat"}'})["content"] == '{"tool": "cat"}'
    # gpt-oss often leaves next_step out of a native call: it stays in the step it is in
    bare = loop.native_call(sent | {"tool_calls": [{"function": {"name": "search_templates", "arguments": {"keywords": "stack, move"}}}]}, "ANALYZE")
    call = loop.read(bare["content"], loop.ANALYZE_TOOLS)
    assert call.tool == "search_templates" and call.keywords == "stack, move" and call.next_step == "ANALYZE"


def test_the_votes_get_the_plan_and_no_tools():
    question = loop.prompt("agent", "difficulty", task="T", chosen_plan="## Steps\nthe plan")
    assert "## Steps\nthe plan" in question and "{written_plan}" not in question
    assert '"tool"' not in Agent.voter() and "tools" in Agent.voter()  # it says there are none


def test_the_plan_sees_the_templates_its_searches_found_and_those_closest_to_the_problem(folder, monkeypatch):
    agent = Agent(folder, FakeLLM())
    searched, close = agent.library[0], agent.library[-3:]
    asked_for = []
    monkeypatch.setattr(agent.search, "closest", lambda query, top, instruction: asked_for.append((query, top, instruction)) or close)
    messages = [{"role": "user", "content": f'Result of search_templates:\n- "{searched.call}": ...'}]
    asked = agent.decide("direct", "PLAN", messages=messages)
    shown = [t.call for t in agent.library if f'- "{t.call}":' in asked]
    assert shown == [t.call for t in agent.library if t in [searched] + close] and len(shown) == 4  # not the whole library
    assert asked.index(f'- "{searched.call}":') < asked.index(f'- "{close[0].call}":')  # the ones it found first
    assert asked_for == [(folder.problem(), loop.PLAN_TEMPLATES, PROBLEM_QUERY)]  # the closest to the text of the problem
    assert "applied, not written" in asked and "its code is not needed" in asked and "rename its predicates" in asked
    assert "@dumbo/" not in agent.decide("direct", "ANALYZE")  # ANALYZE searches, if it wants

    def down(*_):
        raise httpx.ConnectError("no embedder")
    monkeypatch.setattr(agent.search, "closest", down)
    asked = agent.decide("direct", "PLAN", messages=messages)
    assert f'- "{searched.call}":' in asked and f'- "{close[0].call}":' not in asked  # without the embedder: the ones found
    assert "search with search_templates" in agent.decide("direct", "PLAN", messages=[])


def test_a_clingo_error_comes_with_the_rules_of_clingo_it_breaks(folder, monkeypatch):
    agent = Agent(folder, FakeLLM())
    n = folder.add_encoding("reach(X) :- start(X).\nNs(N) :- N = #count{ X : reach(X) }.", {"phase": "direct"})
    folder.save_run(n, {"encoding": n, "status": "error", "error": "line 2: error: syntax error, unexpected (", "instances": {}})
    text = agent.subject("direct", "FIX")
    assert "The rules of clingo it breaks" in text and "- Names: " in text and "never Ns(N)" in text
    monkeypatch.setattr(loop, "CLINGO_RULES", False)
    assert "The rules of clingo it breaks" not in agent.subject("direct", "FIX")


def test_a_subtask_not_implemented_has_its_reason(folder, monkeypatch):
    from core.decomposer import Decomposition
    found = Decomposition([Subtask("S1", "a"), Subtask("S2", "b"), Subtask("S3", "c", reuse="S1")], [])
    agent = Agent(folder, FakeLLM(codes=[]))
    reply = {"tool": "answer", "next_step": "DONE", "implement": ["S1"], "skipped": [{"id": "S2", "reason": "one  constraint"}]}
    monkeypatch.setattr(agent, "step", lambda *a: (a[-1](**reply), None, None))
    assert decomposing.choose(agent, found) == ["S1"]
    assert folder.read("subtasks/skipped.json") == {"S2": "one constraint", "S3": "it applies the template of S1 again"}
    decomposing.done(agent, Subtask("S1", "a"), False)  # no template: it leaves the templates to use, with why
    assert folder.read("subtasks/chosen.json") == [] and "tests do not pass" in folder.read("subtasks/skipped.json")["S1"]


def test_use_gives_the_subtasks_without_a_choice(folder):
    from core.decomposer import Decomposition
    found = Decomposition([Subtask("A", "a"), Subtask("B", "b"), Subtask("C", "c")], [])
    assert decomposing.used(found, "1,C,1") == ["A", "C"] and decomposing.used(found, "") == []
    with pytest.raises(ValueError):
        decomposing.used(found, "4")
    found, s1 = decomposed_folder(folder, [])
    folder.write_json("templates/S1.json", {"passed": True})
    agent = Agent(folder, FakeLLM(codes=[]), use=[])
    decomposing.implement_chosen(agent, found, only_missing=True)  # no LLM call: nothing given, nothing implemented
    assert folder.read("subtasks/chosen.json") == [] and folder.read("subtasks/skipped.json") == {"S1": "not given by the command (use=)"}
    assert decomposing.wired_template(agent, s1) is None and "- S1:" in decomposing.missing(agent)  # the final encoding writes it
    agent.use = ["S1"]
    assert decomposing.wired_template(agent, s1) == "tiger/S1"


def test_run_and_the_console_take_use(folder):
    import chat
    import run
    with pytest.raises(SystemExit):
        run.used(folder, "solve", "1")  # no decomposition yet
    decomposed_folder(folder, [])
    assert run.used(folder, "code", "1") == ["S1"] and run.used(folder, "solve", None) is None
    for command, use in (("run", "1"), ("solve", "2")):
        with pytest.raises(SystemExit):
            run.used(folder, command, use)
    assert chat.COMMAND.match("solve use=1,4,5")[3] == "1,4,5" and chat.COMMAND.match("code use=")[3] == ""
    assert chat.COMMAND.match("run 3")[2] == "3" and chat.COMMAND.match("solve")[3] is None
