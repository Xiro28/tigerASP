"""The agent of tigerASP v2 on a small problem (reachability), with a fake LLM that answers each step as scripted."""

import json

import pytest

from core.agent import Agent
from core.folder import Folder
from core.templater import expand, template_text
from core.decomposer import Subtask
from core.tools import Tools
from core.vote import read_boolean, vote

PROBLEM = "Given edge(X,Y) and start(S), compute reach(X): the nodes reached from S following the edges.\nOutput: reach/1."
FACTS = "start(a). edge(a,b). edge(b,c). edge(d,a)."
EXPECTED = "reach(a) reach(b) reach(c)"
RIGHT = "reach(X) :- start(X).\nreach(Y) :- reach(X), edge(X,Y)."
WRONG = "reach(X) :- start(X)."
BROKEN = "reach(X) :- start(X)"
DECOMPOSITION = """<output>reach/1</output>
<subtask>
{"goal": "the nodes reached from the origin", "description": "reached(X) for every node X on a path from origin(O)",
 "in": "link/2, origin/1", "visible": "reached/1"}
</subtask>"""
TESTS = """<tests>[{"case": "a path", "facts": "origin(a). link(a,b). link(c,a).", "answers": ["reached(a) reached(b)"]}]</tests>"""
S1 = "reached(X) :- origin(X).\nreached(Y) :- reached(X), step(X,Y).\nstep(X,Y) :- link(X,Y)."
FINAL = '__apply_template__("tiger/S1", (link, edge), (origin, start), (reached, reach)).'


def asp(code: str, strategy: str = "a try") -> str:
    """An answer of the agent with its strategy and code."""
    return f"<strategy>{strategy}</strategy>\n```asp\n{code}\n```"


class FakeLLM:
    """Answers by role and step, as scripted: decompose (the analysis), codes (the direct encodings, in order),
    keep_fixing (the votes)."""

    model, temperature, seed, tokens, calls, cached, base_url = "fake", 0.0, 0, 0, 0, 0, "http://fake"

    def _headers(self):
        return {}

    def __init__(self, decompose=False, codes=(RIGHT,), keep_fixing=False):
        self.decompose, self.codes, self.keep_fixing, self.asked = decompose, list(codes), keep_fixing, []

    def ask(self, system, user, think=None, schema=None):
        self.calls += 1
        self.asked.append(user)
        if schema:
            return json.dumps({"continue_fixing": self.keep_fixing})
        return "OK"  # the checker of the decomposition, on each subtask alone

    def chat(self, messages, tools, think=None, schema=None):
        self.calls += 1
        system, last = messages[0]["content"], messages[-1]
        self.asked.append(last.get("content", ""))
        if schema:
            return {"role": "assistant", "content": json.dumps(self.decided(schema))}
        if system.startswith("You split a problem"):
            return {"role": "assistant", "content": "OK" if "Above are your evaluations" in last["content"] else DECOMPOSITION}
        if system.startswith("You write the tests"):
            return {"role": "assistant", "content": TESTS}
        return self.agent(last)

    def decided(self, schema):
        """A structured answer: the choice of the analysis, the subtasks to implement, the subtask to blame."""
        field = next(iter(schema["properties"]))
        return {"decompose": {"decompose": self.decompose, "why": "test"}, "implement": {"implement": ["S1"]},
                "subtask": {"subtask": "S1"}}[field]

    def agent(self, last):
        """The agent's steps: a direct encoding runs clingo once before answering."""
        text = last.get("content", "")
        if last["role"] == "user" and "Write the encoding of the problem" in text:
            return {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "clingo", "arguments": {"code": self.codes[0], "instance": "i1"}}}]}
        if last["role"] == "tool" or "does not run" in text:
            return {"role": "assistant", "content": asp(self.codes.pop(0) if len(self.codes) > 1 or "does not run" not in text else RIGHT)}
        if "Implement subtask S1" in text:
            return {"role": "assistant", "content": asp(S1, "reachability")}
        if "Write the final encoding" in text:
            return {"role": "assistant", "content": asp(FINAL, "the template of S1")}
        return {"role": "assistant", "content": "I have read the folder."}

    def tool_calls(self, message):
        return [(c.get("id", ""), c["function"]["name"], c["function"]["arguments"]) for c in message.get("tool_calls") or []]

    def tool_reply(self, call_id, name, text):
        return {"role": "tool", "content": text, "tool_name": name}


@pytest.fixture
def folder(tmp_path, monkeypatch):
    monkeypatch.setenv("DECOMPOSER_REVIEWS", "1")
    (tmp_path / "problem.md").write_text(PROBLEM)
    (tmp_path / "instances").mkdir()
    (tmp_path / "instances" / "i1.lp").write_text(FACTS)
    (tmp_path / "instances" / "i1.expected").write_text(EXPECTED)
    return Folder(tmp_path)


def test_a_right_direct_encoding_ends_the_round(folder):
    llm = FakeLLM()
    assert Agent(folder, llm).solve() == 1
    assert folder.run(1)["status"] == "correct" and folder.read("analysis.json")["decompose"] is False
    assert folder.encoding_info(1)["strategy"] == "a try" and not folder.failures()
    assert any("status: SAT" in m for m in llm.asked)  # the clingo tool ran the code on the instance
    history = [json.loads(line) for line in (folder.path / "history.jsonl").read_text().splitlines()]
    assert [e["kind"] for e in history][:2] == ["command", "step"] and any(e["kind"] == "tool" for e in history)
    assert len(list((folder.path / "conversations").glob("*.json"))) == 2  # the analysis, the encoding


def test_a_clingo_error_is_fixed_and_is_not_an_attempt(folder):
    assert Agent(folder, FakeLLM(codes=[BROKEN, RIGHT])).solve() == 2
    assert folder.run(1)["status"] == "error" and folder.run(2)["status"] == "correct" and not folder.failures()


def test_a_wrong_encoding_is_an_attempt_and_the_vote_goes_on_fixing(folder):
    assert Agent(folder, FakeLLM(codes=[WRONG, RIGHT], keep_fixing=True)).solve() == 2
    assert [f["id"] for f in folder.failures("direct")] == ["F1"] and "encoding 1, a try -> wrong" in folder.failures()[0]["text"]
    vote_1 = folder.read("votes/vote_1.json")
    assert vote_1["answers"] == [True, True, True] and vote_1["p"] == 1.0 and vote_1["decision"]


def test_the_vote_to_decompose_leads_to_templates_and_a_final_encoding(folder):
    llm = FakeLLM(codes=[WRONG, WRONG], keep_fixing=False)
    k = Agent(folder, llm).solve()
    assert k == 2 and folder.encoding_info(2)["phase"] == "final" and folder.run(2)["status"] == "correct"
    assert folder.read("votes/vote_1.json")["decision"] is False
    assert [s.id for s in folder.decomposition().subtasks] == ["S1"] and folder.read("subtasks/chosen.json") == ["S1"]
    assert folder.read("templates/S1.json")["passed"] and folder.tests("S1")[0]["answers"] == [["reached(a)", "reached(b)"]]
    assert '__template__("tiger/S1")' in folder.templates()["tiger/S1"]
    assert "S1" in folder.run(2)["instances"]["i1"]["by_origin"]  # the ground rules of the template, by origin
    assert any("Attempts done: 1. List of failures:\n- F1: encoding 1" in m for m in llm.asked)  # the vote got the failures


def test_the_analysis_can_decompose_at_once_and_the_command_code_reuses_the_decomposition(folder):
    agent = Agent(folder, FakeLLM(decompose=True))
    assert agent.solve() == 1 and folder.read("analysis.json")["decompose"] and folder.run(1)["status"] == "correct"
    assert agent.code() == 2  # the templates are kept: only the final encoding is written again
    assert sum(1 for f in (folder.path / "conversations").glob("*implement_S1*")) == 1


def test_the_command_run_runs_an_encoding_again(folder):
    agent = Agent(folder, FakeLLM(codes=[WRONG, RIGHT], keep_fixing=True))
    agent.solve()
    assert agent.run(1)["status"] == "wrong" and agent.run()["encoding"] == 2
    with pytest.raises(ValueError):
        agent.run(7)


def test_a_vote_is_the_fraction_of_true_answers():
    class Voter:
        answers = iter(['{"continue_fixing": true}', '{"continue_fixing": false}', '{"continue_fixing": true}'])

        def ask(self, system, question, schema=None):
            assert schema["properties"] == {"continue_fixing": {"type": "boolean"}}
            return next(self.answers)
    found = vote(Voter(), "s", "q", "continue_fixing", 3)
    assert found["answers"] == [True, False, True] and found["p"] == 0.667 and found["decision"]
    assert read_boolean("not json", "x") is None and read_boolean('```json\n{"x": false}\n```', "x") is False


def test_the_tools_read_and_write_only_the_folder_and_run_the_templates(folder):
    tools = Tools(folder, FakeLLM(), [])
    assert "instances/i1.lp" in tools("ls", {}) and "problem.md" in tools("ls", {}) and "history" not in tools("ls", {})
    assert tools("echo", {"path": "problem.md", "text": "x"}).endswith("cannot be written")
    assert tools("echo", {"path": "instances/i2.lp", "text": "x"}).endswith("cannot be written")
    assert "written by the framework" in tools("echo", {"path": "encodings/encoding_1.lp", "text": "x"})
    assert tools("echo", {"path": "notes/plan.md", "text": "plan"}).startswith("written") and tools("cat", {"path": "notes/plan.md"}) == "plan"
    assert "outside the folder" in tools("cat", {"path": "../x"}) and "instances/i1.lp:1:" in tools("grep", {"pattern": "edge\\(d"})
    s1 = Subtask("S1", "reach", "", ["link/2", "origin/1"], ["reached/1"], code=S1)
    folder.save_template(s1, template_text(s1), {})
    shown = tools("cat", {"path": "templates/S1.lp"})
    assert "__template__" not in shown and "__doc__" not in shown and "__end__" not in shown and "__step(X,Y) :- link(X,Y)." in shown
    found = tools("grep", {"pattern": "__", "path": "templates"})
    assert "__step" in found and "__template__" not in found and "__doc__" not in found and "__end__" not in found
    found = tools("clingo", {"code": FINAL + "\n" + "#show reach/1.", "instance": "i1"})
    assert "status: SAT" in found and "reach(c)" in found
    assert tools("time", {"path": "problem.md", "instance": "i1"}).startswith("ERROR")
    assert "unknown tool" in tools("rm", {})


def test_a_helper_of_a_template_is_local_and_each_rule_has_its_origin():
    s1 = Subtask("S1", "reach", "", ["link/2", "origin/1"], ["reached/1"], code=S1)
    code, error, origins = expand(FINAL + "\nok :- reach(c).", {"tiger/S1": template_text(s1)})
    assert not error and "__step_" in code and "reach(Y) :- reach(X)" in code
    assert origins["reach"] == "S1" and origins["ok"] == "encoding" and any(n.startswith("__step_") and o == "S1" for n, o in origins.items())


class ThinkingLLM(FakeLLM):
    """The agent calls think before writing the direct encoding; the reasoning flag of every call is recorded."""

    def __init__(self):
        super().__init__()
        self.thinks, self.sent = [], []

    def chat(self, messages, tools, think=None, schema=None):
        from core.llm import without_old_reasoning
        self.thinks.append((think, messages[-1].get("content", "")))
        self.sent += [(think, m) for m in without_old_reasoning(messages)]
        last = messages[-1]
        if last["role"] == "user" and "Write the encoding of the problem" in last["content"]:
            return {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "think", "arguments": {"question": "which guess?"}}}]}
        if last["role"] == "user" and last["content"].startswith("Reason on this question"):
            assert not tools and "which guess?" in last["content"]
            return {"role": "assistant", "content": "Guess the colour of every node.", "thinking": "long reasoning"}
        if last["role"] == "tool" and last.get("tool_name") == "think":
            assert last["content"] == "Guess the colour of every node."
            return {"role": "assistant", "content": asp(RIGHT)}
        return super().chat(messages, tools, think, schema)


def test_the_agent_reasons_only_with_the_think_tool(folder):
    llm = ThinkingLLM()
    assert Agent(folder, llm).solve() == 1
    reasoned = [text for think, text in llm.thinks if think != "false"]
    assert len(reasoned) == 1 and reasoned[0].startswith("Reason on this question")
    saved = json.loads(sorted((folder.path / "conversations").glob("*_code.json"))[-1].read_text())
    reply = next(m for m in saved if m.get("tool_name") == "think")
    assert reply["thinking"] == "long reasoning"  # saved for the page
    sent = [m for _, m in llm.sent if m.get("tool_name") == "think"]
    assert sent and all("thinking" not in m for m in sent)  # never sent again


def test_a_run_ties_the_ground_rules_to_the_rules_of_the_encoding(folder):
    from core.runner import own_rules
    code = '__apply_template__("@dumbo/x", (a, b)).\n{ move(K) : step(K) } 1.\nbig(X,Y) :- step(X), step(Y).\n:- big(X,X), move(X).\n'
    rules = own_rules(code)
    assert sorted(rules) == [":-big", ":-move", "big", "move"] and rules["big"][0][0] == 3
    assert Agent(folder, FakeLLM()).solve() == 1
    heaviest = folder.run(1)["instances"]["i1"]["heaviest"]
    assert heaviest and all(h["lines"] for h in heaviest)


class RepeatingLLM(FakeLLM):
    """Two thinks in one turn and a clingo call made twice, then the right encoding."""

    def chat(self, messages, tools, think=None, schema=None):
        last = messages[-1]
        clingo = {"function": {"name": "clingo", "arguments": {"code": RIGHT, "instance": "i1"}}}
        if last["role"] == "user" and "Write the encoding of the problem" in last["content"]:
            thinks = [{"function": {"name": "think", "arguments": {"question": q}}} for q in ("which guess?", "which check?")]
            return {"role": "assistant", "content": "", "tool_calls": thinks + [clingo]}
        if last["role"] == "user" and last["content"].startswith("Reason on this question"):
            return {"role": "assistant", "content": "Guess the colour of every node."}
        if last["role"] == "tool" and last.get("tool_name") == "clingo" and sum(m.get("tool_name") == "clingo" for m in messages) == 1:
            return {"role": "assistant", "content": "", "tool_calls": [clingo]}
        if last["role"] == "tool" and last.get("tool_name") == "clingo":
            return {"role": "assistant", "content": asp(RIGHT)}
        return super().chat(messages, tools, think, schema)


def test_a_repeated_call_is_not_run(folder):
    from core.agent import SAME
    assert Agent(folder, RepeatingLLM()).solve() == 1
    saved = json.loads(sorted((folder.path / "conversations").glob("*_code.json"))[-1].read_text())
    results = [(m["tool_name"], m["content"]) for m in saved if m["role"] == "tool"]
    assert [c for n, c in results if n == "think"] == ["Guess the colour of every node."] * 2  # two thinks, both run
    clingo = [c for n, c in results if n == "clingo"]
    assert "status: SAT" in clingo[0] and clingo[1] == SAME


def test_cat_gives_a_long_file_in_blocks(folder):
    from core.tools import BLOCK_LINES
    tools = Tools(folder, FakeLLM(), [])
    tools("echo", {"path": "notes/long.lp", "text": "\n".join(f"p({i})." for i in range(1, 201))})
    first = tools("cat", {"path": "notes/long.lp"})
    assert first.startswith("p(1).") and f"p({BLOCK_LINES})." in first and f"p({BLOCK_LINES + 1})." not in first
    assert first.endswith("... (more of this file: call next_block)")
    assert tools("next_block", {}).startswith(f"p({BLOCK_LINES + 1}).")
    last = tools("next_block", {})
    assert last.startswith(f"p({2 * BLOCK_LINES + 1}).") and last.endswith("p(200).\n... (the end of the file)")
    assert tools("next_block", {}).startswith("no file is being read")


class SilentOnceLLM(FakeLLM):
    """The first direct encoding comes without code; then the right one."""

    seeds: list

    def chat(self, messages, tools, think=None, schema=None):
        self.seeds = getattr(self, "seeds", []) + [self.seed]
        last = messages[-1]
        if last["role"] == "tool" and not getattr(self, "silent", False):
            self.silent = True
            return {"role": "assistant", "content": "The encoding is ready."}
        return super().chat(messages, tools, think, schema)


def test_an_answer_without_code_gets_the_same_task_again(folder):
    llm = SilentOnceLLM()
    assert Agent(folder, llm).solve() == 2
    assert folder.run(1)["error"] == "your answer has no ```asp block with the code" and folder.run(2)["status"] == "correct"
    assert folder.encoding_info(2)["step"] == "code" and not folder.failures()  # the task of the step, not the fix of an error
    assert not any("does not run" in a for a in llm.asked) and 100 in llm.seeds and llm.seed == 0


def test_an_unsat_run_names_the_constraint_without_which_it_has_answer_sets(folder):
    from core import runner
    k = folder.add_encoding(RIGHT + "\n:- reach(c).\n:- reach(X), not reach(X).", {"step": "code", "phase": "direct"})
    result = runner.run_encoding(folder, k)
    assert result["unsat"]["instance"] == "i1" and result["unsat"]["of"] == 2
    assert [(c["line"], c["rule"]) for c in result["unsat"]["found"]] == [(3, "#false :- reach(c).")]
    assert "line 3: #false :- reach(c)." in runner.report(result)


def test_after_the_last_final_attempt_the_last_encoding_that_runs_is_kept(folder):
    from core import runner
    agent = Agent(folder, FakeLLM(codes=[]))
    broken = folder.add_encoding(BROKEN, {"step": "final", "phase": "final"})
    runner.run_encoding(folder, broken)
    assert agent.kept(broken) == broken and folder.kept() == broken  # none runs: the last one
    wrong = folder.add_encoding(WRONG, {"step": "final", "phase": "final"})
    runner.run_encoding(folder, wrong)
    last = folder.add_encoding(BROKEN, {"step": "final", "phase": "final"})
    runner.run_encoding(folder, last)
    assert folder.kept() == last  # a new encoding: the round ends with it, unless kept again
    assert agent.kept(last) == wrong and folder.kept() == wrong
    assert folder.program(wrong).strip() == WRONG  # scored as it ran


def test_a_subtask_without_a_template_leaves_the_templates_to_use(folder):
    agent = Agent(folder, FakeLLM(codes=[]))
    s1 = Subtask("S1", "reach", "", ["link/2", "origin/1"], ["reached/1"], code=S1)
    folder.save_template(s1, template_text(s1), {})
    folder.write_json("subtasks/chosen.json", ["S1", "S2"])
    agent.done(Subtask("S2", "never written", "", [], []), False)
    assert folder.read("subtasks/chosen.json") == ["S1"]
    agent.done(s1, False)  # its tests fail, but its template is there: it stays
    assert folder.read("subtasks/chosen.json") == ["S1"]
    assert "The templates there are: tiger/S1." in agent.final_text()
