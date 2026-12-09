"""The agent of tigerASP v2 on a small problem (reachability), with a fake LLM that answers each step as scripted."""

import json

import pytest

from core.agent import Agent
from core.folder import Folder
from core.templater import expand, template_text
from core.asp import extract_code
from core.decomposer import Subtask, tag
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
ANALYSIS = "## Input\nedge/2, start/1\n## Output\nreach/1\n## Choices\nnone\n## Derived\nreach\n## Conditions\nnone\n## Plan\nrecursion"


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
        """A call of the agent (a schema of one of its tools or the answer) is scripted as with native tool calls:
        the results ("Result of X:") come as tool messages, and the first tool call, or the text, becomes the JSON
        message."""
        if not (schema and "anyOf" in schema):
            return self.reply(messages, tools, think, schema)
        seen = [{"role": "tool", "tool_name": m["content"].split(":", 1)[0].removeprefix("Result of "),
                 "content": m["content"].split(":\n", 1)[1]} | {k: v for k, v in m.items() if k not in ("role", "content")}
                if m["role"] == "user" and m["content"].startswith("Result of ") else m for m in messages]
        message = self.reply(seen, ["tools"], think, None)
        if message.get("tool_calls"):
            call = message["tool_calls"][0]["function"]
            return {"role": "assistant", "content": json.dumps({"tool": call["name"]} | call["arguments"])}
        said, fields = message.get("content") or "", schema["anyOf"][-1]["properties"]
        if "code" not in fields:
            return {"role": "assistant", "content": json.dumps({"tool": "answer", "text": said})}
        found = {"tool": "answer", "strategy": tag(said, "strategy"), "code": extract_code(said) if "```" in said else ""}
        found |= {"wrong_test": tag(said, "wrong_test")} if "wrong_test" in fields else {}
        return {"role": "assistant", "content": json.dumps(found | ({"tests": json.loads(tag(said, "tests") or "[]")} if "tests" in fields else {}))}

    def reply(self, messages, tools, think=None, schema=None):
        self.calls += 1
        system, last = messages[0]["content"], messages[-1]
        self.asked.append(last.get("content", ""))
        if schema:
            return {"role": "assistant", "content": json.dumps(self.decided(schema))}
        if system.startswith("You split a problem"):
            return {"role": "assistant", "content": "OK" if "Above are your evaluations" in last["content"] else DECOMPOSITION}
        if system.startswith("You write the tests"):
            return {"role": "assistant", "content": TESTS}
        return self.agent(messages)

    def decided(self, schema):
        """A structured answer: the choice of the analysis, the subtasks to implement, the subtask to blame."""
        field = next(iter(schema["properties"]))
        return {"decompose": {"decompose": self.decompose, "why": "test"}, "implement": {"implement": ["S1"]},
                "subtask": {"subtask": "S1"}}[field]

    def agent(self, messages):
        """The agent's steps: the analysis (ANALYZE) in sections; a direct encoding runs clingo once before answering."""
        last = messages[-1]
        task, text = next(m["content"] for m in messages if m["role"] == "user"), last.get("content", "")
        if last["role"] == "user" and "First the analysis" in text:
            return {"role": "assistant", "content": ANALYSIS}
        if last["role"] == "user" and "This step writes the encoding of the problem" in task:
            return {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "clingo", "arguments": {"code": self.codes[0], "instance": "i1"}}}]}
        if last["role"] == "tool" or "does not run" in task:
            return {"role": "assistant", "content": asp(self.codes.pop(0) if len(self.codes) > 1 or "does not run" not in task else RIGHT)}
        if "This step implements subtask S1" in task:
            return {"role": "assistant", "content": asp(S1, "reachability")}
        if "This step writes the final encoding" in task:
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

    def reply(self, messages, tools, think=None, schema=None):
        from core.llm import without_old_reasoning
        self.thinks.append((think, messages[-1].get("content", "")))
        self.sent += [(think, m) for m in without_old_reasoning(messages)]
        last = messages[-1]
        if last["role"] == "user" and "Write the code now" in last["content"]:
            return {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "think", "arguments": {"question": "which guess?"}}}]}
        if last["role"] == "user" and last["content"].startswith("Reason on this question"):
            assert not tools and "which guess?" in last["content"]
            return {"role": "assistant", "content": "Guess the colour of every node.", "thinking": "long reasoning"}
        if last["role"] == "tool" and last.get("tool_name") == "think":
            assert last["content"] == "Guess the colour of every node."
            return {"role": "assistant", "content": asp(RIGHT)}
        return super().reply(messages, tools, think, schema)


def test_the_agent_reasons_only_with_the_think_tool_and_in_its_decisions(folder):
    llm = ThinkingLLM()
    assert Agent(folder, llm).solve() == 1
    reasoned = [text for think, text in llm.thinks if think != "false"]
    assert len(reasoned) == 2 and reasoned[0].startswith("Answer now with your choice")  # the decision of the analysis
    assert reasoned[1].startswith("Reason on this question")
    saved = json.loads(sorted((folder.path / "conversations").glob("*_code.json"))[-1].read_text())
    reply = next(m for m in saved if m["content"].startswith("Result of think:"))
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
    """Two thinks and a clingo call made twice, then the right encoding."""

    def reply(self, messages, tools, think=None, schema=None):
        last = messages[-1]
        results = [m.get("tool_name") for m in messages if m["role"] == "tool"]
        script = [("think", {"question": "which guess?"}), ("think", {"question": "which check?"}),
                  ("clingo", {"code": RIGHT, "instance": "i1"}), ("clingo", {"code": RIGHT, "instance": "i1"})]
        if last["role"] == "user" and last["content"].startswith("Reason on this question"):
            return {"role": "assistant", "content": "Guess the colour of every node."}
        if any("Write the code now" in (m.get("content") or "") for m in messages) and not last.get("content", "").startswith("Reason"):
            done = len(results)
            if done < len(script):
                name, arguments = script[done]
                return {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": name, "arguments": arguments}}]}
            return {"role": "assistant", "content": asp(RIGHT)}
        return super().reply(messages, tools, think, schema)


def test_a_repeated_call_is_not_run(folder):
    from core.agent import SAME
    assert Agent(folder, RepeatingLLM()).solve() == 1
    saved = json.loads(sorted((folder.path / "conversations").glob("*_code.json"))[-1].read_text())
    results = [m["content"].removeprefix("Result of ").split(":\n", 1) for m in saved if m["content"].startswith("Result of ")]
    assert [c for n, c in results if n == "think"] == ["Guess the colour of every node."] * 2  # two thinks, both run
    clingo = [c for n, c in results if n == "clingo"]
    assert "status: SAT" in clingo[0] and clingo[1] == SAME


def test_cat_gives_a_file_whole_and_cuts_only_a_very_long_one(folder):
    tools = Tools(folder, FakeLLM(), [])
    tools("echo", {"path": "notes/long.lp", "text": "\n".join(f"p({i})." for i in range(1, 1001))})
    assert tools("cat", {"path": "notes/long.lp"}).endswith("p(1000).")  # 1000 lines, about 9,000 characters: whole
    tools("echo", {"path": "notes/huge.lp", "text": "\n".join(f"p({i})." for i in range(1, 5001))})
    huge = tools("cat", {"path": "notes/huge.lp"})
    assert huge.startswith("p(1).") and "p(5000)." not in huge and huge.endswith("read the rest with grep)")
    assert "the file has 5000 lines" in huge and "next_block" not in str(tools.specs())


class SilentOnceLLM(FakeLLM):
    """The first direct encoding comes without code; then the right one."""

    seeds: list

    def reply(self, messages, tools, think=None, schema=None):
        self.seeds = getattr(self, "seeds", []) + [self.seed]
        last = messages[-1]
        if last["role"] == "tool" and not getattr(self, "silent", False):
            self.silent = True
            return {"role": "assistant", "content": "The encoding is ready."}
        return super().reply(messages, tools, think, schema)


def test_an_answer_without_code_gets_the_same_task_again(folder):
    llm = SilentOnceLLM()
    assert Agent(folder, llm).solve() == 2
    assert folder.run(1)["error"] == "your answer has no code" and folder.run(2)["status"] == "correct"
    assert folder.encoding_info(2)["step"] == "code" and not folder.failures()  # the task of the step, not the fix of an error
    assert not any("does not run" in a for a in llm.asked) and 100 in llm.seeds and llm.seed == 0


class CutOnceLLM(FakeLLM):
    """The first message of the step that writes code is cut (not one JSON object); then the step goes on."""

    def chat(self, messages, tools, think=None, schema=None):
        if schema and "anyOf" in schema and "Write the code now" in messages[-1]["content"] and not getattr(self, "cut", False):
            self.cut, self.schema = True, schema
            return {"role": "assistant", "content": '{"tool": "clingo", "code": "reach(X) :- st'}
        return super().chat(messages, tools, think, schema)


def test_a_cut_message_runs_nothing_and_is_asked_again(folder):
    from core.agent import UNREAD
    llm = CutOnceLLM()
    assert Agent(folder, llm).solve() == 1 and folder.run(1)["status"] == "correct"
    tools = [o["properties"]["tool"]["const"] for o in llm.schema["anyOf"]]
    assert {"cat", "clingo", "think"} <= set(tools) and tools[-1] == "answer"
    assert llm.schema["anyOf"][-1]["required"] == ["tool", "strategy", "code"]
    conversation = folder.read(folder.encoding_info(1)["conversation"])
    assert any(m["content"] == UNREAD for m in conversation if m["role"] == "user")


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


def test_a_call_without_its_full_stop_and_a_nested_template_are_said_plainly():
    s1 = Subtask("S1", "reach", "", ["link/2", "origin/1"], ["reached/1"], code=S1)
    templates = {"tiger/S1": template_text(s1)}
    _, error, _ = expand(FINAL.rstrip(".") + "\nok :- reach(c).", templates)
    assert error.startswith("these __apply_template__ calls are not ended by a full stop") and "line 1:" in error
    nested = Subtask("S1", "reach", "", ["link/2", "origin/1"], ["reached/1"], code=template_text(s1))
    _, error, _ = expand(FINAL, {"tiger/S1": template_text(nested)})
    assert "a template cannot hold another one" in error


def test_a_clingo_error_is_said_on_the_lines_of_the_encoding_and_names_its_template(folder):
    from core import runner
    from core.llm import prompt
    s2 = Subtask("S2", "bad", "", ["link/2"], ["bad/1"], code="bad(X) :- link(X,_), Y > 1.")
    folder.save_template(s2, template_text(s2), {})
    k = folder.add_encoding('__apply_template__("tiger/S2", (link, edge), (bad, bad)).\n\nworse(X) :- bad(X), Z > 1.\n', {"phase": "final"})
    result = runner.run_encoding(folder, k)
    assert result["status"] == "error" and result["templates"] == ["tiger/S2"]
    assert "in the rules of template tiger/S2 (applied at line 1):" in result["error"] and "line 3:" in result["error"]
    task = prompt("agent", "error", path="encodings/encoding_1.lp", clingo_error=result["error"], from_template=True, names="tiger/S2")
    assert "The error is in the rules of a template (tiger/S2)" in task and "cat templates/<id>.lp" in task


def decomposed_folder(folder, tests):
    """The folder with a decomposition of one subtask, S1, its template and its tests."""
    from core.decomposer import Decomposition
    from core.validate import read_test
    s1 = Subtask("S1", "the nodes reached from the origin", "", ["link/2", "origin/1"], ["reached/1"], code=S1)
    decomposition = Decomposition([s1], ["reach/1"])
    folder.save_decomposition(decomposition)
    folder.save_template(s1, template_text(s1), {})
    s1.tests = [read_test(t) for t in tests]
    folder.save_tests(s1)
    return decomposition, s1


def test_a_final_encoding_that_does_not_run_is_put_on_no_subtask(folder, monkeypatch):
    decomposition, _ = decomposed_folder(folder, [])
    agent = Agent(folder, FakeLLM(codes=[]))
    broken, right = folder.add_encoding(BROKEN, {"phase": "final"}), folder.add_encoding(FINAL, {"phase": "final"})
    results = iter([(broken, {"status": "error", "error": "syntax", "instances": {}}), (right, {"status": "correct"})])
    monkeypatch.setattr(agent, "written", lambda *a: next(results))
    monkeypatch.setattr(agent, "blame", lambda *a: pytest.fail("blamed after a clingo error"))
    assert agent.final(decomposition) == right
    assert [f["subtask"] for f in folder.failures("final")] == [None]


class BlamedLLM(FakeLLM):
    """The blamed subtask answers with its code and a test of its own; the test said wrong is corrected."""

    def __init__(self, extra=""):
        super().__init__()
        self.extra, self.tasks = extra, []

    def reply(self, messages, tools, think=None, schema=None):
        last, task = messages[-1].get("content", ""), messages[1]["content"]
        if "This step implements subtask S1" in task and messages[-1]["role"] == "user" and "First the analysis" not in last and not schema:
            self.tasks.append(task)
            return {"role": "assistant", "content": asp(S1, "reachability") + self.extra}
        if messages[0]["content"].startswith("You write the tests") and "Its developer says" in last:
            return {"role": "assistant", "content": '<tests>[{"case": "fixed", "facts": "origin(a). link(a,b).", "answers": ["reached(a) reached(b)"]}]</tests>'}
        return super().reply(messages, tools, think, schema)


def test_a_blamed_subtask_starts_from_its_code_and_the_run_and_adds_the_case_its_tests_miss(folder):
    from core import runner
    _, s1 = decomposed_folder(folder, [{"case": "a path", "facts": "origin(a). link(a,b).", "answers": ["reached(a) reached(b)"]}])
    llm = BlamedLLM('\n<tests>[{"case": "a cycle", "facts": "origin(a). link(a,b). link(b,a).", "answers": ["reached(a) reached(b)"]}]</tests>')
    agent = Agent(folder, llm)
    k = folder.add_encoding(FINAL, {"phase": "final"})
    result = runner.run_encoding(folder, k)
    assert agent.implement(s1, llm, agent.blamed_fields(k, result, s1, "the agent put it there"))
    task = llm.tasks[0]
    assert 'applied this template with __apply_template__("tiger/S1", (link, edge), (origin, start), (reached, reach)).' in task
    assert "(the agent put it there)" in task and "Your last code for it" in task and "reached(Y) :- reached(X)" in task
    assert [t["case"] for t in folder.tests("S1")] == ["a path", "a cycle"]


def test_a_test_said_wrong_is_checked_again_by_the_test_generator(folder):
    _, s1 = decomposed_folder(folder, [{"case": "wrong", "facts": "origin(a). link(a,b).", "answers": ["reached(a)"]}])
    llm = BlamedLLM("\n<wrong_test>wrong: b is reached from a</wrong_test>")
    assert Agent(folder, llm).implement(s1, llm)
    assert '("wrong_test")' in llm.tasks[0]
    assert folder.tests("S1")[0]["answers"] == [["reached(a)", "reached(b)"]] and not folder.failures()
    assert list((folder.path / "conversations").glob("*_tests_S1_check.json"))


def test_the_direct_task_does_not_ask_to_search_again_what_gave_nothing(folder):
    agent = Agent(folder, FakeLLM())
    assert "Find the templates you need with search_templates" in agent.code_text("ANALYZE")
    call = {"tool": "search_templates", "keywords": "graph, reachability"}
    path = folder.save_conversation("code", [{"role": "assistant", "content": json.dumps(call)}])
    folder.add_encoding(WRONG, {"phase": "direct", "conversation": path, "templates": []})
    task = agent.code_text("DEBUG")
    assert "Find the templates" not in task and "(keywords: graph, reachability)" in task
    folder.add_encoding(WRONG, {"phase": "direct", "conversation": path, "templates": ["@dumbo/reachability"]})
    assert "keywords" not in agent.code_text("DEBUG")


def test_the_skills_are_listed_in_the_system_prompt_and_read_with_a_tool(folder):
    from core.llm import prompt, skills
    found = skills()
    assert "fix-clingo-errors" in found and all(description and text for description, text in found.values())
    system = prompt("agent")
    assert all(f"- {name}: {description}" in system for name, (description, _) in found.items())
    assert "Fixing a clingo error" not in system  # the procedure itself only with read_skill
    tools = Tools(folder, FakeLLM(), [])
    assert "read_skill" in [t["function"]["name"] for t in tools.specs()]
    assert tools("read_skill", {"skill": "fix-clingo-errors"}).startswith("Fixing a clingo error, step by step")
    assert tools("read_skill", {"skill": "nothing"}).startswith("there is no skill nothing (the skills: ")


def test_the_skills_of_a_state(folder):
    from core.agent import error_skills, procedure_text, run_skills, state_of, subtask_error_skills
    slow = {"status": "wrong", "instances": {"a": {"errors": ["the grounding takes more than 30 s: ..."]}, "b": {"errors": ["wrong"]}}}
    assert run_skills(slow) == ["reduce-grounding", "debug-wrong-results"] and run_skills({"status": "error"}) == []
    assert state_of(run_skills(slow), "WRITE") == "GROUND" and state_of(["debug-wrong-results"], "WRITE") == "DEBUG"
    assert state_of([], "WRITE") == "WRITE"
    assert error_skills({"error": "line 3: error: unsafe variables in: ..."}) == ["fix-clingo-errors"]
    assert error_skills({"error": "x", "templates": ["tiger/S2"]}) == ["fix-clingo-errors", "apply-templates"]
    assert error_skills({"error": "these __apply_template__ calls are not ended by a full stop ..."}) == ["apply-templates"]
    assert subtask_error_skills(["you must define reached/1"]) == [] and subtask_error_skills(["the code does not parse: x"]) == ["fix-clingo-errors"]
    assert procedure_text(["nothing"]) == "" and procedure_text(["write-encoding"]).startswith("Writing an encoding, step by step")


def events(folder, kind):
    return [e for e in (json.loads(line) for line in (folder.path / "history.jsonl").read_text().splitlines()) if e["kind"] == kind]


def test_analyze_then_write_in_one_conversation_with_the_procedure_in_the_task(folder):
    assert Agent(folder, FakeLLM()).solve() == 1
    assert [e["text"] for e in events(folder, "state")] == ["direct: ANALYZE", "direct: WRITE (analysis in notes/direct.md)", "direct: DONE"]
    assert (folder.path / "notes" / "direct.md").read_text().startswith("## Input")
    saved = json.loads(sorted((folder.path / "conversations").glob("*_code.json"))[-1].read_text())
    users = [m["content"] for m in saved if m["role"] == "user"]
    assert "First the analysis: do not write the code yet" in users[0] and "This step writes the encoding" in users[0]
    assert users[1].startswith("Write the code now") and "Writing an encoding, step by step" in users[1]
    assert "read_skill" not in users[1] and folder.encoding_info(1)["state"] == "WRITE"


class NoSectionsLLM(FakeLLM):
    """An analysis without its sections, at first."""

    def agent(self, messages):
        if "First the analysis" in messages[-1].get("content", ""):
            return {"role": "assistant", "content": "It is reachability."}
        if "Your analysis lacks the sections" in messages[-1].get("content", ""):
            return {"role": "assistant", "content": ANALYSIS}
        return super().agent(messages)


def test_an_analysis_without_its_sections_is_asked_again_once(folder):
    assert Agent(folder, NoSectionsLLM()).solve() == 1
    assert "Input, Output, Choices, Derived, Conditions, Plan: asked again" in events(folder, "state")[1]["text"]
    assert (folder.path / "notes" / "direct.md").read_text().startswith("## Input")


def test_after_wrong_results_debug_and_after_a_clingo_error_fix_with_their_procedures(folder):
    assert Agent(folder, FakeLLM(codes=[WRONG, BROKEN, RIGHT], keep_fixing=True)).solve() == 3
    assert [folder.encoding_info(k)["state"] for k in (1, 2, 3)] == ["WRITE", "DEBUG", "FIX"]
    debug = folder.read(folder.encoding_info(2)["conversation"])
    task = next(m["content"] for m in debug if m["role"] == "user")
    assert "Your analysis of this step is in notes/direct.md" in task and "Finding why an encoding is wrong, step by step" in task
    assert "First the analysis" not in task and "runs but gives wrong results" in task
    fix = (folder.path / folder.encoding_info(3)["conversation"]).read_text()
    assert "Fixing a clingo error, step by step" in fix and "Fix the error, changing only what it needs" in fix

def test_a_subtask_blamed_for_a_run_too_large_starts_in_ground(folder):
    from core import runner
    _, s1 = decomposed_folder(folder, [{"case": "a path", "facts": "origin(a). link(a,b).", "answers": ["reached(a) reached(b)"]}])
    llm = BlamedLLM()
    agent = Agent(folder, llm)
    k = folder.add_encoding(FINAL, {"phase": "final"})
    result = runner.run_encoding(folder, k)
    assert agent.implement(s1, llm, agent.blamed_fields(k, result, s1, "it makes most of the ground rules"), ["reduce-grounding"])
    assert "Shrinking the grounding, step by step" in llm.tasks[0] and "First the analysis" not in llm.tasks[0]
    assert [e["text"] for e in events(folder, "state")] == ["S1: GROUND", "S1: DONE"]
