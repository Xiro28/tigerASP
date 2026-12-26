"""The agent of tigerASP v4 on a small problem (reachability), with a fake LLM that answers each step as scripted: one
JSON object per message, a tool call or the answer, each with its next_step."""

import json
import re
import time

import pytest

from core.templater import on_code
import agent as loop
from agent import ASP_TOOLS, READ_TOOLS, Agent, Code, schema_of
from core import portions as portioning
from core.drafts import drafted, squeezed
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
ANALYSIS = "## Input\nedge/2, start/1\n## Output\nreach/1\n## Choices\nnone\n## Derived\nreach\n## Conditions\nnone\n## Plan\nrecursion"


def said(content: dict) -> dict:
    """An assistant message holding one JSON object."""
    return {"role": "assistant", "content": json.dumps(content)}


def answer(next_step: str = "DONE", **fields) -> dict:
    return said({"tool": "answer", "next_step": next_step, **fields})


def call(tool: str, next_step: str, **args) -> dict:
    return said({"tool": tool, "next_step": next_step, **args})


def results(messages: list[dict], tool: str = "") -> list[str]:
    """The results of the tool calls of a conversation (of one tool): each is the message after its call."""
    found = []
    for asked, given in zip(messages, messages[1:]):
        if asked["role"] == "assistant" and given["role"] == "user" and given["content"].strip():
            try:
                name = json.loads(asked["content"]).get("tool")
            except ValueError:  # a cut message: no call
                continue
            found += [given["content"]] if name and name != "answer" and name in (tool or name) else []
    return found


MARKS = {"This is the step ANALYZE": "ANALYZE", "This is the step PLAN": "PLAN", "Write the code now": "WRITE", "Fix the error": "WRITE",
         "Write the rules that take the place": "WRITE", "Find the rule at fault": "DIAGNOSE", "Find how to make its grounding smaller": "DIAGNOSE"}


SUBJECTS = ("This step writes the encoding", "This step looks into the last encoding", "This step changes a part", "does not run")  # the subjects of the steps


def task_of(messages: list[dict]) -> str:
    """The last message of a conversation with the subject of a step (the first one when none has)."""
    return next((m["content"] for m in reversed(messages) if m["role"] == "user" and any(s in m["content"] for s in SUBJECTS)),
                messages[1]["content"])


def current(messages: list[dict]) -> str:
    """The step a conversation is in: the last task of a step it got."""
    return next((step for m in reversed(messages) if m["role"] == "user" for mark, step in MARKS.items() if mark in m["content"]), "WRITE")


class FakeLLM:
    """Answers each step as scripted: codes (the encodings, in order)."""

    model, temperature, seed, tokens, calls, base_url = "fake", 0.0, 0, 0, 0, "http://fake"
    on = ""  # the instance of its runs of clingo (none: a try, that does not end the step)

    def _headers(self):
        return {}

    tagged, timed, note = LLM.tagged, LLM.timed, LLM.note  # the usage, as the real one (support/stats.py)

    def __init__(self, codes=(RIGHT,)):
        self.codes, self.asked, self.schemas, self.turn_thinks, self.limits = list(codes), [], [], [], []
        self.tag, self.usage = {}, []

    def chat(self, messages, think=None, schema=None, most=0, until=None):
        self.calls += 1
        last = messages[-1]
        self.asked.append(last.get("content", ""))
        if schema and "anyOf" in schema:
            self.schemas.append(schema)
            self.turn_thinks.append(think)
            self.limits.append((self.tag.get("state"), most))
            return self.agent(messages, schema["anyOf"][-1]["properties"])
        return {"role": "assistant", "content": ""}

    def agent(self, messages, fields):
        """The agent's steps: ANALYZE reads problem.md and moves to PLAN, which answers the plan; the encoding runs clingo
        once before answering."""
        task, last = task_of(messages), messages[-1]["content"]
        if "This is the step ANALYZE" in last:
            return call("cat", "PLAN", path="problem.md")
        if "This is the step PLAN" in last:
            return answer("PLAN", plan=ANALYSIS)
        if "cause" in fields:  # DEBUG, GROUND: every rule may change
            return answer(cause="the cause found", rules=[task.split("Its code:\n")[1].split("\n\nIt must be right")[0]], change="what it must say")
        writes = "This step writes the encoding of the problem" in task or "This step changes a part" in task
        if writes and last not in results(messages, "clingo"):
            return call("clingo", current(messages), code=self.codes[0], instance=self.on)
        if writes or "does not run" in task:
            return answer(strategy="a try", code=self.codes.pop(0) if len(self.codes) > 1 or "does not run" not in task else RIGHT)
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
    assert (folder.path / "notes" / "direct.md").read_text() == ANALYSIS  # the plan the model answered
    assert not (folder.path / "votes").exists() and not (folder.path / "portions").exists()  # no votes, nothing decomposed


def test_every_message_is_a_tool_or_the_answer_with_its_next_step(folder):
    llm = FakeLLM()
    Agent(folder, llm).solve()
    analyze, plan, write = (llm.schemas[k]["anyOf"] for k in (0, 1, 2))
    tools = ["cat", "grep", "echo", "clingo", "search_templates"]
    assert [o["properties"]["tool"]["const"] for o in analyze] == tools[:3]  # ANALYZE: only reads
    assert analyze[0]["properties"]["next_step"]["enum"] == ["ANALYZE", "PLAN"]
    assert plan[-1]["required"] == ["tool", "plan", "next_step"] and plan[0]["properties"]["next_step"]["enum"] == ["PLAN"]
    assert [o["properties"]["tool"]["const"] for o in write] == tools + ["answer"]
    # next_step last, every field required: the grammar of the server writes the required fields first
    assert all(o["required"][0] == "tool" and o["required"][-1] == "next_step" == list(o["properties"])[-1] for o in write)
    assert write[3]["required"] == ["tool", "code", "path", "instance", "next_step"]
    assert write[-1]["required"] == ["tool", "strategy", "code", "next_step"]
    assert write[0]["properties"]["next_step"]["enum"] == ["WRITE", "DONE"]  # the run chooses DEBUG and GROUND
    system = saved(folder, 1)[0]["content"]
    assert '"next_step"' in system and '- cat: Read a whole file' in system and '"path" (optional): a file or folder in it' in system


def test_after_the_plan_the_code_starts_from_the_plan_alone(folder):
    Agent(folder, FakeLLM()).solve()
    analysis = folder.read(str(next((folder.path / "conversations").glob("*_direct_plan_1.json")).relative_to(folder.path)))
    users = [m["content"] for m in analysis if m["role"] == "user"]
    assert "This is the step ANALYZE" in users[0] and "The problem to understand is in problem.md." in users[0] and "DECOMPOSE" not in users[0]
    assert users[1] == results(analysis, "cat")[0] and users[1].startswith(folder.problem().rstrip()) and "This is the step PLAN" in users[2]  # PLAN still has what was read
    write = saved(folder, 1)  # after the plan: the system prompt, then the step, with the plan as text
    assert [m["role"] for m in write][:2] == ["system", "user"]
    assert not results(write, "cat")  # not the analysis
    assert not any("This is the step PLAN" in m["content"] or m["content"].startswith('{"tool": "answer", "plan"') for m in write)
    step = write[1]["content"]
    assert "This step writes the encoding" in step and "Your plan (saved in" in step and ANALYSIS in step and "Write the code now" in step
    assert "Writing an encoding, step by step" in step and folder.encoding_info(1)["state"] == "WRITE"


class ReplanningLLM(FakeLLM):
    """In WRITE it asks to go back to ANALYZE: the code keeps it in WRITE."""

    def agent(self, messages, fields):
        if "Write the code now" in messages[-1]["content"]:
            return call("grep", "ANALYZE", pattern="reach", path="")
        return super().agent(messages, fields)


def test_after_the_plan_there_is_no_way_back_to_analyze(folder):
    llm = ReplanningLLM()
    assert Agent(folder, llm).solve() == 1
    write = saved(folder, 1)
    assert results(write, "grep")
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
    assert agent.attempts("direct").startswith("Failed attempts since your last plan:\n- F")


def test_a_clingo_error_is_fixed_and_is_not_an_attempt(folder):
    assert Agent(folder, FakeLLM(codes=[BROKEN, RIGHT])).solve() == 2
    assert folder.run(1)["status"] == "error" and folder.run(2)["status"] == "correct" and not folder.failures()


def test_a_wrong_encoding_is_an_attempt_and_it_is_fixed(folder):
    assert Agent(folder, FakeLLM(codes=[WRONG, RIGHT])).solve() == 2
    assert [f["id"] for f in folder.failures("direct")] == ["F1"] and "encoding 1, a try -> wrong" in folder.failures()[0]["text"]
    assert folder.kept() == 2


def looks(folder) -> list[list[dict]]:
    """The conversations of DEBUG and GROUND, in order."""
    return [folder.read(e["conversation"]) for e in events(folder, "step") if "diagnosis of encoding " in e["text"] and e.get("conversation")]


def test_debug_says_what_to_change_and_write_changes_it(folder):
    assert Agent(folder, FakeLLM(codes=[WRONG, BROKEN, RIGHT])).solve() == 3
    assert [folder.encoding_info(k)["state"] for k in (1, 2, 3)] == ["WRITE"] * 3
    assert [e["text"] for e in events(folder, "state")][2:] == ["direct: WRITE", "direct: DIAGNOSE (wrong results)", "direct: WRITE", "direct: WRITE", "direct: DONE"]
    debug, = looks(folder)  # the attempt failed: DEBUG starts clean, not from the conversation of WRITE
    task = debug[1]["content"]
    assert [m["role"] for m in debug[:2]] == ["system", "user"] and sum(m["role"] == "system" for m in debug) == 1
    assert "The files of the problem folder" in task and "Your plan (saved in" in task and ANALYSIS in task
    assert "Finding why an encoding is wrong, step by step" in task and "runs but gives wrong results" in task and "{" not in task.split("Then answer")[1]
    assert "F1: encoding 1, a try -> wrong" in task and "Its code:\n" + WRONG in task  # what was tried, and the code to change
    change = saved(folder, 2)
    asked = change[1]["content"]
    assert [m["role"] for m in change[:2]] == ["system", "user"] and "Your plan (saved in" in asked  # clean too: what DEBUG found, not its runs
    assert "What was found wrong:\nthe cause found" in asked and "The rules to change:\n" + WRONG in asked and "what it must say" in asked
    assert "Changing a part of an encoding, step by step" in asked and "only the rules that change" in asked and "Writing an encoding, step by step" not in asked
    fix = saved(folder, 3)  # a clingo error is not an attempt: WRITE goes on with its history
    written, answered = fix[1]["content"], json.loads(fix[2]["content"])
    assert "Your plan (saved in" in written and "The files of the problem folder" not in written and "This is the step" not in written
    assert answered["tool"] == "answer" and answered["code"] == BROKEN and not results(fix[:4])  # its answer, not its tool calls
    assert "Fixing a clingo error, step by step" in fix[3]["content"] and "Fix the error, changing only what it needs" in fix[3]["content"]


class Parting(FakeLLM):
    """DEBUG names one rule, first miscopied; WRITE gives only what takes its place."""

    on = "i1"
    first = "reach(X) :- start(X).\nreach(Y) :- reach(X),\n   edge(Y,X).  % backwards\n#show reach/1."

    def agent(self, messages, fields):
        if "cause" in fields:
            again = messages[-1]["content"].startswith("These rules are not in the encoding")
            return answer(cause="the edge is backwards", rules=["reach(Y) :- reach(X), edge(Y,X)." if again else "reach(Y) :- edge(Y,X)."], change="follow it")
        return super().agent(messages, fields)


def test_write_changes_only_the_rules_named(folder):
    llm = Parting([Parting.first, "reach(Y) :- reach(X), edge(X,Y).\n#show reach/1."])
    assert Agent(folder, llm).solve() == 2 and folder.run(2)["status"] == "correct"
    assert folder.encoding(2).strip() == "reach(X) :- start(X).\nreach(Y) :- reach(X), edge(X,Y).  % backwards\n#show reach/1."  # the rest to the letter, nothing twice
    asked = next(q for q in llm.asked if "This step changes a part" in q)
    assert "The rules to change:\nreach(Y) :- reach(X),\n   edge(Y,X).\n" in asked and "stays as it is:\nreach(X) :- start(X)." in asked
    assert any(q.startswith("These rules are not in the encoding") and "reach(Y) :- edge(Y,X)." in q for q in llm.asked)
    assert any("it is run on all of them" in e["text"] for e in events(folder, "decision"))  # the tool ran them with the rest: right


class Solving(FakeLLM):
    """DEBUG runs a right program with clingo before it answers."""

    def agent(self, messages, fields):
        if "cause" in fields and not results(messages, "clingo"):
            return call("clingo", "DIAGNOSE", code=RIGHT, instance="i1")
        return super().agent(messages, fields)


def test_a_right_program_debug_runs_is_kept(folder):
    assert Agent(folder, Solving(codes=[WRONG, WRONG])).solve() == 2
    assert folder.encoding(2).strip() == RIGHT and folder.encoding_info(2)["trial"] and len(folder.failures()) == 1


def test_every_failed_attempt_starts_a_clean_history(folder):
    agent = Agent(folder, FakeLLM(codes=[WRONG, WRONG + "\n% again", RIGHT]))
    assert agent.solve() == 3
    third = saved(folder, 3)
    assert [m["role"] for m in third[:2]] == ["system", "user"] and "F1: " in third[1]["content"] and "F2: " in third[1]["content"]
    assert not any(json.loads(m["content"]).get("code") in (WRONG, WRONG + "\n% again") for m in third if m["role"] == "assistant" and '"answer"' in m["content"])


class DoneEarlyLLM(FakeLLM):
    """It says DONE with a wrong encoding: the run corrects it."""

    def agent(self, messages, fields):
        found = super().agent(messages, fields)
        content = json.loads(found["content"])
        return said(content | {"next_step": "DONE"}) if content["tool"] == "answer" else found


def test_the_run_corrects_the_step_the_model_proposes(folder):
    assert Agent(folder, DoneEarlyLLM(codes=[WRONG, RIGHT])).solve() == 2
    assert folder.run(1)["status"] == "wrong" and len(looks(folder)) == 1


def test_nothing_before_the_code_names_asp_or_code(folder):
    llm = FakeLLM()
    Agent(folder, llm).solve()
    analysis = folder.read(str(next((folder.path / "conversations").glob("*_direct_plan_1.json")).relative_to(folder.path)))
    problem = (folder.path / "problem.md").read_text()
    given = " ".join(m["content"].replace(problem.strip(), "") for m in analysis if m["role"] in ("system", "user"))
    given += json.dumps([s for s in llm.schemas if '"clingo"' not in json.dumps(s)])
    assert "This is the step ANALYZE" in given and "This is the step PLAN" in given
    found = re.findall(r"\bASP\b|answer set|clingo|encod|UNSAT|predicate|template|\bcode\b|\bfacts?\b|ground", given, re.I) + re.findall("WRITE|DEBUG", given)
    assert found == []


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
    plan = [json.dumps(s) for s in llm.schemas if '"plan"' in json.dumps(s) and '"ANALYZE"' not in json.dumps(s)]
    assert plan and not any('"search_templates"' in s or '"clingo"' in s for s in plan)  # PLAN neither
    assert all('"search_parts"' in s for s in plan) and not any('"search_parts"' in s for s in analyze)  # PLAN: the same, in plain words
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
    assert found["encodings"] == 1 and found["attempts"] == 1 and found["portions"] == 0
    assert found["read"] == 900 and found["max_window"] == 0.9 and found["over_half"] == 1 and found["cut"] == found["empty"] == 1
    assert found["steps"]["PLAN"]["llm_s"] == 2.0 and found["tools"]["cat"] >= 1 and "pieces" not in found
    table = "\n".join(stats.tables([{"config": "agent", "problem": "p", "run": 1, "llm_calls": 1, "stats": found}]))
    assert "| p | 1 | 1 | 1 | 0 | 1 |" in table and "| PLAN | 1 | 900 | 50 | 900 | 2 | 2 | 0 | 0 | 1 | 1 |" in table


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
        if messages[-1]["content"] in results(messages, "clingo") and not getattr(self, "silent", False):
            self.silent = True
            return answer(strategy="ready", code="")
        return super().agent(messages, fields)


def test_an_answer_without_code_gets_the_same_task_again(folder, monkeypatch):
    monkeypatch.setattr(loop, "TRIALS", False)  # else the right program it ran is taken in its place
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
        if messages[-1]["content"].startswith("You reached the limit of tool calls"):
            self.last = messages[-1]["content"]
            return answer(strategy="last", code=RIGHT)
        n = sum(m["role"] == "assistant" for m in messages)
        return call("cat", "WRITE", path=f"problem.md#{n}")


def test_after_the_limit_of_tool_calls_only_the_answer(folder, monkeypatch):
    monkeypatch.setattr(loop, "TOOL_CALLS", 3)
    llm = EndlessLLM()
    assert Agent(folder, llm).solve() == 1 and folder.encoding_info(1)["strategy"] == "last"
    assert [o["properties"]["tool"]["const"] for o in llm.schemas[-1]["anyOf"]] == ["answer"]
    assert 'Its "code" is the whole encoding, as clingo reads it: your best so far, not a program that tests a part of it.' in llm.last


class LateLLM(FakeLLM):
    """It answers only when the time is up: the plan, then a wrong encoding."""

    def agent(self, messages, fields):
        last = messages[-1]["content"]
        if last.startswith("The time for this problem is up"):
            return answer(strategy="late", code=WRONG) if '"code"' in last else answer("PLAN", plan=ANALYSIS)
        return super().agent(messages, fields)


def test_when_the_time_is_up_the_step_answers_once_and_stops(folder, monkeypatch):
    monkeypatch.setattr(loop, "TIME_LIMIT", 1)
    llm = LateLLM()
    agent = Agent(folder, llm, started=time.time() - 61)
    assert agent.solve() == 1 and folder.encodings() == [1] and folder.run(1)["status"] != "correct"
    assert all([o["properties"]["tool"]["const"] for o in s["anyOf"]] == ["answer"] for s in llm.schemas)
    assert any("1 minutes are up: stop" in e["text"] for e in events(folder, "decision"))
    assert 'your best so far' in llm.asked[-1]


class RepeatingLLM(FakeLLM):
    """A clingo call made twice, then the right encoding."""

    def agent(self, messages, fields):
        done = len(results(messages))  # the echo of ANALYZE is the first
        script = [("clingo", {"code": RIGHT, "instance": ""}), ("clingo", {"code": RIGHT, "instance": ""})]
        if done == 0:
            return super().agent(messages, fields)
        if done <= len(script):
            name, arguments = script[done - 1]
            return call(name, "WRITE", **arguments)
        return answer(strategy="a try", code=RIGHT)


def test_a_repeated_call_runs_again(folder):
    assert Agent(folder, RepeatingLLM()).solve() == 1
    clingo = [re.sub(r"seconds: \{.*?\}", "", c) for c in results(saved(folder, 1), "clingo")]  # the times change
    assert "status: SAT" in clingo[0] and clingo[1] == clingo[0]  # the same call, run again


def test_the_clingo_reminder_is_in_write_debug_and_ground_only(folder):
    agent, reminder = Agent(folder, FakeLLM()), "- Names:"
    assert reminder not in agent.system("WRITE") + agent.system("PLAN")
    assert all(reminder in agent.decide("direct", s) and "The clingo reminder" in agent.decide("direct", s) for s in ("WRITE", "DIAGNOSE"))
    assert all(reminder not in agent.decide("direct", s) for s in ("ANALYZE", "PLAN"))


def test_the_clingo_tool_and_the_report_say_why(folder):
    agent, code = Agent(folder, FakeLLM()), "\nreach(X) :- start(X).\nreach(y) :- reach(x), edge(x,y), x < y+1.\n#show reach/1."
    said = agent.tool_clingo(code=code, instance="i1")
    assert "why: x, y are constants, not variables" in said and "clingo says: info:" in said and "line 3" not in said and "<block>" not in said, said
    assert "why: X: only in comparisons" in (error := agent.tool_clingo(code="far(X) :- X > 1.", instance="i1")) and "clingo says" not in error
    folder.add_encoding(code, {"phase": "direct", "strategy": "x", "state": "WRITE", "templates": []})
    assert runner.report(runner.run_encoding(folder, 1)).count("x, y are constants, not variables") == 1  # once, not for each instance
    folder.add_encoding("far(X) :- X > 1.", {"phase": "direct", "strategy": "x", "state": "WRITE", "templates": []})
    assert "why: X: only in comparisons" in runner.report(runner.run_encoding(folder, 2)) and "why: X:" in agent.subject("direct", "WRITE")


def test_a_program_that_optimizes_is_told_so(folder):
    agent, note = Agent(folder, FakeLLM()), "note: this program optimizes"
    assert note in agent.tool_clingo(RIGHT + "\n#minimize{ 1,X : reach(X) }.", instance="i1")
    assert note not in agent.tool_clingo(RIGHT + "\n% no #minimize here", instance="i1")
    folder.add_encoding(WRONG + "\n:~ reach(X). [1,X]", {"phase": "direct", "strategy": "x", "state": "WRITE", "templates": []})
    assert runner.report(runner.run_encoding(folder, 1)).count(note) == 1
    folder.add_encoding(WRONG, {"phase": "direct", "strategy": "x", "state": "WRITE", "templates": []})
    assert note not in runner.report(runner.run_encoding(folder, 2))


def test_an_optimum_not_proven_in_time_is_too_slow():
    program, facts = "1 { pick(X) : n(X) } 1. #minimize{ X : pick(X) }.", "n(1..3)."
    stopped = {"status": "SAT", "answers": [], "costs": [], "messages": [], "times": {"solve": 120.1}}
    for expected in ("pick(1).", lambda answer: ""):  # an only answer, a judge of many
        errors, _ = runner.answer_errors(program, facts, expected, stopped)
        assert len(errors) == 1 and errors[0].startswith("the solving takes more than 120 s and is stopped"), errors
        assert runner.only_slow({"i1": {"status": "SAT", "errors": errors}})
    proven = stopped | {"answers": [["pick(1)"]], "costs": [[1]]}
    assert runner.answer_errors(program, facts, "pick(1).", proven)[0] == []
    assert runner.answer_errors("pick(1).", facts, lambda answer: "", stopped | {"answers": [[]]})[0] == []


def test_an_output_in_another_form_is_a_wrong_run(folder):
    folder.path.joinpath("problem.md").write_text("Reach the nodes.\n## Output\n`reach(X,N)`: node X is reached, in N steps.")
    folder.path.joinpath("instances", "i1.expected").unlink(missing_ok=True)
    folder.add_encoding(RIGHT + "\n#show reach/1.", {"phase": "direct", "strategy": "x", "state": "WRITE", "templates": []})
    run = runner.run_encoding(folder, 1)
    assert run["status"] == "wrong" and "it asks for reach(X,N), that is reach/2, and the encoding shows reach/1" in runner.report(run)


def test_the_comparisons_of_prolog_are_corrected(folder):
    agent, code = Agent(folder, FakeLLM()), "far(X) :- edge(X,Y), X \\= Y.\n#show far/1."
    assert "status: SAT" in agent.tool_clingo(code=code, instance="i1") and "far(a)" in agent.tool_clingo(code=code, instance="i1")
    folder.write("solve.lp", code)
    assert "far(a)" in agent.tool_clingo(path="solve.lp", instance="i1")  # from a file too
    assert "q(2)" in (small := agent.tool_clingo(code="p(1..5). q(X) :- p(X), X =< 2. #show q/1.")) and "q(3)" not in small
    assert "status: SAT" in agent.tool_clingo(code="p(1..5). q(X) :- p(X), X\\2 = 1.")  # the modulo stays


def test_the_comparisons_of_prolog_are_corrected_in_the_encoding(folder):
    class Prolog(FakeLLM):
        def chat(self, *args, **kwargs):
            message = super().chat(*args, **kwargs)
            return message | {"content": message["content"].replace("reach(Y) :- reach(X), edge(X,Y).", "reach(Y) :- reach(X), edge(X,Y), X \\\\= Y.")}
    k = Agent(folder, Prolog()).solve()
    assert "X != Y" in folder.encoding(k) and folder.run(k)["status"] == "correct"


def test_debug_reads_the_wrong_encoding_in_words(folder, monkeypatch):
    monkeypatch.setattr(loop, "CNL", True)
    agent = Agent(folder, FakeLLM())
    words = "For every X: reach(X) is true when start(X) is true."
    folder.add_encoding(WRONG, {"phase": "direct", "strategy": "the start only", "state": "WRITE", "templates": []})
    runner.run_encoding(folder, 1)
    assert words in agent.decide("direct", "DIAGNOSE") and "encodings/encoding_1.lp says" in agent.decide("direct", "DIAGNOSE")
    assert all(words not in agent.decide("direct", s) for s in ("WRITE",))
    assert words not in agent.subject("direct", "DIAGNOSE")  # not in the history


def test_debug_reads_how_a_constraint_comes_to_be_violated_and_the_history_does_not_keep_it(folder):
    code = RIGHT + "\n3 { stop(X) : reach(X) }.\nhalt(X) :- stop(X), start(X).\n:- not halt(b)."
    agent = Agent(folder, FakeLLM(codes=[code, RIGHT]))
    assert agent.solve() == 2 and folder.run(1)["unsat"]["found"][0]["blame"]
    told = [m["content"] for m in looks(folder)[0] if "come to be violated" in m["content"]]
    assert len(told) == 1 and "halt(b) is not true: halt(X) :- stop(X); start(X) lacks only start(b)" in told[0]
    assert "{blame" not in told[0] and "{explosion" not in told[0]
    kept = "\n".join(m["content"] for m in agent.histories["direct"])
    assert "Find the rule at fault" not in kept and "come to be violated" not in kept and "without one of these it has an answer set" in told[0]
    assert all("come to be violated" not in agent.decide("direct", s) for s in ("WRITE",))


def test_without_cnl_debug_reads_no_words_and_the_reminder_is_the_plain_one(folder, monkeypatch):
    agent = Agent(folder, FakeLLM())
    folder.add_encoding(WRONG, {"phase": "direct", "strategy": "the start only", "state": "WRITE", "templates": []})
    runner.run_encoding(folder, 1)
    assert loop.CNL is False  # the default
    monkeypatch.setattr(loop, "CNL", True)
    with_words = agent.decide("direct", "DIAGNOSE")
    monkeypatch.setattr(loop, "CNL", False)
    without = agent.decide("direct", "DIAGNOSE")
    assert "is true when" in with_words and "put in words" in with_words
    assert "is true when" not in without and "What each rule of your encoding" not in without and "- Names:" in without
    assert agent.system("DIAGNOSE") == Agent(folder, FakeLLM()).system("DIAGNOSE")


def test_debug_reads_the_description_of_a_template_applied(folder, monkeypatch):
    monkeypatch.setattr(loop, "CNL", True)
    agent = Agent(folder, FakeLLM())
    folder.add_encoding(REACH + "\n:- reach(c).", {"phase": "direct", "strategy": "a template", "state": "WRITE", "templates": []})
    assert runner.run_encoding(folder, 1)["status"] == "wrong"
    described = next(t.description for t in agent.library if t.call == "@lib/reachability")
    assert "What it does: " + " ".join(described.split()) in agent.decide("direct", "DIAGNOSE")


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
    assert tool("echo", {"path": "facts/plan.md", "text": "plan"}).startswith("written") and tool("cat", {"path": "facts/plan.md"}) == "plan"
    assert "outside the folder" in tool("cat", {"path": "../x"}) and "instances/i1.lp: start(a)" in tool("grep", {"pattern": "edge\\(d"})
    assert tool("grep", {"pattern": "edge\\(d", "path": "instances/i1.lp"}).startswith("start(a)")  # one file: its lines alone
    assert "written by the framework" in tool("echo", {"path": "portions/P1.json", "text": "x"})
    found = tool("clingo", {"code": REACH + "\n" + "#show reach/1.", "instance": "i1"})
    assert "status: SAT" in found and "reach(c)" in found
    assert tool("clingo", {"path": "problem.md", "instance": "i1"}).startswith("status: ERROR")


def test_nothing_outside_the_folder_is_read_by_grep_include_or_script(folder, monkeypatch):
    monkeypatch.setattr(loop, "TRIALS", False)  # the checker named below does not exist
    tool = Agent(folder, FakeLLM()).tool
    (folder.path / ".checker").write_text("/somewhere/else")
    assert tool("grep", {"pattern": "some", "path": ".checker"}).startswith("there is no file")
    assert ".checker" not in tool("grep", {"pattern": "."})
    for code in ['#include "instances/i1.lp".', '#script (python)\nimport os\n#end.', '#include <incmode>.']:
        assert tool("clingo", {"code": REACH + "\n" + code, "instance": "i1"}).startswith(f"#{'script' if 'script' in code else 'include'} is not allowed")
    assert "status: SAT" in tool("clingo", {"code": REACH + "\n% no #include here", "instance": "i1"})  # a comment is no directive
    folder.add_encoding(REACH + '\n#include "instances/i1.lp".', {"step": "WRITE"})
    assert runner.run_encoding(folder, 1)["error"].startswith("#include is not allowed")


def test_a_program_in_parts_does_not_run(folder):
    code = "reach(X) :- start(X).\n#program step2.\nreach(Y) :- reach(X), edge(X,Y)."
    assert Agent(folder, FakeLLM()).tool("clingo", {"code": code, "instance": "i1"}).startswith("#program is not allowed")
    folder.add_encoding(code, {"step": "WRITE"})
    assert runner.run_encoding(folder, 1)["error"].startswith("#program is not allowed")


def test_cat_gives_a_file_whole_and_cuts_only_a_very_long_one(folder):
    tool = Agent(folder, FakeLLM()).tool
    tool("echo", {"path": "facts/long.lp", "text": "\n".join(f"p({i})." for i in range(1, 1001))})
    assert tool("cat", {"path": "facts/long.lp"}).endswith("p(1000).")  # 1000 lines, about 9,000 characters: whole
    tool("echo", {"path": "facts/huge.lp", "text": "\n".join(f"p({i})." for i in range(1, 5001))})
    huge = tool("cat", {"path": "facts/huge.lp"})
    assert huge.startswith("p(1).") and "p(5000)." not in huge and huge.endswith("read the rest with grep)")
    assert "the file has 5000 lines" in huge


def test_the_procedure_of_a_step_is_in_its_message_and_there_are_no_skills(folder):
    agent = Agent(folder, FakeLLM())
    system = agent.system("WRITE")
    assert "read_skill" not in system and "Skills" not in system and "Fixing a clingo error" not in system
    assert "Write the code now" in agent.decide("direct", "WRITE") and "Writing an encoding, step by step" in agent.decide("direct", "WRITE")
    assert "Applying a template, step by step" in agent.decide("direct", "WRITE")
    assert "Finding why an encoding is wrong" in agent.decide("direct", "DIAGNOSE")
    assert "Finding why the grounding or the solving is too slow" in loop.procedure_text(["ground"])
    k = folder.add_encoding(BROKEN, {"phase": "direct"})
    runner.run_encoding(folder, k)
    assert "Fixing a clingo error" in agent.decide("direct", "WRITE") and "Writing an encoding" not in agent.decide("direct", "WRITE")


def test_the_templates_close_to_the_sentences_of_the_plan_come_under_it(folder, monkeypatch):
    import numpy as np
    from core.template_search import Search, sentences
    plan = ("## Input\nthe links of the graph, from one node to another\n## Derived\n- the nodes that can be reached from the start\n"
            "## Conditions\nIt is wrong when:\n1. some node of the graph is never reached at all\n2. a node is reached, but from no start")
    assert sentences(plan) == ["the nodes that can be reached from the start", "some node of the graph is never reached at all",
                               "a node is reached, but from no start"]
    asked = []

    def embed(self, texts):  # a template is near a sentence that says its word
        asked.append(texts)
        return np.array([[float("reach" in t and "never" not in t), float("never" in t or "every node" in t), 0.1] for t in texts])
    monkeypatch.setattr(Search, "embed", embed)
    folder.write("notes/direct.md", plan)
    agent = Agent(folder, FakeLLM())
    agent.library = [t for t in agent.library if t.call in ("@lib/reachability", "@lib/every node reached")]
    opening = agent.told("direct", "WRITE", "S")
    assert '- "@lib/reachability": ' in opening and '- "@lib/every node reached": ' in opening  # two parts, two templates
    assert "several can work together" in opening and "search another with search_templates" in opening and "close to parts of it" not in agent.told("direct", "WRITE", "S", plan=False)
    searches = len(asked)
    agent.told("direct", "WRITE", "S")
    assert len(asked) == searches  # once for a plan
    assert "template" not in agent.told("direct", "ANALYZE", "S")


def test_plan_gets_the_templates_in_plain_words_and_those_it_names_come_under_it(folder, monkeypatch):
    import numpy as np
    from core.library import plain_words
    from core.template_search import Search, problem_sentences
    asked = []

    def embed(self, texts):  # the loop is near everything
        asked.append(texts)
        return np.array([[1.0 if t.startswith("hamiltonian cycle") or "Given a sentence" in t or "Given keywords" in t
                          else 0.0, 0.1] for t in texts])
    monkeypatch.setattr(Search, "embed", embed)
    agent = Agent(folder, FakeLLM())
    assert set(plain_words()) == {t.call for t in agent.library}  # one sentence for each template
    leaked = re.compile(r"\bASP\b|answer set|clingo|encod|predicate|template|\bcode\b|\bfacts?\b|ground|`|/\d", re.I)
    assert not [w for w in plain_words().values() if leaked.search(w)]
    assert problem_sentences("# Title\n- The fence is **one loop**, closed. It never crosses or touches itself; it goes through every point.") == [
        "The fence is one loop, closed.", "It never crosses or touches itself;", "it goes through every point."]
    task = agent.decide("direct", "PLAN")
    line = '- "@dumbo/hamiltonian cycle": Chooses a closed tour'
    assert line in task and "- search_parts: " in task and "{parts" not in task and not leaked.search(task)
    assert agent.tool("search_parts", {"keywords": "a loop"}).startswith(line)  # without how a template is applied
    folder.write("notes/direct.md", "## Choices\nthe tour is made by @dumbo/Hamiltonian cycle on the towns, and the rest by @lib/count bounds")
    opening = agent.told("direct", "WRITE", "S")
    assert opening.index('- "@dumbo/hamiltonian cycle": Guess') < opening.index('- "@lib/count bounds": ')  # named: with their interfaces
    assert opening.count('- "@dumbo/hamiltonian cycle"') == 1


def test_a_template_is_proposed_only_when_close_enough_first_the_closest_of_each_sentence(folder, monkeypatch):
    import numpy as np
    from core.template_search import SIMILAR, Search
    search = Search(Agent(folder, FakeLLM()).library[:4], FakeLLM())
    a, b, c, _ = search.templates
    rows = np.array([[0.9, 0.8, 0.7, 0.0], [0.0, 0.1, SIMILAR, 0.2], [0.1, 0.2, SIMILAR - 0.01, 0.3]])
    monkeypatch.setattr(search, "by_meaning", lambda texts, instruction=None: rows[:len(texts)])
    assert search.for_each(["x", "y", "z"], "", 6) == [a, c, b]  # two for a sentence at most, the second ones last
    assert search.for_each(["x", "y", "z"], "", 2) == [a, c]
    monkeypatch.setattr(search, "by_meaning", lambda texts, instruction=None: rows[2:] * 0.5)
    assert search.for_each(["z"], "", 6) == []


def test_without_the_embedder_the_templates_are_searched_by_words(folder):
    folder.write("notes/direct.md", "## Derived\nthe nodes that can be reached from the start\n## Conditions\nit is wrong when a wizard sings loudly")
    agent = Agent(folder, FakeLLM())
    opening = agent.told("direct", "WRITE", "S")
    assert '- "@dumbo/reachable nodes": ' in opening and "searched by words" in (folder.path / "history.jsonl").read_text()
    assert agent.tool("search_templates", {"keywords": "transitive closure"}).startswith('- "@dumbo/transitive closure": ')
    assert agent.search.for_plan("## Conditions\nit is wrong when a wizard sings loudly") == []


def test_the_procedures_of_a_step(folder):
    slow = {"status": "wrong", "instances": {"a": {"errors": ["the grounding takes more than 30 s: ..."]}, "b": {"errors": ["wrong"]},
                                             "c": {"errors": ["x", "the solving takes more than 30 s and is stopped"]}}}
    assert loop.run_procedures(slow) == ["debug", "ground"] and loop.run_procedures({"status": "error"}) == []
    assert Agent(folder, FakeLLM()).after(slow) == "DIAGNOSE" and Agent(folder, FakeLLM()).after(None) == "WRITE"
    assert loop.error_procedures({"error": "line 3: error: unsafe variables in: ..."}) == ["fix"]
    assert loop.error_procedures({"error": "x", "templates": ["@lib/reachability"]}) == ["fix", "templates"]
    assert loop.error_procedures({"error": "these __apply_template__ calls are not ended by a full stop ..."}) == ["templates"]
    assert loop.procedure_text(["write"]).startswith("Writing an encoding, step by step") and loop.procedure_text([]) == ""


def test_the_direct_task_does_not_ask_to_search_again_what_gave_nothing(folder):
    agent = Agent(folder, FakeLLM())
    searched = {"tool": "search_templates", "next_step": "ANALYZE", "keywords": "graph, reachability"}
    path = folder.save_conversation("code", [{"role": "assistant", "content": json.dumps(searched)}])
    folder.add_encoding(WRONG, {"phase": "direct", "conversation": path, "templates": []})
    task = agent.code_text("DIAGNOSE")
    assert "Find the templates" not in task and "(keywords: graph, reachability)" in task
    folder.add_encoding(WRONG, {"phase": "direct", "conversation": path, "templates": ["@dumbo/reachability"]})
    assert "keywords" not in agent.code_text("DIAGNOSE")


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
    assert "without one of these it has an answer set: #false :- reach(c)." in runner.report(result)


def rejected(program: str, expected: str) -> tuple[dict, str]:
    from support import runner
    found = runner.rejection(program, "", expected, {}, runner.own_rules(program))
    return found, runner.rejection_text({"instance": "c1"} | found)


def test_the_run_says_which_constraints_reject_the_expected_output():
    guess = "n(1..3).\n1 { pick(X) : n(X) } 2.\n"
    found, said = rejected(guess + ":- pick(X), X > 2.\n:- not pick(1), not pick(3).", "pick(3).")
    assert found["kind"] == "one" and len(found["found"]) == 1 and found["found"][0]["violated"] == {"X": "3"}
    assert "only this constraint rejects it: #false :- pick(X); X > 2." in said and "line" not in said
    found, said = rejected(guess + ":- pick(3).\n:- pick(X), X > 2.\n:- not pick(1), not pick(3).", "pick(3).")
    assert found["kind"] == "each" and "each of these rejects it on its own: #false :- pick(3).; #false :- pick(X); X > 2." in said
    assert "pick(1)" not in said


def test_the_run_says_when_the_rules_and_not_the_constraints_miss_the_expected_output():
    found, said = rejected("n(1..3).\nopens(X) :- n(X), X > 5.\nopens(-1) :- not opens(6).\n:- opens(7).", "opens(2).")
    assert found["kind"] == "rules" and "no constraint is the cause" in said
    assert "Of its 1 atoms they never derive 1 atoms: opens(2)." in said and "opens derives 1 atoms: opens(-1)" in said
    found, said = rejected("a(1..3).", "a(1). a(2).")
    assert found["besides"] == ["a(3)"] and "they also derive 1 atoms: a(3)." in said
    found, said = rejected("1 { a(1..2) } 1.", "a(1). a(2).")
    assert said.endswith("Its atoms are never all true together.")


def test_a_wrong_run_says_whether_the_encoding_admits_the_known_valid_output(folder):
    from support import runner
    guess = "n(1..3).\n1 { pick(X) : n(X) } 2.\n:- pick(1).\n#maximize { X : pick(X) }.\n"
    admission = lambda program, why=True: runner.admission(program, "", "pick(2).", {}, runner.own_rules(program), why)
    assert admission(guess) == {"kind": "admitted"}  # it is not the best one: the optimization is left aside
    out = admission(guess + ":- pick(2).")
    said = runner.admission_text({"instance": "example"} | out)
    assert out["kind"] == "one" and "It is one of many: this is no mistake when" in said and "only this constraint rejects it: #false :- pick(2)." in said
    assert admission(guess + ":- pick(2).", why=False) == {}  # only too slow: it may be left out on purpose
    late = {"status": "UNKNOWN", "errors": ["the grounding takes more than 60 s"]}
    assert runner.only_slow({"a": late, "b": {"status": "SAT", "errors": []}})
    assert not runner.only_slow({"a": late, "b": {"status": "UNSAT", "errors": ["it must have an answer set"]}})
    (folder.path / "instances" / "i1.possible").write_text("reach(a). reach(b). reach(c).", encoding="utf-8")
    assert "admission" not in runner.run_encoding(folder, folder.add_encoding(RIGHT, {"phase": "direct"}))
    wrong = runner.run_encoding(folder, folder.add_encoding(WRONG, {"phase": "direct"}))
    assert "the known valid output (i1.possible) is not an answer set" in runner.report(wrong)


def test_only_the_expected_output_the_agent_sees_is_explained(folder):
    from support import runner
    (folder.path / "instances" / "i1.expected").write_text("reach(a). reach(b). reach(c).", encoding="utf-8")
    assert "rejection" not in runner.run_encoding(folder, folder.add_encoding(RIGHT, {"phase": "direct"}))
    wrong = runner.run_encoding(folder, folder.add_encoding(WRONG, {"phase": "direct"}))
    assert wrong["rejection"]["kind"] == "rules" and "why the expected output is not an answer set" in runner.report(wrong)
    assert "admission" not in wrong
    facts = {"small": "a.", "large": "a. b. c."}
    sat = {"status": "SAT", "errors": ["x"]}
    assert runner.first_rejected({"small": sat, "large": sat | {"rejected": True}}, facts) == "large"
    assert runner.first_rejected({"small": sat, "large": {"status": "UNSAT", "errors": ["x"]}}, facts) is None
    report: dict = {}  # a problem with many solutions: the checker's verdict, no expected output to explain
    from core.validate import example_errors
    assert example_errors("a.", lambda answer: "no", [], {"status": "SAT", "answers": [["a"]], "costs": []}, report, False)
    assert "rejected" not in report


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
            reads = len(results(messages))
            return call("cat", "ANALYZE" if self.stay or reads < 3 else "PLAN", path="problem.md")
        return super().agent(messages, fields)


def test_analyze_stays_until_the_model_moves_to_plan(folder):
    assert Agent(folder, AnalyzingLLM()).solve() == 1
    plan = folder.read(str(next((folder.path / "conversations").glob("*_direct_plan_1.json")).relative_to(folder.path)))
    assert len(results(plan, "cat")) == 4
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


def test_every_encoding_has_the_same_seed(folder):
    llm = SeedsLLM(codes=[WRONG, WRONG, RIGHT])
    assert Agent(folder, llm).solve() == 3
    assert {seed for step, seed in llm.seen if step in ("WRITE", "DIAGNOSE")} == {0}
    assert llm.seed == 0


def test_a_clingo_error_made_before_in_the_same_rule_is_shown_as_repeated(folder):
    agent = Agent(folder, FakeLLM())
    unsafe = "node(X) :- size(N), X < N."
    for k, code in enumerate(["reach(X) :- start(X).\n" + unsafe, unsafe, "% other\nreach(X) :- start(X).\n" + unsafe], 1):
        n = folder.add_encoding(code, {"phase": "direct", "strategy": f"try {k}"})
        line = code.splitlines().index(unsafe) + 1
        folder.save_run(n, {"encoding": n, "status": "error", "error": f"line {line}: error: unsafe variables in: node(X)", "instances": {}})
    text = agent.subject("direct", "WRITE")
    assert "This is the same error, in the same rule, as in 2 earlier encodings" in text
    assert "encodings/encoding_1.lp, encodings/encoding_2.lp" in text and unsafe in text
    other = folder.add_encoding("p(X) :- q(Y).", {"phase": "direct"})
    folder.save_run(other, {"encoding": other, "status": "error", "error": "line 1: error: unsafe variables in: p(X)", "instances": {}})
    assert "same error" not in agent.subject("direct", "WRITE")  # another error: nothing repeated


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


# ---------------------------------------------------------------- portions: the rules that ground most (GROUND)


TIMED_OUT = {"encoding": 3, "instances": {"big": {"errors": ["the grounding takes more than 20 s: the program grounds too many atoms"],
             "heaviest": [{"key": "pair", "ground": 900000, "lines": [3], "rules": ["..."]},
                          {"key": "sum", "ground": 50000, "lines": [4], "rules": ["..."]}]}, "small": {"errors": []}}}
HEAVY = "num(1..300).\n% pairs\npair(X,Y,Z) :- num(X), num(Y), num(Z), X < Y.\nsum(X,Y) :- pair(X,Y,_).\n:- sum(X,Y), X+Y > 1000.\nout(X) :- sum(X,_).\n#show out/1.\n"


def test_a_portion_is_the_heaviest_rules_and_those_that_read_them_with_what_the_rest_needs():
    portion = portioning.portion_of(HEAVY, TIMED_OUT, ["out(1) out(2)", None], 1)
    assert portion.id == "P1" and portion.instances == ["big"] and portion.spans == [(3, 3), (4, 4)]  # pair makes 95%: alone
    assert portion.code == "pair(X,Y,Z) :- num(X), num(Y), num(Z), X < Y.\nsum(X,Y) :- pair(X,Y,_)."  # and the rule that reads it
    assert portion.inputs == ["num/1"] and portion.outputs == ["sum/2"]  # pair/3 is inside: it may change
    assert portioning.portion_of(HEAVY, {"encoding": 3, "instances": {"big": {"errors": ["wrong"]}}}, [], 1) is None
    few = {"encoding": 3, "instances": {"big": TIMED_OUT["instances"]["big"] | {"heaviest": [{"key": "pair", "ground": 10000, "lines": [3], "rules": ["..."]}]}}}
    assert portioning.portion_of(HEAVY, few, [], 1) is None  # 10,000 counted: the rules that explode were not reached


def test_a_grounding_too_long_goes_to_ground_told_the_rules_that_ground_most(folder, monkeypatch):
    monkeypatch.setattr(runner, "EXAMPLE_GROUND", 1)
    monkeypatch.setattr(runner, "GROUND_COUNT", 1)
    monkeypatch.setattr(loop, "TOOL_GROUND", 1)
    heavy = RIGHT + "\nn(1..400).\nbig(X,Y,Z) :- n(X), n(Y), n(Z).\nfar(X) :- big(X,_,_), reach(a).\n:- far(X), X > 400.\n#show reach/1."
    agent = Agent(folder, FakeLLM(codes=[heavy, RIGHT]))
    assert agent.solve() == 2
    assert "the grounding takes more than 1 s" in folder.run(1)["instances"]["i1"]["errors"][0]
    portion = folder.read("portions/P1.json")
    assert portion["code"] == "big(X,Y,Z) :- n(X), n(Y), n(Z).\nfar(X) :- big(X,_,_), reach(a)."
    told = looks(folder)[0][1]["content"]
    assert "Find how to make its grounding smaller" in told
    assert "The grounding of encodings/encoding_1.lp takes too long on i1" in told and "These rules make most of its ground rules" in told and "line" not in told.split("Their ground rules")[0]
    assert "define far/1" in told and "Look at these\nrules first" in told
    assert folder.run(1)["explosion"]["instance"] == "i1" and "Where the grounding grows on i1" in told
    assert "1. big, " in told and "It joins n/1 (400 atoms) with n/1 (400 atoms) with n/1 (400 atoms)" in told
    assert "They grow from: big (" in told and "Where the grounding grows" not in "\n".join(m["content"] for m in agent.histories["direct"])


def test_ground_reads_how_to_write_the_heavy_rules_again_and_the_history_does_not_keep_it(folder, monkeypatch):
    monkeypatch.setattr(runner, "EXAMPLE_GROUND", 1)
    monkeypatch.setattr(runner, "GROUND_COUNT", 1)
    heavy = RIGHT + "\nn(1..400).\npair(X,Y) :- n(X), n(Y).\nfar(X) :- pair(X,Y), pair(Y,Z), pair(Z,W), X < Y.\n:- far(X), X > 400.\n#show reach/1."
    agent = Agent(folder, FakeLLM(codes=[heavy, RIGHT]))
    assert agent.solve() == 2 and len(folder.run(1)["shrink"]) == 1
    told = looks(folder)[0][1]["content"]
    assert "How to write again what grounds too much" in told and "in place of  far(X)" in told and "pair(Z,_)" in told and "{shrink" not in told
    assert "How to write again" not in "\n".join(m["content"] for m in agent.histories["direct"])
    assert all("How to write again" not in agent.decide("direct", s) for s in ("WRITE", "DIAGNOSE"))


def test_a_grounding_too_long_goes_to_ground_and_a_wrong_instance_goes_to_debug_first(folder):
    agent = Agent(folder, FakeLLM())
    k = folder.add_encoding(RIGHT, {"phase": "direct"})
    heavy = {"encoding": k, "status": "wrong", "instances": {"i1": {"errors": ["the grounding takes more than 1 s: ..."],
             "heaviest": [{"key": "reach", "ground": 900000, "lines": [1, 2], "rules": []}]}}}
    folder.save_run(k, heavy)
    assert agent.after(heavy) == "DIAGNOSE" and agent.diagnosis("direct") == "ground"
    both = dict(heavy, instances=heavy["instances"] | {"i2": {"errors": ["wrong answer set"]}})
    assert loop.run_procedures(both)[0] == "debug"
    stopped = {"encoding": k, "status": "wrong", "instances": {"i1": {"errors": ["the program is UNKNOWN, it must have an answer set",
                                                                              "the solving takes more than 30 s and is stopped"]}}}
    assert loop.run_procedures(stopped) == ["ground"]  # its UNKNOWN comes from the solving stopped: not a wrong result


UNSAT = RIGHT + "\n:- reach(c)."


def test_an_unsat_stays_in_debug_however_many_attempts(folder):
    assert Agent(folder, FakeLLM(codes=[UNSAT] * 5 + [RIGHT])).solve() == 6
    assert [folder.encoding_info(k)["state"] for k in range(1, 7)] == ["WRITE"] * 6 and len(looks(folder)) == 5
    assert not folder.portions() and "DECOMPOSE" not in json.dumps(saved(folder, 6))


def test_when_no_constraint_alone_makes_it_unsat_two_are_removed_together():
    program = "a.\nb :- a.\n:- a.\n:- b."  # each of the two constraints alone forbids every answer set
    unsat = runner.unsat_causes(program, "", {}, runner.own_rules(program))
    assert unsat["found"] == [] and [(x["line"], y["line"]) for x, y in unsat["pairs"]] == [(3, 4)]
    assert "without these two together: #false :- a. and #false :- b." in runner.unsat_text({"instance": "c1"} | unsat)


# ---------------------------------------------------------------- the plan, empty answers, files read, the best encoding


def test_a_plan_without_text_is_asked_again(folder):
    class Blank(FakeLLM):
        """Its first plan is empty."""
        def agent(self, messages, fields):
            if "This is the step PLAN" in messages[-1]["content"] and not self.__dict__.get("blank"):
                self.blank = True
                return answer("PLAN", plan=" ")
            return super().agent(messages, fields)
    agent = Agent(folder, Blank())
    assert agent.solve() == 1 and agent.plan("direct") == ANALYSIS
    assert not (folder.path / "notes" / "spec.json").exists()
    plan = folder.read(next(f"conversations/{f.name}" for f in (folder.path / "conversations").glob("*_plan_2.json")))
    assert not any('"plan": " "' in m["content"] for m in plan)  # the second plan starts again from the analysis


def test_only_the_turns_of_write_debug_and_ground_reason_up_to_a_limit(folder):
    llm = FakeLLM([BROKEN, WRONG, RIGHT])
    Agent(folder, llm).solve()
    limits = dict(llm.limits)
    assert limits["WRITE"] == limits["DIAGNOSE"] == 8192 and limits["ANALYZE"] == limits["PLAN"] == 0
    assert set(loop.LIMITED) == {"WRITE", "DIAGNOSE"}


def test_an_empty_answer_is_asked_again_at_once_without_reasoning(folder):
    class Empty(FakeLLM):
        """Its first answer in WRITE is empty (all reasoning), unless it may not reason."""
        def chat(self, messages, think=None, schema=None, most=0, until=None):
            if schema and "Write the code now" in messages[-1]["content"] and think != "false" and not self.__dict__.get("emptied"):
                self.emptied, self.calls = True, self.calls + 1
                self.turn_thinks.append(think)
                return {"role": "assistant", "content": "", "thinking": "the reach of the start, then along the edges"}
            return super().chat(messages, think, schema, most, until)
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


def test_a_reasoning_stopped_by_the_limit_is_not_said_finished(folder):
    class Stopped(FakeLLM):
        """Its first turn in WRITE is stopped by THINK_LIMIT."""
        def chat(self, messages, think=None, schema=None, most=0, until=None):
            self.cut = bool(schema and "Write the code now" in messages[-1]["content"] and think != "false" and not self.__dict__.get("stopped"))
            if self.cut:
                self.stopped, self.calls = True, self.calls + 1
                return {"role": "assistant", "content": "", "thinking": "the reach of the start"}
            return super().chat(messages, think, schema, most, until)
    llm = Stopped()
    assert Agent(folder, llm).solve() == 1 and folder.run(1)["status"] == "correct"
    asked = next(q for q in llm.asked if "the reach of the start" in q)
    assert asked.startswith("Your reasoning was stopped here") and "You reasoned as follows" not in asked and "{" not in asked


def test_the_statistics_of_a_run_are_told_only_when_an_instance_is_slow(folder):
    folder.add_encoding(WRONG, {"phase": "direct"})
    run = runner.run_encoding(folder, 1)
    agent = Agent(folder, FakeLLM())
    fast = agent.subject("direct", "DIAGNOSE")
    assert "- i1: SAT\n" in fast and "ground rules" not in fast and "statistics" not in fast and "{run" not in fast
    run["instances"]["i1"]["errors"] = ["the solving takes more than 120 s and is stopped"]
    folder.save_run(1, run)
    slow = agent.subject("direct", "DIAGNOSE")
    assert "ground rules" in slow and "The statistics of the run" in slow


def test_the_notes_are_written_and_never_read_again(folder):
    agent = Agent(folder, FakeLLM())
    for path in ("notes/input.md", "notes/deep/a.md", "notes.md"):  # any name in notes/
        assert loop.read(call("echo", "ANALYZE", path=path, text="a zebra")["content"], loop.PLAIN_TOOLS) is not None
        assert agent.tool("echo", {"path": path, "text": "a zebra"}) == f"written {path} (7 characters); it cannot be read again"
        assert agent.tool("cat", {"path": path}).startswith("there is no file")
        assert agent.tool("grep", {"pattern": "zebra", "path": path}).startswith("there is no file")
        assert agent.tool("clingo", {"code": "", "path": path, "instance": ""}).startswith("there is no file")
        assert (folder.path / path).read_text() == "a zebra"  # it stays in the folder, for who reads the run
    folder.write("notes/direct.md", "the zebra plan")
    assert agent.tool("grep", {"pattern": "zebra"}) == "no match"
    assert agent.tool("grep", {"pattern": "zebra", "path": "notes"}).startswith("there is no file")
    assert not [f for f in agent.files() if f.startswith("notes")] and "notes" not in folder.listing()


def test_a_file_read_in_the_conversation_is_out_of_reach(folder):
    llm = FakeLLM()
    agent = Agent(folder, llm)
    agent.solve()
    paths = [{o["properties"]["tool"]["const"]: o["properties"].get("path", {}).get("enum") for o in s["anyOf"]} for s in llm.schemas]
    assert "problem.md" in paths[0]["cat"] and "instances/i1.lp" in paths[0]["cat"]  # ANALYZE, before it reads
    assert "problem.md" not in paths[1]["cat"] and "instances/i1.lp" in paths[1]["cat"]  # PLAN: problem.md is above
    assert "problem.md" not in paths[2]["cat"] and "notes/direct.md" not in paths[2]["cat"]  # WRITE: both are above
    assert "instances/i1.lp" in paths[2]["cat"]  # the instances are there for who needs them
    assert "notes/direct.md" not in paths[2]["grep"] and "problem.md" in paths[2]["grep"]  # grep: all but the plan
    given = [{"role": "user", "content": Agent(folder, FakeLLM()).told("direct", "WRITE", "S")}]
    assert loop.read_in(given) == {"problem.md": 1} and FACTS not in given[0]["content"]
    assert {"", "instances", "problem.md", "instances/i1.lp"} <= set(paths[2]["grep"])  # grep reaches every other file
    assert loop.read_in([call("cat", "PLAN", path="./problem.md"), {"role": "user", "content": "x"}]) == {"problem.md": 1}
    opening = saved(folder, 1)[1]["content"]
    assert opening.index(loop.PROBLEM + PROBLEM) < opening.index("Your plan (saved in") < opening.index("This step writes the encoding")


def test_the_name_of_a_file_given_as_the_code_runs_the_file(folder):
    agent = Agent(folder, FakeLLM())
    folder.write("solve.lp", RIGHT)
    for args in ({"code": "solve.lp", "path": "solve.lp"}, {"code": "./solve.lp", "path": ""}, {"code": "", "path": "solve.lp"}):
        assert "status: SAT" in agent.tool("clingo", args | {"instance": "i1"})
    assert "status: ERROR" in agent.tool("clingo", {"code": "other.lp", "path": "", "instance": "i1"})
    said = [call("clingo", "WRITE", code="solve.lp", path="solve.lp", instance="i1"), {"role": "user", "content": "status: SAT"}]
    assert "the program: 2 rules of its own" in agent.clingo_runs(said, None)  # those of the file, in the history too


def test_the_history_of_the_code_steps_keeps_their_runs_of_clingo(folder):
    llm = FakeLLM(codes=[BROKEN, RIGHT])
    llm.on = "i1"
    assert Agent(folder, llm).solve() == 2
    history = [m["content"] for m in saved(folder, 2) if m["role"] == "user"]
    runs = next(h for h in history if "Your runs of clingo in this step" in h)
    assert "1. on i1: ERROR" in runs  # WRITE: no encoding before it
    assert loop.program_text(RIGHT, WRONG, "encodings/encoding_1.lp") == (
        "encodings/encoding_1.lp as it is; and 1 rules of its own: reach(Y) :- reach(X); edge(X,Y).")
    assert loop.program_text("reach(a).", RIGHT, "e.lp") == "none of the rules of e.lp; and 1 rules of its own: reach(a)."
    assert loop.program_text(RIGHT + "\n:- reach(c).", RIGHT + "\n:- reach(c).\n:- reach(d), edge(d,_).", "e.lp") == (
        "e.lp without: the constraints on {edge, reach}")  # by what they are, not by their lines
    assert loop.program_text(WRONG, RIGHT, "e.lp") == "e.lp without: the rules of reach (1 of 2)"
    assert loop.program_text(":- reach(c).", RIGHT + "\n:- reach(c).\n:- reach(d).", "e.lp") == (
        "from e.lp only: the constraints on {reach (1 of 2)}")
    assert loop.outcome_text("status: ERROR seconds: {}, ground rules: 0 error: line 2: error: syntax error") == "ERROR: line 2: error: syntax error"


def test_after_a_worse_change_the_next_step_works_on_the_best_encoding(folder):
    (folder.path / "instances" / "i2.lp").write_text("start(a).")
    (folder.path / "instances" / "i2.expected").write_text("reach(a)")
    worse = "reach(X) :- edge(X,_)."  # wrong on both instances; WRONG is right on i2
    assert Agent(folder, FakeLLM(codes=[WRONG, worse, RIGHT])).solve() == 3
    assert [runner.right(folder.run(k)) for k in (1, 2, 3)] == [1, 0, 2]
    assert [folder.encoding_info(k)["state"] for k in (1, 2, 3)] == ["WRITE"] * 3
    debug = task_of(looks(folder)[1])  # the step after the worse change
    assert "Encoding 2, your last change, was right on fewer instances than encoding 1" in debug
    assert "Your last encoding, encodings/encoding_1.lp, runs but gives wrong results" in debug
    assert any("encoding 2 is right on fewer instances than encoding 1" in e["text"] for e in events(folder, "decision"))
    assert folder.kept() == 3


def timed(k, **seconds):
    """The run of encoding k: on each instance the seconds of its solving when it is right, None when it is wrong."""
    return {"encoding": k, "status": "wrong", "error": "", "by_origin": {}, "instances": {
        n: {"status": "SAT", "errors": [] if t is not None else ["wrong"], "ground_s": 0.5, "solve_s": t, "rules": 1} for n, t in seconds.items()}}


def test_with_as_many_right_instances_the_newer_encoding_is_kept_unless_clearly_slower(folder):
    agent = Agent(folder, FakeLLM())
    runs = [(timed(1, a=2, b=None), 1), (timed(2, a=5, b=None), 1), (timed(3, a=2, b=None), 3), (timed(4, a=2.9, b=None), 4),
            (timed(5, a=9, b=9), 5), (timed(6, a=1, b=None), 5), (timed(7, a=9, b=15), 7)]
    for k, (run, kept) in enumerate(runs, start=1):  # more right instances come first
        folder.add_encoding(WRONG, {"phase": "direct", "state": "WRITE"})
        folder.save_run(k, run)
        agent.keep_best(k, run)
        assert folder.kept() == kept
        if k == 2:
            assert agent.last_fields("direct")["no_better"] == "right on as many instances but slower than"
    said = [e["text"] for e in events(folder, "decision")]
    assert "encoding 2 is right on as many instances but slower than encoding 1: the next step works on encoding 1" in said


def test_a_round_that_stops_ends_with_the_fastest_of_the_best(folder):
    agent = Agent(folder, FakeLLM())
    runs = [timed(1, a=0.3, b=None), timed(2, a=0.2, b=1), timed(3, a=0.1, b=1), timed(4, a=0.4, b=1), timed(5, a=0.01, b=None)]
    for k, run in enumerate(runs, start=1):
        folder.add_encoding(WRONG, {"phase": "direct", "state": "WRITE"})
        folder.save_run(k, run)
        agent.keep_best(k, run)
    assert folder.kept() == 4  # the steps go on from the newest
    agent.keep_fastest()
    assert folder.kept() == 3 and "the round ends with encoding 3" in events(folder, "decision")[-1]["text"]


def test_the_fastest_is_not_looked_for_when_no_instance_is_right(folder, one_attempt):
    assert Agent(folder, FakeLLM([WRONG])).solve() == 1 and folder.kept() == 1
    assert not any("the round ends with" in e["text"] for e in events(folder, "decision"))


def test_some_hundredths_of_a_second_do_not_make_an_encoding_slower():
    def run(ground, solve):
        return {"instances": {"a": {"errors": [], "ground_s": ground, "solve_s": solve}}}
    assert not runner.slower(run(0.01, 0.4), run(0.01, 0.01))  # many times, not a second
    assert not runner.slower(run(1, 11), run(1, 9)) and runner.slower(run(1, 1.1), run(0.5, 0.5))


def test_a_program_with_the_facts_of_an_instance_is_not_an_encoding(folder, monkeypatch):
    monkeypatch.setattr(loop, "output_asked", lambda problem: {"reach/1": "reach(X)"})
    agent = Agent(folder, FakeLLM())
    assert "checked" not in agent.tool_clingo(RIGHT + "\nedge(a,b).", instance="i1") and not agent.trials and not agent.ready
    agent.tool_clingo(RIGHT + "\nstep(1..3).", instance="i1")  # facts of its own
    assert agent.ready


def test_encodings_with_no_right_instance_are_not_compared_by_their_seconds(folder):
    agent = Agent(folder, FakeLLM())
    for k in (1, 2):
        folder.add_encoding(WRONG, {"phase": "direct", "state": "WRITE"})
        folder.save_run(k, run := timed(k, a=None))
        agent.keep_best(k, run)
        assert folder.kept() == k


def test_an_error_shows_its_rule_in_place_of_the_number_of_the_line():
    code = "a(1).\nb(X) :- a(X),  % a comment\n   Y = 1 + #count{ Z : a(Z) }.\nc(1)."
    assert on_code("line 3: error: syntax error, unexpected #count", code) == \
        "error: syntax error, unexpected #count\n    b(X) :- a(X),\n       Y = 1 + #count{ Z : a(Z) }."
    assert on_code("line 1: error: one\nline 1: note: two\nline 4: error: three", code) == "error: one\nnote: two\n    a(1).\nerror: three\n    c(1)."


# ---------------------------------------------------------------- the runs of clingo as answers


class Trying(FakeLLM):
    """Runs a program with clingo in WRITE, then answers another."""

    def __init__(self, tried, answered):
        super().__init__([answered])
        self.tried = tried

    def agent(self, messages, fields):
        if "This is the step" not in messages[-1]["content"] and not any(json.loads(m["content"]).get("tool") == "clingo" for m in messages if m["role"] == "assistant"):
            return call("clingo", current(messages), code=self.tried, instance="i1")
        return super().agent(messages, fields) if "This is the step" in messages[-1]["content"] else answer(strategy="a try", code=self.codes[0])


def second_instance(folder):
    (folder.path / "instances" / "i2.lp").write_text("start(a). edge(a,b). edge(b,a). edge(b,e).")
    (folder.path / "instances" / "i2.expected").write_text("reach(a) reach(b)")  # no program below gives it


def test_a_program_right_on_an_instance_ends_the_step_and_runs_on_all(folder, one_attempt):
    second_instance(folder)
    llm = Trying(RIGHT, WRONG)  # its answer is never asked
    assert Agent(folder, llm).solve() == 1 and folder.encoding(1).strip() == RIGHT and runner.right(folder.run(1)) == 1
    assert any("it is run on all of them" in e["text"] for e in events(folder, "decision")) and len(folder.failures()) == 1


def test_a_whole_program_too_slow_ends_the_step_and_a_piece_does_not(folder, monkeypatch):
    monkeypatch.setattr(loop, "TOOL_GROUND", 1)
    monkeypatch.setattr(loop, "output_asked", lambda problem: {"reach/1": "reach(X)"})
    agent = Agent(folder, FakeLLM())
    slow = "\nn(1..3000).\nbig(X,Y,Z) :- n(X), n(Y), n(Z).\n"
    agent.tool_clingo("p(1)." + slow, instance="i1")
    assert not agent.ready
    agent.tool_clingo(RIGHT + slow, instance="i1")
    assert agent.ready == (RIGHT + slow).strip()


class Looking(FakeLLM):
    """DIAGNOSE runs clingo as long as it may."""

    def agent(self, messages, fields):
        if "cause" in fields and len(results(messages, "clingo")) < 20 and "limit of tool calls" not in messages[-1]["content"]:
            return call("clingo", "DIAGNOSE", code="p(1).", instance="")
        return super().agent(messages, fields)


def test_a_diagnosis_has_a_few_runs_of_clingo(folder):
    assert Agent(folder, Looking([WRONG, RIGHT])).solve() == 2
    assert len(results(looks(folder)[0], "clingo")) == loop.LOOK_RUNS == 6


class Drafting(FakeLLM):
    """Its first turn in WRITE drafts a rule in its reasoning, and is stopped when until says so."""

    def chat(self, messages, think=None, schema=None, most=0, until=None):
        self.cut = False
        if until and not self.__dict__.get("drafted"):
            self.drafted = True
            assert not until("From the start, along the edges.\n") and not until("reach(X) :- start(X).")  # words; a line not ended
            self.cut = bool(until("From the start.\nreach(X) :- start(X).\n"))
            return {"role": "assistant", "content": "", "thinking": "From the start.\nreach(X) :- start(X)."}
        return super().chat(messages, think, schema, most, until)


def test_a_reasoning_that_writes_code_is_stopped_and_clingo_is_asked(folder):
    llm = Drafting()
    assert Agent(folder, llm).solve() == 1
    k = next(i for i, q in enumerate(llm.asked) if q.startswith("Your reasoning was stopped here because it began to write code"))
    assert "reach(X) :- start(X)." in llm.asked[k] and llm.turn_thinks[k] == "false"
    assert [o["properties"]["tool"]["const"] for o in llm.schemas[k]["anyOf"]] == ["clingo"]  # nothing else can be answered
    assert any("the reasoning began to write code" in e["text"] for e in events(folder, "step"))
    assert not any("an empty answer" in e["text"] for e in events(folder, "error"))
    assert not any("Your reasoning was stopped" in m["content"] for m in saved(folder, 1) if m["role"] == "user")


def test_a_rule_drafted_again_does_not_stop_the_reasoning_again(folder):
    seen = []

    class Again(FakeLLM):
        def chat(self, messages, think=None, schema=None, most=0, until=None):
            if until:
                seen.append(bool(until("reach(X) :- start(X), true.\n")))
                if len(seen) == 1:
                    self.cut = True
                    return {"role": "assistant", "content": "", "thinking": "reach(X) :- start(X), true."}
            self.cut = False
            return super().chat(messages, think, schema, most, until)
    assert Agent(folder, Again()).solve() == 1 and seen[0] and len(seen) > 1 and not any(seen[1:])


def test_only_new_rules_are_drafts():
    shown = squeezed(json.dumps({"code": 'reach(X) :- start(X).\nname("a b") :- reach(a).'}))
    for text in ("reach(X):-start(X).", 'name("a b") :- reach(a).', "The rule `p(X) :- q(X).` is wrong.", "p(X) :- ...", "p(1). p(2).",
                 "Where x_{i+1} = {a, b} and c.", "The size is 3.", "p(a) is true: q follows."):
        assert not drafted(f"Words.\n{text}\n", shown), text
    for text in ("p(X) :- q(X).", ":- p(X), q(X).", "1. `p(X) :- q(X).` - a new one", "{ p(X) : q(X) } = 1.", "1 { p(X) : q(X) } 1 :- r.",
                 "#minimize { X : p(X) }.", "    p(X) :-  q(X),", ":~ p(X). [X]"):
        assert drafted(f"Words.\n{text}\nMore.\n", shown), text


class Insisting(FakeLLM):
    """In its first step it runs one program after another with clingo, and never answers."""

    def __init__(self, programs):
        super().__init__([RIGHT])
        self.programs = list(programs)

    def agent(self, messages, fields):
        if self.programs and "This is the step" not in messages[-1]["content"]:
            return call("clingo", current(messages), code=self.programs.pop(0), instance="i1")
        return super().agent(messages, fields)


def test_after_some_programs_no_better_the_best_one_is_the_answer(folder, monkeypatch):
    monkeypatch.setattr(loop, "TRIES", 3)
    second_instance(folder)
    (folder.path / "instances" / "i2.expected").write_text("reach(a) reach(b) reach(e)")
    monkeypatch.setattr(loop, "output_asked", lambda problem: {"reach/1": "reach(X)"})
    llm = Insisting(["p(1).", BROKEN] + [WRONG + f"\n% {i}" for i in range(3)])
    assert Agent(folder, llm).solve() == 2 and folder.encoding(1).strip().endswith("% 2")  # as good as the others: the last
    assert any("3 programs in a row did no better" in e["text"] for e in events(folder, "decision"))
    assert len(folder.failures()) == 1 and not llm.programs  # a piece and one that does not run are not counted
    assert folder.kept() == 2


def test_a_program_that_does_better_starts_the_count_again(folder):
    second_instance(folder)
    agent = Agent(folder, FakeLLM())
    agent.tool_clingo(WRONG, instance="i1")
    agent.tool_clingo(WRONG, instance="i2")  # the same program: one
    assert len(agent.useless) == 1
    agent.tool_clingo(RIGHT, instance="i1")
    assert not agent.useless
    agent.tool_clingo(RIGHT + "\n% as good", instance="i1")
    assert not agent.useless  # right, if not better


@pytest.mark.parametrize("given", ["reach(a). reach(b). reach(c).", RIGHT + " :- not reach(a). :- not reach(b). :- not reach(c)."])
def test_a_test_on_the_known_solution_is_not_an_encoding(folder, monkeypatch, given):
    monkeypatch.setattr(loop, "output_asked", lambda problem: {"reach/1": "reach(X)"})
    agent = Agent(folder, FakeLLM())
    result = agent.tool_clingo(given, instance="i1")
    assert "status: SAT" in result and "checked" not in result
    assert not agent.trials and not agent.ready and not agent.useless
    assert "it is right" in agent.tool_clingo(RIGHT, instance="i1") and agent.ready


def test_the_check_of_a_run_of_clingo(folder, monkeypatch):
    agent = Agent(folder, FakeLLM())
    assert "it is right; this program is right on i1, all the instances: answer now" in agent.tool_clingo(RIGHT, instance="i1.lp")
    assert "checked as an answer, it is wrong: the expected output is not an answer set" in agent.tool_clingo(WRONG, instance="i1")
    assert "checked" not in agent.tool_clingo(RIGHT + FACTS)  # no instance: an experiment
    assert "checked" not in agent.tool_clingo(BROKEN, instance="i1") and len(agent.trials) == 2
    monkeypatch.setattr(loop, "TRIALS", False)
    assert "checked" not in agent.tool_clingo(RIGHT, instance="i1")


def test_without_a_plan_the_code_starts_from_the_problem(folder, monkeypatch):
    monkeypatch.setattr(loop, "PLANNING", False)
    llm = FakeLLM()
    assert Agent(folder, llm).solve() == 1 and folder.run(1)["status"] == "correct"
    assert [e["text"] for e in events(folder, "state")] == ["direct: WRITE", "direct: DONE"]
    assert "Given edge(X,Y) and start(S)" in llm.asked[0] and "Your plan" not in llm.asked[0]


def test_the_hints_of_the_parsed_code_can_be_off(folder, monkeypatch):
    folder.add_encoding(RIGHT + "\n:- reach(c).", {"phase": "direct"})
    assert runner.run_encoding(folder, 1).get("unsat")
    monkeypatch.setattr(runner, "HINTS", False)
    run = runner.run_encoding(folder, 1)
    assert run["status"] == "wrong" and not run.get("unsat") and not any(i.get("heaviest") for i in run["instances"].values())


def test_the_model_alone_answers_once(folder):
    import baseline

    class Alone(FakeLLM):
        def agent(self, messages, fields):
            assert PROBLEM in messages[1]["content"] and FACTS in messages[1]["content"] and EXPECTED in messages[1]["content"]
            return answer(strategy="reach", code=RIGHT)
    llm = Alone()
    assert baseline.solve(folder, llm) == 1 and llm.calls == 1 and folder.run(folder.kept())["status"] == "correct"


# ---------------------------------------------------------------- a run of clingo that goes on while the model has the word

SLOW = "{ in(P,H) : H = 1..11 } = 1 :- P = 1..12.\n:- in(P,H), in(Q,H), P < Q.\nreach(X) :- start(X)."  # pigeons: minutes of solving


@pytest.fixture
def looking(monkeypatch):
    monkeypatch.setattr(loop, "CLINGO_LOOK", 1.5)
    monkeypatch.setattr(loop, "CLINGO_WAIT", 1)


def test_a_long_run_of_clingo_can_be_waited_for_and_stopped(folder, looking):
    agent = Agent(folder, FakeLLM())
    said = agent.tool_clingo(SLOW, instance="i1")
    assert said.startswith("clingo is still running on i1: the grounding ended in") and "- wait:" in said and "- stop:" in said
    child = agent.running[0].child
    assert agent.tool_wait("pigeons").startswith("clingo is still running on i1")
    assert "status: STOPPED (the grounding ended in" in agent.tool_stop("too hard") and agent.running is None and not child.is_alive()


def test_the_result_of_a_run_that_ended_meanwhile_comes_with_the_next_tool(folder, looking, monkeypatch):
    agent = Agent(folder, FakeLLM())
    monkeypatch.setattr(loop, "TOOL_SOLVE", 3)
    agent.tool_clingo(SLOW, instance="i1")
    agent.running[0].wait(30)
    said = agent.execute(loop.Cat(tool="cat", path="problem.md", next_step="WRITE"), agent.llm)
    assert "Given edge" in said and "The run of clingo on i1 ended.\nstatus: UNKNOWN" in said and agent.running is None


def test_a_run_that_ended_at_the_limits_gives_its_result_to_the_next_run_and_to_stop(folder, looking, monkeypatch):
    agent = Agent(folder, FakeLLM())
    monkeypatch.setattr(loop, "TOOL_SOLVE", 3)
    slow = SLOW + "\n#show reach/1."
    for then in (lambda: agent.tool_clingo("a.", instance="i1"), lambda: agent.tool_stop("too hard")):
        assert agent.tool_clingo(slow, instance="i1").startswith("clingo is still running on i1")
        agent.running[0].wait(30)
        said = then()
        assert said.startswith("The run of clingo on i1 ended.\nstatus: UNKNOWN") and "STOPPED" not in said and agent.running is None
    assert not (folder.path / "history.jsonl").exists()  # nothing was stopped
    agent.ready = ""
    agent.tool_clingo(slow, instance="i1")
    agent.running[0].wait(30)
    agent.tool_clingo("a.", instance="i1")
    assert agent.ready == ""  # the model went on to another program: the slow one does not end the step


def test_another_run_or_the_end_of_the_step_stops_a_run(folder, looking):
    class Impatient(FakeLLM):
        def agent(self, messages, fields):
            last = messages[-1]["content"]
            if "This is the step" in last:
                return super().agent(messages, fields)
            if "clingo is still running" in last:
                self.offered = [o["properties"]["tool"].get("const") for o in self.schemas[-1]["anyOf"]]
                return call("wait", "WRITE", comment="it may end") if last.count("still running") and not getattr(self, "waited", 0) and not setattr(self, "waited", 1) else answer(strategy="a try", code=RIGHT)
            self.first = [o["properties"]["tool"].get("const") for o in self.schemas[-1]["anyOf"]]
            return call("clingo", "WRITE", code=SLOW, instance="i1")
    llm = Impatient()
    agent = Agent(folder, llm)
    assert agent.solve() == 1 and folder.run(1)["status"] == "correct" and agent.running is None
    assert {"wait", "stop"} <= set(llm.offered) and "wait" not in llm.first
    assert any("clingo stopped on i1" in e["text"] for e in events(folder, "step"))
    agent.tool_clingo(SLOW, instance="i1")
    said = agent.tool_clingo(RIGHT, instance="i1")
    assert said.startswith("The run of clingo on i1 was stopped.\nstatus: STOPPED") and "status: SAT" in said


def test_the_history_says_the_outcome_of_a_run_that_was_watched(folder, looking):
    agent = Agent(folder, FakeLLM())
    messages = [call("clingo", "WRITE", code=SLOW, instance="i1"), {"role": "user", "content": agent.tool_clingo(SLOW, instance="i1")},
                call("stop", "WRITE", comment="too hard"), {"role": "user", "content": agent.tool_stop("")}]
    assert "1. on i1: STOPPED; the program: 3 rules of its own" in agent.clingo_runs(messages, None)
