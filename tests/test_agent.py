"""The agent of tigerASP (branch ast) on a small problem (reachability), with a fake LLM that answers each step as
scripted: one JSON object per message, a tool call or the answer, each with its next_step. The code is answered as
blocks of rules in JSON, one block for each requirement of the plan."""

import json
import re

import pytest

import agent as loop
from agent import ASP_TOOLS, READ_TOOLS, Agent, Rules, schema_of
from core import blocks as coded, spec as specs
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
REACH = '__apply_template__("@lib/reachability", (link, edge), (start, start), (reach, reach)).'
SPEC = {"predicates": [{"name": "edge", "arguments": ["Node", "Node"], "role": "input", "meaning": "there is an edge from the Node to the Node", "defined_by": []},
                       {"name": "start", "arguments": ["Node"], "role": "input", "meaning": "the Node is the start", "defined_by": []},
                       {"name": "reach", "arguments": ["Node"], "role": "output", "meaning": "the Node is reached", "defined_by": ["R1"]}],
        "requirements": [{"id": "R1", "kind": "derived", "text": "reach holds for each start node and for the end of an edge from a node in reach"},
                         {"id": "R2", "kind": "show", "text": "show reach"}],
        "notes": "recursion"}


def rule(type="rule", **parts) -> dict:
    """A rule as the model answers it."""
    return {"type": type, **parts}


BASE = rule(head="reach(X)", body=["start(X)"])
STEP = rule(head="reach(Y)", body=["reach(X)", "edge(X,Y)"])
SHOW = [rule("show", head="reach/1")]
R1_RIGHT, R1_WRONG = [BASE, STEP], [BASE]  # the wrong one misses the edges
R1_UNSAFE = [rule(head="reach(Y)", body=["start(X)"])]
R1_LOOSE = [BASE, rule(head="{ reach(Y) : edge(X,Y) }", body=["reach(X)"])]  # keeps the right answer, and others
RIGHT_BLOCKS = {"R1": [R1_RIGHT], "R2": [SHOW]}
PARTS = {"predicates": [{"name": "next", "arguments": ["Node", "Node"], "role": "aux", "meaning": "the Node follows the Node",
                         "defined_by": ["R1.1"]}],
         "requirements": [{"id": "R1.1", "kind": "derived", "text": "next holds for each edge"},
                          {"id": "R1.2", "kind": "derived", "text": "reach holds for each start node and for a node next to a node in reach"}]}
PART_BLOCKS = {"R1.1": [[rule(head="next(X,Y)", body=["edge(X,Y)"])]],
               "R1.2": [[BASE, rule(head="reach(Y)", body=["reach(X)", "next(X,Y)"])]]}


def said(content: dict) -> dict:
    """An assistant message holding one JSON object."""
    return {"role": "assistant", "content": json.dumps(content)}


def answer(next_step: str = "DONE", **fields) -> dict:
    return said({"tool": "answer", "next_step": next_step, **fields})


def call(tool: str, next_step: str, **args) -> dict:
    return said({"tool": tool, "next_step": next_step, **args})


MARKS = {"This is the step ANALYZE": "ANALYZE", "This is the step PLAN": "PLAN", "This is the step SPLIT": "SPLIT",
         "Write the rules of this requirement": "BLOCK", "Find the block at fault": "DEBUG", "Make its grounding smaller": "GROUND"}


def current(messages: list[dict]) -> str:
    """The step a conversation is in: the last task of a step it got."""
    return next((step for m in reversed(messages) if m["role"] == "user" for mark, step in MARKS.items() if mark in m["content"]), "BLOCK")


def requirement_of(messages: list[dict]) -> str:
    """The requirement a BLOCK conversation writes."""
    return re.findall(r"one requirement of your plan, (R[\d.]+)", "\n".join(m["content"] for m in messages if m["role"] == "user"))[-1]


class FakeLLM:
    """Answers each step as scripted: blocks (requirement -> its answers, in order; the last one again when they are
    over), revisions (the blocks DEBUG and GROUND change, in order), parts (the answer of SPLIT)."""

    model, temperature, seed, tokens, calls, base_url = "fake", 0.0, 0, 0, 0, "http://fake"

    def _headers(self):
        return {}

    tagged, timed, note = LLM.tagged, LLM.timed, LLM.note  # the usage, as the real one (support/stats.py)

    def __init__(self, blocks=None, revisions=(), parts=None):
        self.blocks = {k: list(v) for k, v in (blocks or RIGHT_BLOCKS).items()}
        self.revisions, self.parts = list(revisions), parts or PARTS
        self.asked, self.schemas, self.turn_thinks = [], [], []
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

    def next_block(self, id: str) -> list:
        found = self.blocks.get(id) or [[]]
        return found.pop(0) if len(found) > 1 else found[0]

    def agent(self, messages, fields):
        """ANALYZE reads problem.md and moves to PLAN, which answers the spec; BLOCK runs clingo once, then answers its
        rules; DEBUG and GROUND answer the next revision; SPLIT the parts."""
        last, step = messages[-1]["content"], current(messages)
        if "This is the step ANALYZE" in last:
            return call("cat", "PLAN", path="problem.md")
        if "This is the step PLAN" in last:
            return answer("PLAN", **SPEC)
        if step == "SPLIT":
            return answer("SPLIT", **self.parts)
        start = max((i for i, m in enumerate(messages) if m["role"] == "user" and any(mark in m["content"] for mark in MARKS)), default=0)
        tried = any(m["content"].startswith("Result of clingo") for m in messages[start:] if m["role"] == "user")
        if step == "BLOCK":
            if not tried:
                return call("clingo", "BLOCK", code=RIGHT + "\n#show reach/1.", instance="i1")
            return answer("BLOCK", strategy="a block", rules=self.next_block(requirement_of(messages)))
        if step in ("DEBUG", "GROUND"):
            if not tried:
                return call("clingo", step, path="blocks/program.lp", instance="i1")
            revision = self.revisions.pop(0) if self.revisions else {"R1": R1_RIGHT}
            return answer(strategy="a fix", requirement=next(iter(revision)),
                          blocks=[{"id": id, "rules": rules} for id, rules in revision.items()])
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


def conversation(folder, name):
    """The last saved conversation whose file name ends with name."""
    found = sorted((folder.path / "conversations").glob(f"*_{name}.json"))
    return folder.read(f"conversations/{found[-1].name}")


# ---------------------------------------------------------------- the loop and its steps


def test_a_right_plan_writes_each_block_and_the_encoding_runs(folder):
    llm = FakeLLM()
    assert Agent(folder, llm).solve() == 1
    assert folder.run(1)["status"] == "correct" and not folder.failures()
    assert any("status: SAT" in m for m in llm.asked)  # the clingo tool ran the code on the instance
    assert [e["text"] for e in events(folder, "state")] == ["direct: ANALYZE", "direct: PLAN (the model moved)", "direct: BLOCK (R1)",
                                                            "direct: BLOCK (R2)", "direct: DONE"]
    assert folder.encoding(1) == ("% R1: reach holds for each start node and for the end of an edge from a node in reach\n"
                                  "reach(X) :- start(X).\nreach(Y) :- reach(X), edge(X,Y).\n\n% R2: show reach\n#show reach/1.\n")
    assert folder.encoding_info(1)["state"] == "BLOCK" and folder.read("blocks/blocks.json")["R2"] == [coded.Rule(type="show", head="reach/1").model_dump()]
    words = (folder.path / "blocks" / "program.md").read_text()
    assert "  1. the node X is reached, always." not in words and "  1. the node X is reached, when the node X is the start." in words
    assert "  2. the node Y is reached, when the node X is reached and there is an edge from the node X to the node Y." in words
    tries = folder.read("blocks/R1.json")
    assert len(tries) == 1 and tries[0]["check"]["ok"] and tries[0]["check"]["instances"]["i1"]["forced"] == ["reach/1"]
    plan = (folder.path / "notes" / "direct.md").read_text()  # the spec the model answered, as the later steps read it
    assert plan.startswith("## Predicates\n- edge(Node, Node): input. there is an edge") and "- reach(Node): output, defined by R1. the Node is reached" in plan
    assert "- R2 (show): show reach" in plan and plan.endswith("## Notes\nrecursion")


def test_each_block_finds_the_blocks_before_it_in_program_lp(folder, monkeypatch):
    seen, original = {}, Agent.write_block

    def spy(self, where, requirement):
        seen[requirement.id] = (folder.path / "blocks" / "program.lp").read_text()
        return original(self, where, requirement)

    monkeypatch.setattr(Agent, "write_block", spy)
    Agent(folder, FakeLLM()).solve()
    assert seen["R1"] == "" and seen["R2"].startswith("% R1: reach holds") and "reach(Y) :- reach(X), edge(X,Y)." in seen["R2"]
    assert "#show reach/1." not in seen["R2"]
    assert json.loads((folder.path / "notes" / "spec.json").read_text())["requirements"][0]["id"] == "R1"


def test_every_message_is_a_tool_or_the_answer_with_its_next_step(folder):
    llm = FakeLLM()
    Agent(folder, llm).solve()
    analyze, plan, block = (llm.schemas[k]["anyOf"] for k in (0, 1, 2))
    tools = ["cat", "grep", "echo", "clingo", "search_templates"]
    assert [o["properties"]["tool"]["const"] for o in analyze] == tools[:3]  # ANALYZE: only reads
    assert analyze[0]["properties"]["next_step"]["enum"] == ["ANALYZE", "PLAN"]
    assert plan[-1]["required"] == ["tool", "next_step", "predicates", "requirements", "notes"] and plan[0]["properties"]["next_step"]["enum"] == ["PLAN"]
    assert [o["properties"]["tool"]["const"] for o in block] == tools + ["answer"]
    assert block[-1]["required"] == ["tool", "next_step", "strategy", "rules"]
    rules = block[-1]["properties"]["rules"]["items"]
    assert rules["properties"]["type"]["enum"] == ["rule", "constraint", "weak", "show", "template"]
    assert list(rules["properties"])[:3] == rules["required"] == ["type", "head", "body"]  # the body is never skipped
    assert block[0]["properties"]["next_step"]["enum"] == ["BLOCK", "DONE"]
    system = conversation(folder, "direct_R1")[0]["content"]
    assert '"next_step"' in system and '- cat: Read a whole file' in system and '"path" (optional): a file or folder in it' in system


def test_the_blocks_go_on_from_analyze_and_plan_in_one_shared_history(folder):
    llm = FakeLLM()
    Agent(folder, llm).solve()
    first, second = conversation(folder, "direct_R1"), conversation(folder, "direct_R2")
    planning = conversation(folder, "direct_plan_1")
    assert first[:len(planning)] == planning and any("Result of cat" in m["content"] for m in planning)  # what ANALYZE read is there
    task = first[len(planning)]["content"]
    assert "one requirement of your plan, R1 (derived)" in task and "It is the first block" in task and "Your plan (saved in" in task
    assert "It must define reach/1" in task and "Writing a block, step by step" in task and '"head": "1 { assign(T,H) : hour(H) } 1"' in task
    shared = second[:len(planning) + 2]  # the history, then the requirement R1 with the plan, and its answer
    assert shared[:len(planning)] == planning and shared[-2]["content"].startswith("This step writes the block of one requirement of your plan, R1")
    assert "Your plan (saved in" in shared[-2]["content"] and "The files of the problem folder" not in shared[-2]["content"]
    assert '"tool": "answer"' in shared[-1]["content"] and not any("Result of clingo" in m["content"] for m in shared)  # no tool calls of R1
    task = second[len(planning) + 2]["content"]
    assert "The blocks before it (blocks/program.lp holds them)" in task and "reach(Y) :- reach(X), edge(X,Y)." in task
    assert "the node Y is reached, when the node X is reached" in task and "what the blocks before it define (reach/1)" in task
    assert "It must define nothing the plan declares" in task and "Your plan (saved in" not in task
    block = [sc for sc in llm.schemas if sc["anyOf"][0]["properties"]["next_step"]["enum"][0] == "BLOCK"]
    cat = next(o for o in block[0]["anyOf"] if o["properties"]["tool"].get("const") == "cat")
    assert "problem.md" not in cat["properties"]["path"]["enum"] and "instances/i1.lp" in cat["properties"]["path"]["enum"]


def test_a_block_with_issues_is_told_them_in_its_conversation(folder):
    assert Agent(folder, FakeLLM(blocks={"R1": [R1_UNSAFE, R1_RIGHT], "R2": [SHOW]})).solve() == 1
    messages = conversation(folder, "direct_R1")
    issues = next(m["content"] for m in messages if m["role"] == "user" and "found these issues" in m["content"])
    assert "rule 1 (rule, reach(Y) :- start(X).): clingo says: error: unsafe variables" in issues
    tries = folder.read("blocks/R1.json")
    assert [bool(t["issues"]) for t in tries] == [True, False] and tries[0]["check"] is None  # not run with issues
    assert not folder.failures() and folder.encodings() == [1]


def test_a_block_whose_issues_remain_is_not_split_and_the_run_judges_it(folder, monkeypatch):
    monkeypatch.setattr(loop, "ERROR_FIXES", 1)
    assert Agent(folder, FakeLLM(blocks={"R1": [R1_UNSAFE], "R2": [SHOW]}, revisions=[{"R1": R1_RIGHT}])).solve() == 2
    assert len(folder.read("blocks/R1.json")) == 2 and not events(folder, "split")
    assert any("block R1 still has issues: kept as it is, the run of the encoding judges it" in e["text"] for e in events(folder, "block"))
    assert folder.run(1)["status"] == "error" and folder.encoding_info(2)["state"] == "DEBUG" and folder.run(2)["status"] == "correct"


def test_a_block_that_fails_its_check_is_fixed_in_its_conversation(folder):
    assert Agent(folder, FakeLLM(blocks={"R1": [R1_WRONG, R1_RIGHT], "R2": [SHOW]})).solve() == 1
    messages = conversation(folder, "direct_R1")
    failed = next(m["content"] for m in messages if m["role"] == "user" and "they fail" in m["content"])
    assert "The framework ran the blocks up to R1 on the instances" in failed
    assert "there is no answer set with the output the instance must give (reach/1)" in failed
    assert "R1: reach holds for each start node" in failed and "1. the node X is reached, when the node X is the start." in failed
    assert [t["check"]["ok"] for t in folder.read("blocks/R1.json")] == [False, True]
    assert not folder.failures()  # a block that fails its check is not an attempt


def test_a_block_that_keeps_failing_is_split_and_its_parts_are_written(folder, monkeypatch):
    monkeypatch.setattr(loop, "BLOCK_TRIES", 2)
    llm = FakeLLM(blocks={"R1": [R1_WRONG], "R2": [SHOW]} | PART_BLOCKS)
    agent = Agent(folder, llm)
    assert agent.solve() == 1 and folder.run(1)["status"] == "correct"
    assert len(folder.read("blocks/R1.json")) == 2 and "R1" not in folder.read("blocks/blocks.json")
    states = [e["text"] for e in events(folder, "state")]
    assert states[2:] == ["direct: BLOCK (R1)", "direct: SPLIT (R1)", "direct: BLOCK (R1.1)", "direct: BLOCK (R1.2)", "direct: BLOCK (R2)", "direct: DONE"]
    spec = json.loads((folder.path / "notes" / "spec.json").read_text())
    assert [r["id"] for r in spec["requirements"]] == ["R1.1", "R1.2", "R2"] and spec["split"]["R1"]["into"] == ["R1.1", "R1.2"]
    assert next(p for p in spec["predicates"] if p["name"] == "reach")["defined_by"] == ["R1.2"]
    assert "- (R1, split into R1.1, R1.2: reach holds for each start node" in agent.plan("direct")
    split = conversation(folder, "direct_split_R1")
    assert split[:len(agent.planning["direct"])] == agent.planning["direct"]  # from the analysis and the plan, nothing read again
    task = split[len(agent.planning["direct"])]["content"]
    assert "The block of requirement R1 of your plan cannot be written right" in task and "This is the step SPLIT" in task
    assert "- instance i1: there is no answer set with the output the instance must give (reach/1)" in task
    assert folder.encoding(1).startswith("% R1.1: next holds for each edge\nnext(X,Y) :- edge(X,Y).\n\n% R1.2:")


def test_a_wrong_encoding_goes_to_debug_which_changes_its_blocks(folder):
    llm = FakeLLM(blocks={"R1": [R1_LOOSE], "R2": [SHOW]}, revisions=[{"R1": R1_RIGHT}])
    agent = Agent(folder, llm)
    assert agent.solve() == 2
    step = agent.blocks_history["direct"][-2:]  # the history keeps the run DEBUG fixed and its answer, for the next step
    assert step[0]["content"].startswith("Step DEBUG on encoding 1, which ran: wrong") and '"blocks"' in step[1]["content"]
    assert folder.read("blocks/R1.json")[0]["check"]["ok"]  # the loose block keeps the right answer: its check passes
    assert folder.run(1)["status"] == "wrong" and [f["id"] for f in folder.failures("direct")] == ["F1"]
    info = folder.encoding_info(2)
    assert info["state"] == "DEBUG" and info["requirement"] == "R1" and folder.run(2)["status"] == "correct" and folder.kept() == 2
    debug = folder.read(info["conversation"])
    planning = conversation(folder, "direct_plan_1")
    asked = next(i for i, m in enumerate(debug) if "This step fixes the encoding of the problem" in m["content"])
    assert debug[:len(planning)] == planning  # it goes on from the analysis and the plan, then each block: nothing read again
    assert [m["content"].split(",")[0] for m in debug[len(planning):asked] if m["role"] == "user"] == [
        "This step writes the block of one requirement of your plan", "This step writes the block of one requirement of your plan"]
    debugging = [sc for sc in llm.schemas if sc["anyOf"][0]["properties"]["next_step"]["enum"][0] == "DEBUG"]
    cat = next(o for o in debugging[0]["anyOf"] if o["properties"]["tool"].get("const") == "cat")
    assert "problem.md" not in cat["properties"]["path"]["enum"]
    task = debug[asked]["content"]
    assert "This step fixes the encoding of the problem" in task and "{ reach(Y) : edge(X,Y) } :- reach(X)." in task
    assert "choose any number of: the node Y is reached, for each case where there is an edge from the node X to the node Y" in task
    assert "runs but gives wrong results" in task and "Finding why an encoding is wrong" in task and '"blocks": only the blocks you change' in task
    assert '- "requirement": the requirement of your plan' in task
    assert any(m["content"].startswith("Result of clingo") and "status: SAT" in m["content"] for m in debug if m["role"] == "user")


def test_the_issues_of_a_changed_block_go_back_and_a_block_still_wrong_is_not_changed(folder, monkeypatch):
    monkeypatch.setattr(loop, "ERROR_FIXES", 1)
    llm = FakeLLM(blocks={"R1": [R1_LOOSE], "R2": [SHOW]}, revisions=[{"R1": R1_UNSAFE}, {"R1": R1_UNSAFE}, {"R1": R1_RIGHT}])
    assert Agent(folder, llm).solve() == 3
    first = folder.read(folder.encoding_info(2)["conversation"])
    assert sum("found these issues" in m["content"] for m in first if m["role"] == "user") == 1
    assert folder.encoding(2) == folder.encoding(1)  # the block still had issues: not changed
    assert any("still have issues: not changed" in e["text"] for e in events(folder, "error"))
    assert folder.run(3)["status"] == "correct"


def test_a_requirement_debug_names_twice_without_fixing_it_is_split(folder):
    llm = FakeLLM(blocks={"R1": [R1_LOOSE], "R2": [SHOW]} | PART_BLOCKS, revisions=[{"R1": R1_LOOSE}, {"R1": R1_LOOSE}])
    assert Agent(folder, llm).solve() == 4
    assert folder.run(1)["blame"]["requirements"] == []  # assembled by BLOCK: nothing points anywhere yet
    assert folder.run(2)["blame"] == {"requirements": ["R1"], "how": "named", "evidence": []}
    assert [folder.encoding_info(k)["state"] for k in (1, 2, 3, 4)] == ["BLOCK", "DEBUG", "DEBUG", "BLOCK"]
    assert folder.run(4)["status"] == "correct" and "% R1.2:" in folder.encoding(4)
    task = next(m["content"] for m in conversation(folder, "direct_split_R1") if m["role"] == "user" and "cannot be written right" in m["content"])
    assert "- encoding 3 is wrong, and the evidence points to R1 (named)" in task


def test_a_new_block_of_debug_is_a_new_requirement_before_the_show(folder):
    agent = Agent(folder, FakeLLM())
    agent.solve()
    spec, blocks = agent.changed({"R9": coded.Block(id="R9", text="never c", rules=[coded.Rule(type="constraint", body=["reach(c)"])])})
    assert [r.id for r in spec.requirements] == ["R1", "R9", "R2"] and spec.requirements[1].kind == "constraint"
    assert agent.revision_issues({"R9": coded.Block(id="R9", rules=[coded.Rule(type="constraint", body=["reach(c)"])])})["R9"] == \
        ["R9 is not a requirement of your plan: a new block needs its text"]


class DoneEarlyLLM(FakeLLM):
    """It says DONE with every answer: the framework decides."""

    def agent(self, messages, fields):
        found = super().agent(messages, fields)
        content = json.loads(found["content"])
        return said(content | {"next_step": "DONE"}) if content["tool"] == "answer" and "predicates" not in content else found


def test_the_framework_decides_the_step_after_an_answer(folder):
    assert Agent(folder, DoneEarlyLLM(blocks={"R1": [R1_LOOSE], "R2": [SHOW]})).solve() == 2
    assert folder.run(1)["status"] == "wrong" and folder.encoding_info(2)["state"] == "DEBUG"


class MovingLLM(FakeLLM):
    """In DEBUG, after its clingo call, a clingo call with next_step GROUND."""

    def agent(self, messages, fields):
        results = [m for m in messages if m["role"] == "user" and m["content"].startswith("Result of clingo")]
        if current(messages) == "DEBUG" and len(results) == 1 and messages[-1] is results[0]:
            return call("clingo", "GROUND", code=RIGHT, instance="")
        return super().agent(messages, fields)


def test_debug_and_ground_move_to_each_other(folder):
    llm = MovingLLM(blocks={"R1": [R1_LOOSE], "R2": [SHOW]})
    assert Agent(folder, llm).solve() == 2
    assert [e["text"] for e in events(folder, "state")].count("direct: GROUND (the model moved)") == 1
    users = [m["content"] for m in folder.read(folder.encoding_info(2)["conversation"]) if m["role"] == "user"]
    assert any("Make its grounding smaller" in u for u in users) and folder.encoding_info(2)["state"] == "GROUND"


def test_every_turn_reasons_at_think_and_there_is_no_think_tool(folder, one_attempt):
    llm = FakeLLM()
    llm.think = "high"
    k = Agent(folder, llm).solve()
    assert k == 1 and set(llm.turn_thinks) == {"high"} and not any('"think"' in json.dumps(s) for s in llm.schemas)
    system = conversation(folder, "direct_R1")[0]["content"]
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
    assert any('"clingo"' in json.dumps(s) and '"rules"' in json.dumps(s) for s in llm.schemas)  # BLOCK runs clingo
    assert any("The code is Answer Set Programming" in q for q in llm.asked)


def test_the_usage_is_tagged_and_the_statistics_say_what_the_agent_did(folder, one_attempt):
    llm = FakeLLM(blocks={"R1": [R1_LOOSE], "R2": [SHOW]})
    Agent(folder, llm).solve()
    runs = [(u["where"], u["state"]) for u in llm.usage if u["kind"] == "run"]
    assert runs == [("direct", "BLOCK")] * 3  # the checks of R1 and R2, then the run of the encoding
    assert {(u["where"], u["state"], u["tool"]) for u in llm.usage if u["kind"] == "tool"} >= {("direct", "ANALYZE", "cat")}
    found = stats.run_stats(folder, llm.usage + [{"kind": "llm", "where": "direct", "state": "PLAN", "seconds": 2.0, "read": 900,
                                                  "generated": 50, "cut": True, "empty": True}], 1000)
    assert found["encodings"] == 1 and found["attempts"] == 1
    assert found["read"] == 900 and found["max_window"] == 0.9 and found["over_half"] == 1 and found["cut"] == found["empty"] == 1
    assert found["steps"]["PLAN"]["llm_s"] == 2.0 and found["tools"]["cat"] >= 1 and "pieces" not in found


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
    agent = Agent(folder, FakeLLM(blocks={"R1": [R1_LOOSE], "R2": [SHOW]}))
    agent.solve()
    assert agent.run(1)["status"] == "wrong" and agent.run()["encoding"] == 2
    with pytest.raises(ValueError):
        agent.run(7)


class CutOnceLLM(FakeLLM):
    """The first message of BLOCK is cut (not one JSON object); then the step goes on."""

    def agent(self, messages, fields):
        if current(messages) == "BLOCK" and not getattr(self, "cut", False):
            self.cut = True
            return {"role": "assistant", "content": '{"tool": "clingo", "next_step": "BLOCK", "code": "reach(X) :- st'}
        return super().agent(messages, fields)


def test_a_cut_message_runs_nothing_and_is_asked_again(folder):
    assert Agent(folder, CutOnceLLM()).solve() == 1 and folder.run(1)["status"] == "correct"
    assert any(m["content"] == loop.UNREAD for m in conversation(folder, "direct_R1") if m["role"] == "user")


class EndlessLLM(FakeLLM):
    """In BLOCK it only reads files: after TOOL_CALLS calls only the answer can be written."""

    def agent(self, messages, fields):
        if current(messages) != "BLOCK":
            return super().agent(messages, fields)
        if messages[-1]["content"] == loop.LAST:
            return answer("BLOCK", strategy="last", rules=self.next_block(requirement_of(messages)))
        n = sum(m["role"] == "assistant" for m in messages)
        return call("cat", "BLOCK", path=f"problem.md#{n}")


def test_after_the_limit_of_tool_calls_only_the_answer(folder, monkeypatch):
    monkeypatch.setattr(loop, "TOOL_CALLS", 3)
    llm = EndlessLLM()
    assert Agent(folder, llm).solve() == 1 and folder.read("blocks/R1.json")[0]["strategy"] == "last"
    assert [o["properties"]["tool"]["const"] for o in llm.schemas[-1]["anyOf"]] == ["answer"]


def test_the_clingo_reminder_is_in_block_debug_and_ground_only(folder):
    agent, reminder = Agent(folder, FakeLLM()), "- Names:"
    assert reminder not in agent.system()
    assert all(reminder in agent.decide("direct", s) and "The clingo reminder" in agent.decide("direct", s) for s in ("BLOCK", "DEBUG", "GROUND"))
    assert all(reminder not in agent.decide("direct", s) for s in ("ANALYZE", "PLAN", "SPLIT"))


def test_in_analyze_a_file_is_read_once(folder):
    from collections import Counter
    agent, reads = Agent(folder, FakeLLM()), Counter()
    read = lambda path, state: agent.execute(loop.Cat(tool="cat", next_step="ANALYZE", path=path), agent.llm, reads, state)
    assert read("instances/i1.lp", "ANALYZE").startswith(FACTS)
    again = read("./instances/i1.lp", "ANALYZE")
    assert again.startswith("Not read: you have already read instances/i1.lp in this step") and FACTS not in again
    assert "[x] instances/i1.lp" in again and reads["instances/i1.lp"] == 1
    assert read("instances/i1.lp", "PLAN").startswith("(you have read this file 2 times in this step)")  # other steps: read again


class RereadingLLM(FakeLLM):
    """In ANALYZE it reads problem.md twice, then moves to PLAN."""

    def agent(self, messages, fields):
        if current(messages) == "ANALYZE":
            reads = sum(m["content"].startswith("Result of") for m in messages if m["role"] == "user")
            return call("cat", "ANALYZE" if reads < 2 else "PLAN", path="problem.md")
        return super().agent(messages, fields)


def test_a_file_read_again_in_analyze_is_refused_and_the_call_counts(folder):
    assert Agent(folder, RereadingLLM()).solve() == 1
    results = [m["content"] for m in conversation(folder, "direct_plan_1") if m["role"] == "user" and m["content"].startswith("Result of cat")]
    assert len(results) == 3 and results[0].startswith("Result of cat:\n" + PROBLEM.splitlines()[0])
    assert all("Not read: you have already read problem.md" in r for r in results[1:])


class ReadingAllLLM(FakeLLM):
    """In ANALYZE it reads every file, one by one, then greps and moves to PLAN."""

    def agent(self, messages, fields):
        if current(messages) == "ANALYZE":
            reads = sum(m["content"].startswith("Result of") for m in messages if m["role"] == "user")
            order = ["problem.md", "instances/i1.lp", "instances/i1.expected"]
            if reads < len(order):
                return call("cat", "ANALYZE", path=order[reads])
            return call("grep", "PLAN", pattern="reach")
        return super().agent(messages, fields)


def test_in_analyze_the_schema_has_only_the_files_not_read_yet(folder):
    llm = ReadingAllLLM()
    assert Agent(folder, llm).solve() == 1
    analyze = [s["anyOf"] for s in llm.schemas[:4]]
    tools = lambda options: {o["properties"]["tool"]["const"]: o["properties"] for o in options}
    assert tools(analyze[0])["cat"]["path"]["enum"] == ["instances/i1.expected", "instances/i1.lp", "problem.md"]
    assert tools(analyze[1])["cat"]["path"]["enum"] == ["instances/i1.expected", "instances/i1.lp"]
    assert tools(analyze[2])["grep"]["path"]["enum"] == ["", "instances", "instances/i1.expected"]
    assert "cat" not in tools(analyze[3]) and tools(analyze[3])["grep"]["path"]["enum"] == ["", "instances"]  # all read: no cat
    plan = tools(llm.schemas[4]["anyOf"])
    assert "enum" not in plan["cat"]["path"]  # PLAN and the code steps: any file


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
    assert "written by the framework" in tool("echo", {"path": "blocks/program.lp", "text": "x"})
    assert tool("echo", {"path": "notes/plan.md", "text": "plan"}).startswith("written") and tool("cat", {"path": "notes/plan.md"}) == "plan"
    assert "outside the folder" in tool("cat", {"path": "../x"}) and "instances/i1.lp:1:" in tool("grep", {"pattern": "edge\\(d"})
    found = tool("clingo", {"code": REACH + "\n" + "#show reach/1.", "instance": "i1"})
    assert "status: SAT" in found and "reach(c)" in found
    assert tool("clingo", {"path": "problem.md", "instance": "i1"}).startswith("status: ERROR")
    folder.write("blocks/program.lp", "reach(X) :- start(X).\n")  # a file, then the code
    assert "reach(b)" in tool("clingo", {"path": "blocks/program.lp", "code": "reach(Y) :- reach(X), edge(X,Y).", "instance": "i1"})
    assert tool("clingo", {"path": "blocks/none.lp", "code": "p."}).startswith("there is no file")


def test_nothing_outside_the_folder_is_read_by_grep_include_or_script(folder):
    tool = Agent(folder, FakeLLM()).tool
    (folder.path / ".checker").write_text("/somewhere/else")
    assert tool("grep", {"pattern": "some", "path": ".checker"}).startswith("there is no file")
    assert ".checker" not in tool("grep", {"pattern": "."})
    for code in ['#include "instances/i1.lp".', '#script (python)\nimport os\n#end.', '#include <incmode>.']:
        assert tool("clingo", {"code": REACH + "\n" + code, "instance": "i1"}).startswith(f"#{'script' if 'script' in code else 'include'} is not allowed")
    assert "status: SAT" in tool("clingo", {"code": REACH + "\n% no #include here", "instance": "i1"})  # a comment is no directive
    folder.add_encoding(REACH + '\n#include "instances/i1.lp".', {"step": "code"})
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
    assert "Write the rules of this requirement" in agent.decide("direct", "BLOCK") and "Writing a block, step by step" in agent.decide("direct", "BLOCK")
    assert "Applying a template, step by step" not in agent.decide("direct", "BLOCK")
    folder.write("notes/direct.md", "## Plan\nthe reached nodes: @lib/reachability")  # a plan that names a template
    assert "Applying a template, step by step" in agent.decide("direct", "BLOCK")
    assert "Finding why an encoding is wrong" in agent.decide("direct", "DEBUG")
    assert "Shrinking the grounding" in agent.decide("direct", "GROUND")
    assert "This is the step SPLIT" in agent.decide("direct", "SPLIT") and "tested piece of" in agent.decide("direct", "SPLIT")


def test_the_templates_the_plan_names_come_with_their_interface_under_the_plan(folder):
    agent = Agent(folder, FakeLLM())
    folder.write("notes/direct.md", "## Plan\nthe reached nodes: @lib/reachability")
    assert "The templates of the library" not in agent.told("direct", "BLOCK", "S", plan=False)
    opening = agent.told("direct", "BLOCK", "S")
    assert '- "@lib/reachability": ' in opening and "Reads link(X,Y), start(X); defines reach(X)." in opening
    folder.write("notes/direct.md", "## Plan\nUse @LIB/Hamiltonian cycle, then @dumbo/all simple directed paths of given length.")
    assert [t.call for t in agent.named(agent.plan("direct"))] == ["@lib/hamiltonian cycle", "@dumbo/all simple directed paths of given length"]
    folder.write("notes/direct.md", "## Plan\nno template, and @lib/no such template")
    assert agent.named(agent.plan("direct")) == [] and "The templates of the library" not in agent.told("direct", "BLOCK", "S")


def test_the_procedures_of_a_step(folder):
    slow = {"status": "wrong", "instances": {"a": {"errors": ["the grounding takes more than 30 s: ..."]}, "b": {"errors": ["wrong"]},
                                             "c": {"errors": ["x", "the solving takes more than 30 s and is stopped"]}}}
    assert loop.run_procedures(slow) == ["ground", "debug"] and loop.run_procedures({"status": "error"}) == []
    assert loop.state_of(loop.run_procedures(slow), "DEBUG") == "GROUND" and loop.state_of(["debug"], "X") == "DEBUG"
    assert loop.state_of([], "DEBUG") == "DEBUG"
    assert loop.error_procedures({"error": "line 3: error: unsafe variables in: ..."}) == ["fix"]
    assert loop.error_procedures({"error": "x", "templates": ["@lib/reachability"]}) == ["fix", "templates"]
    assert loop.error_procedures({"error": "these __apply_template__ calls are not ended by a full stop ..."}) == ["templates"]
    assert loop.procedure_text(["block"]).startswith("Writing a block, step by step") and loop.procedure_text([]) == ""


def test_the_fix_task_does_not_ask_to_search_again_what_gave_nothing(folder):
    agent = Agent(folder, FakeLLM())
    searched = {"tool": "search_templates", "next_step": "ANALYZE", "keywords": "graph, reachability"}
    path = folder.save_conversation("code", [{"role": "assistant", "content": json.dumps(searched)}])
    folder.add_encoding(WRONG, {"phase": "direct", "conversation": path, "templates": []})
    task = agent.subject_program("direct", "DEBUG")
    assert "Find the templates" not in task and "(keywords: graph, reachability)" in task
    folder.add_encoding(WRONG, {"phase": "direct", "conversation": path, "templates": ["@dumbo/reachability"]})
    assert "keywords" not in agent.subject_program("direct", "DEBUG")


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
    plan = conversation(folder, "direct_plan_1")
    assert sum(m["content"].startswith("Result of cat") for m in plan if m["role"] == "user") == 4
    assert [e["text"] for e in events(folder, "state")][:2] == ["direct: ANALYZE", "direct: PLAN (the model moved)"]


def test_after_tool_calls_in_analyze_the_code_moves_to_plan(folder, monkeypatch):
    monkeypatch.setattr(loop, "TOOL_CALLS", 5)
    assert Agent(folder, AnalyzingLLM(stay=True)).solve() == 1
    assert "direct: PLAN (5 calls of analysis)" in [e["text"] for e in events(folder, "state")]


class SeedsLLM(FakeLLM):
    """Records the seed of every message by the step of its conversation."""

    def agent(self, messages, fields):
        self.seen = getattr(self, "seen", []) + [(current(messages), self.seed)]
        return super().agent(messages, fields)


def test_every_conversation_on_the_code_has_a_seed_of_its_own(folder):
    llm = SeedsLLM(blocks={"R1": [R1_WRONG, R1_RIGHT], "R2": [SHOW]})
    assert Agent(folder, llm).solve() == 1
    assert [seed for step, seed in llm.seen if step == "BLOCK"] == [0, 0, 0, 0, 0]  # a block's conversation: the seed of its answers before
    assert llm.seed == 0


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


def test_the_schema_bounds_the_steps_and_no_text_field():
    schema = schema_of([Rules, *READ_TOOLS, *ASP_TOOLS], ("BLOCK", "DONE"))
    rules, cat = schema["anyOf"][0]["properties"], schema["anyOf"][2]["properties"]
    assert "maxLength" not in rules["strategy"] and "maxLength" not in cat["path"] and "$ref" not in json.dumps(schema)
    assert rules["next_step"]["enum"] == ["BLOCK", "DONE"]


# ---------------------------------------------------------------- the plan as a spec


def test_the_spec_is_checked_on_the_instances_what_they_must_give_and_the_library():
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
            if "checked your spec and found these issues" in messages[-1]["content"]:
                return answer("PLAN", **SPEC)
            return super().agent(messages, fields)
    agent = Agent(folder, Sloppy())
    assert agent.solve() == 1
    plan = conversation(folder, "direct_plan_2")
    issues = next(m["content"] for m in plan if m["role"] == "user" and "found these issues" in m["content"])
    assert "- input edges/2 is not in the instances" in issues and plan[-1]["role"] == "assistant"
    assert "- edge(Node, Node): input" in agent.plan("direct")  # the corrected spec
    asked = next(i for i, m in enumerate(plan) if "This is the step PLAN" in m["content"])
    kept = agent.planning["direct"]  # the analysis and the plan kept: not the first plan, its issues, the tool calls of PLAN
    assert kept == plan[:asked + 1] + [{"role": "assistant", "content": plan[-1]["content"]}]
    assert not any("found these issues" in m["content"] for m in kept) and conversation(folder, "direct_R1")[:len(kept)] == kept


def test_a_spec_is_ordered_by_what_each_requirement_reads_and_split_in_place():
    spec = specs.Spec.model_validate(SPEC | {"requirements": SPEC["requirements"][::-1]})
    assert [r.id for r in specs.ordered(spec).requirements] == ["R1", "R2"]  # the show reads reach, which R1 defines
    merged = specs.split(specs.ordered(spec), "R1", [specs.Predicate(**PARTS["predicates"][0])],
                         [specs.Requirement(**r) for r in PARTS["requirements"]])
    assert [r.id for r in merged.requirements] == ["R1.1", "R1.2", "R2"] and merged.split["R1"]["into"] == ["R1.1", "R1.2"]
    assert next(p for p in merged.predicates if p.name == "reach").defined_by == ["R1.2"]
    assert next(p for p in spec.predicates if p.name == "reach").defined_by == ["R1"]  # the spec split is not changed
    assert specs.issues(merged, [FACTS], [EXPECTED], set()) == [] and specs.depth("R1.2") == 1
    assert specs.split_issues("R1", [specs.Requirement(id="R4", kind="derived", text="reach")], [], spec) == \
        ["R4 is not a part of R1: name the parts R1.1, R1.2, ...", "split R1 into two requirements at least, each simpler than R1"]


# ---------------------------------------------------------------- the blocks: ASP, words, issues, checks


def test_each_type_of_rule_is_written_as_asp_and_in_words():
    meanings = coded.meanings(specs.Spec.model_validate(SPEC))
    rules = [coded.Rule(type="rule", head="1 { reach(Y) : edge(X,Y) } 2", body=["reach(X)."]),
             coded.Rule(type="constraint", body=["reach(X)", "not start(X)", "X != b"]),
             coded.Rule(type="weak", body=["reach(X)"], weight="2", priority="1", terms=["X"]),
             coded.Rule(type="show", head="reach/1"),
             coded.Rule(type="template", head="@lib/reachability", renames=[coded.Rename(template="link", yours="edge")]),
             coded.Rule(type="rule", head="reach(a)")]
    assert [coded.rule_asp(r) for r in rules] == ["1 { reach(Y) : edge(X,Y) } 2 :- reach(X).", ":- reach(X), not start(X), X != b.",
                                                  ":~ reach(X). [2@1, X]", "#show reach/1.", '__apply_template__("@lib/reachability", (edge, edge)).'
                                                  .replace("(edge, edge)", "(link, edge)"), "reach(a)."]
    words = [coded.rule_cnl(r, meanings) for r in rules]
    assert words[0] == ("For each case where the node X is reached, choose between 1 and 2 of: the node Y is reached, for each case "
                        "where there is an edge from the node X to the node Y.")
    assert words[1] == "It is forbidden that the node X is reached and it is not true that the node X is the start and X != b."
    assert words[2] == "Each case where the node X is reached costs 2 at level 1, once for each X."
    assert words[3:] == ["The answer shows reach/1.", "The library template @lib/reachability applies, its link being edge.",
                         "the node a is reached, always."]
    assert coded.reading("helper(X)", meanings) == "helper(X)" and coded.reading("reach(_)", meanings) == "some node is reached"


def test_a_block_is_checked_without_running_it():
    spec = specs.Spec.model_validate(SPEC)
    library = {"@lib/reachability"}
    assert coded.issues("R1", [coded.Rule(**r) for r in R1_RIGHT], spec, {}, library) == []
    assert coded.issues("R1", [], spec, {}, library) == ["the block has no rules"]
    found = coded.issues("R2", [coded.Rule(type="show", head="reach"), coded.Rule(type="constraint", head="x", body=["reach(X,Y)"])],
                         spec, {}, library)
    assert "rule 1 (show, #show reach.): a show names one predicate as name/arity (assign/2), not reach" in found
    assert "rule 2 (constraint, :- reach(X,Y).): a constraint has no head: put its atoms in the body, or make it a rule" in found
    found = coded.issues("R2", [coded.Rule(type="rule", head="reach(X)", body=["start(X)"]), coded.Rule(type="rule", head="far(X)", body=["near(X)"])],
                         spec, {"reach/1": "R1"}, library)
    assert "it defines reach/1, which R1 already defines: a predicate is defined by one block only" in found
    assert "it reads near/1, which no block before it defines and the plan does not declare" in found
    found = coded.issues("R1", [coded.Rule(type="rule", head="start(X)", body=["edge(X,_)"])], spec, {}, library)
    assert "it defines start/1, an input: the instances give it" in found and "the spec says it defines reach/1: no rule of it does" in found
    unsafe = coded.issues("R1", [coded.Rule(type="rule", head="0 { reach(X) } 1")], spec, {}, library)
    assert len(unsafe) == 1 and "clingo says: error: unsafe variables" in unsafe[0] and coded.UNSAFE in unsafe[0]  # reach/1 is still defined
    found = coded.issues("R1", [coded.Rule(type="rule", head="reach(X,Y)", body=["edge(X,Y)"])], spec, {}, library)
    assert any("reach has 1 arguments in the spec (Node), here 2" in f for f in found)
    template = coded.Rule(type="template", head="@lib/reachability", renames=[{"template": "link", "yours": "edge"},
                                                                               {"template": "start", "yours": "start"},
                                                                               {"template": "reach", "yours": "reach"}])
    assert coded.issues("R1", [template], spec, {}, library) == []
    assert "there is no template @lib/nothing in the library" in coded.issues("R1", [template.model_copy(update={"head": "@lib/nothing"})], spec, {}, library)[0]


def test_the_blocks_so_far_must_keep_the_answer_with_the_output_forced():
    right = coded.program_asp([("R1", "reach", [coded.Rule(**r) for r in R1_RIGHT])])
    found = coded.check(right, {"i1": FACTS}, {"i1": EXPECTED}, {"reach/1"})
    assert found["ok"] and found["instances"]["i1"]["status"] == "SAT"
    never = coded.program_asp([("R1", "reach", [coded.Rule(**r) for r in R1_RIGHT]), ("R2", "never c", [coded.Rule(type="constraint", body=["reach(c)"])])])
    found = coded.check(never, {"i1": FACTS}, {"i1": EXPECTED}, {"reach/1"})
    assert not found["ok"] and found["requirements"] == ["R2"] and "#false :- reach(c). (line 6, R2)" in found["evidence"][0]
    assert not coded.check(never, {"i1": FACTS}, {"i1": EXPECTED}, set())["ok"]  # nothing forced: still no answer set
    short = coded.program_asp([("R1", "reach", [coded.Rule(**r) for r in R1_WRONG])])
    unforced = coded.check(short, {"i1": FACTS}, {"i1": EXPECTED}, set())  # the output not defined yet: nothing forced
    assert unforced["ok"] and unforced["instances"]["i1"]["forced"] == []
    forced = coded.check(short, {"i1": FACTS}, {"i1": EXPECTED}, {"reach/1"})
    assert not forced["ok"] and forced["requirements"] == [] and "no constraint explains it" in forced["evidence"][0]
    assert coded.check(never, {"i1": FACTS}, {"i1": "UNSAT"}, {"reach/1"})["ok"]  # an instance without answer: only in time
    text = coded.check_text(found)
    assert text.startswith("- i1: UNSAT, output forced on reach/1; grounding") and "there is no answer set with the output" in text


def test_the_blocks_of_an_encoding_and_what_changed():
    from core import blame
    blocked = "% R1: reach\nreach(X) :- start(X).\nreach(Y) :- reach(X), edge(X,Y).\n% R1.2: never c\n:- reach(c).\n% R3: show\n#show reach/1."
    assert blame.blocks(blocked) == {"R1": (1, 3), "R1.2": (4, 5), "R3": (6, 7)}
    assert blame.block_of(blocked, 5) == "R1.2" and blame.interface(blocked, "R1") == (["edge/2", "start/1"], ["reach/1"])
    other = blame.replaced(blocked, "R1.2", ":- reach(d).")
    assert blame.changed(blocked, other) == ["R1.2"] and blame.changed(blocked, blocked.replace("never c", "never c, ever")) == []
    assert blame.forced("p(1) q(a,(1,2))").splitlines()[:2] == ["__expected(p(1)).", "__expected(q(a,(1,2)))."]
    assert ":- p(X0), not __expected(p(X0))." not in blame.forced("p(1) q(a,(1,2))", {"q/2"})


def test_an_empty_answer_is_asked_again_at_once_without_reasoning(folder):
    class Empty(FakeLLM):
        """Its first answer in BLOCK is empty (all reasoning), unless it may not reason."""
        def chat(self, messages, think=None, schema=None):
            if schema and current(messages) == "BLOCK" and think != "false" and not self.__dict__.get("emptied"):
                self.emptied, self.calls = True, self.calls + 1
                self.turn_thinks.append(think)
                return {"role": "assistant", "content": "", "thinking": "the reach of the start, then along the edges"}
            return super().chat(messages, think, schema)
    llm = Empty()
    assert Agent(folder, llm).solve() == 1 and folder.run(1)["status"] == "correct"
    assert "false" in llm.turn_thinks  # the turn again, without reasoning again
    asked = next(q for q in llm.asked if q.startswith("You reasoned as follows"))  # but from the reasoning it did
    assert "the reach of the start, then along the edges" in asked and "without reasoning again" in asked
    messages = conversation(folder, "direct_R1")
    assert not any(m["role"] == "assistant" and not m["content"] for m in messages)  # the empty one is not kept
    assert not any(m["role"] == "user" and m["content"].startswith("You reasoned as follows") for m in messages)
    assert any(m.get("thinking") == "the reach of the start, then along the edges" for m in messages)  # its reasoning, kept
    assert any("an empty answer, asked again from its reasoning" in e["text"] for e in events(folder, "error"))
    assert len(folder.encodings()) == 1 and not folder.failures()  # neither an encoding nor an attempt


def test_a_worse_change_goes_back_to_the_blocks_of_the_best_encoding(folder):
    (folder.path / "instances" / "i2.lp").write_text("start(a).")
    (folder.path / "instances" / "i2.expected").write_text("reach(a)")
    agent = Agent(folder, FakeLLM())
    agent.save_spec("direct", specs.Spec.model_validate(SPEC))
    rules = lambda found: {id: [coded.Rule.model_validate(r) for r in block] for id, block in found.items()}
    agent.save_blocks(rules({"R1": R1_WRONG, "R2": SHOW}))  # right on i2 only
    assert agent.assembled("direct", "BLOCK", "first")[0] == 1 and runner.right(folder.run(1)) == 1
    assert agent.restored("direct") is None
    worse = [rule(head="reach(X)", body=["edge(X,_)"])]  # right on none
    agent.save_blocks(rules({"R1": worse, "R2": SHOW}))
    assert agent.assembled("direct", "DEBUG", "worse")[0] == 2 and runner.right(folder.run(2)) == 0
    assert folder.kept() == 1 and folder.read("blocks/blocks.json")["R1"] == [coded.Rule.model_validate(r).model_dump() for r in R1_WRONG]
    assert "reach(Y)" not in (folder.path / "blocks" / "program.lp").read_text() and "edge(X,_)" not in (folder.path / "blocks" / "program.lp").read_text()
    assert agent.restored("direct") == (2, 1) and agent.last_run("direct")["encoding"] == 1
    subject = agent.subject_program("direct", "DEBUG")
    assert "Encoding 2, the last change, was right on fewer instances than encoding 1" in subject and "encodings/encoding_1.lp" in subject
    assert any("go back to those of encoding 1" in e["text"] for e in events(folder, "decision"))
    agent.save_blocks(rules({"R1": R1_RIGHT, "R2": SHOW}))
    assert agent.assembled("direct", "DEBUG", "right")[0] == 3 and folder.kept() == 3 and agent.restored("direct") is None


def test_the_clingo_tool_writes_its_fields_in_the_order_they_run():
    clingo = schema_of([loop.Clingo])["anyOf"][0]
    assert list(clingo["properties"]) == clingo["required"] == ["tool", "next_step", "path", "code", "instance"]  # code after the file



def test_a_solving_over_the_time_is_not_judged_a_grounding_over_it_is(monkeypatch):
    right = coded.program_asp([("R1", "reach", [coded.Rule(**r) for r in R1_RIGHT])])
    slow = {"status": "UNKNOWN", "error": "", "messages": [], "times": {"ground": 0.1, "solve": 30.0}, "rules": 9}
    monkeypatch.setattr(coded, "run_limited", lambda *args, **kwargs: slow)
    found = coded.check(right, {"i1": FACTS}, {"i1": EXPECTED}, {"reach/1"})
    assert found["ok"] and not found["instances"]["i1"]["judged"] and "not judged here" in found["instances"]["i1"]["problem"]
    monkeypatch.setattr(coded, "run_limited", lambda *args, **kwargs: slow | {"messages": ["grounding over 30 s"]})
    assert not coded.check(right, {"i1": FACTS}, {"i1": EXPECTED}, {"reach/1"})["ok"]


def test_a_block_is_not_judged_where_the_blocks_before_it_already_fail(folder):
    (folder.path / "instances" / "i2.lp").write_text("start(a).")
    (folder.path / "instances" / "i2.expected").write_text("reach(a)")
    agent = Agent(folder, FakeLLM())
    agent.save_spec("direct", specs.Spec.model_validate(SPEC))
    broken = [coded.Rule.model_validate(r) for r in R1_RIGHT] + [coded.Rule(type="constraint", body=["edge(X,Y)"])]  # no answer with an edge
    agent.save_blocks({"R1": broken})
    show = [coded.Rule.model_validate(r) for r in SHOW]
    found = agent.check_block("direct", "R2", show)
    assert found["ok"] and found["excused"] == ["i1"] and not found["instances"]["i1"]["judged"]
    assert "already fail here: not judged" in found["instances"]["i1"]["problem"] and found["instances"]["i2"]["status"] == "SAT"
    assert any("the blocks before R2 already fail on i1" in e["text"] for e in events(folder, "block"))
    first = agent.check_block("direct", "R1", broken)  # the first block: nothing before it to excuse it
    assert not first["ok"] and "excused" not in first
