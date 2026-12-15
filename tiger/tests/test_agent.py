"""The agent with a scripted LLM: what each action writes in the folder."""

import json
import shutil
from pathlib import Path

import pytest

from tiger import attempts, checks, mutants
from tiger.agent import Agent
from tiger.llm import Settings
from tiger.node import Node, init

DEMO = Path(__file__).parent.parent / "demo" / "hamiltonian"


class Scripted:
    """An LLM that gives the answers it was given, in order, and keeps the questions."""

    def __init__(self, *answers: dict):
        self.answers = list(answers)
        self.questions: list[str] = []
        self.settings = Settings(model="scripted", url="")

    def ask(self, conversation, text, schema, progress=None, system=None, action=None):
        if system is not None and not conversation.messages:
            conversation.messages.append({"role": "system", "content": system})
        conversation.messages.append({"role": "user", "content": text})
        self.questions.append(text)
        answer = self.answers.pop(0)
        conversation.messages.append({"role": "assistant", "content": json.dumps(answer)})
        return answer


@pytest.fixture
def guess(tmp_path) -> Node:
    shutil.copytree(DEMO / "sub" / "guess", tmp_path / "guess", ignore=shutil.ignore_patterns("attempts*", "solution.lp"))
    return Node(tmp_path / "guess")


GOOD = "{ cycle(X,Y) : edge(X,Y) } = 1 :- node(X).\n:- node(Y), #count { X : cycle(X,Y) } != 1.\n"


def test_encode_records_an_attempt(guess):
    llm = Scripted({"reason": "choice and counts", "code": "```asp\n" + GOOD + "```"})
    report = Agent(llm).encode(guess, hint="keep it short")
    assert [a.number for a in report.tried] == [1] and report.tried[0].passed == 2
    assert guess.solution == GOOD and checks.status(guess) == "solved"
    info = report.tried[0].info
    assert info["action"] == "encode" and info["hint"] == "keep it short" and info["conversation"] == "conversations/001-encode.json"
    saved = json.loads((guess.path / info["conversation"]).read_text())
    assert saved["messages"][0]["role"] == "system" and "keep it short" in saved["messages"][1]["content"]
    assert (guess.path / "conversations" / ".gitignore").read_text() == "*\n"
    assert "Examples" in llm.questions[0] and "@dumbo/" in llm.questions[0]


def test_a_program_that_does_not_run_is_fixed(guess):
    llm = Scripted({"reason": "first", "code": "cycle(X,Y) :- edge(X,Y)"},  # no final dot
                   {"reason": "fixed", "code": GOOD})
    report = Agent(llm, fixes=2).encode(guess)
    assert [a.info["action"] for a in report.tried] == ["encode", "fix"]
    assert report.tried[1].info["from"] == 1 and report.tried[1].passed == 2
    assert "syntax error" in llm.questions[1]


def test_fixes_are_limited(guess):
    llm = Scripted(*[{"reason": "", "code": "p(X)."}] * 3)  # unsafe, every time
    report = Agent(llm, fixes=1).encode(guess)
    assert len(report.tried) == 2 and len(llm.answers) == 1


def test_refine_starts_from_the_current_solution(guess):
    guess.write_solution("{ cycle(X,Y) : edge(X,Y) }.\n")  # accepts too much
    llm = Scripted({"reason": "add the counts", "code": GOOD})
    report = Agent(llm).refine(guess)
    assert report.tried[0].info["from"] == 1  # the hand-written solution became attempt 1
    assert "Current solution (attempt 1)" in llm.questions[0] and "fail" in llm.questions[0]


SUB = {"name": "deg", "title": "Degrees", "description": "One in, one out.", "input": ["node/1", "edge/2"],
       "output": ["cycle/2"], "examples": [
           {"name": "tri", "input": "node(1..3). edge(1,2). edge(2,3). edge(3,1).",
            "expect": {"contains": ["cycle(1,2). cycle(2,3). cycle(3,1)."], "models": 1}},
           {"name": "stuck", "input": "node(1..2). edge(1,2).", "expect": {"sat": False, "contains": []}}]}


def test_decompose_writes_subproblems(tmp_path):
    root = init(tmp_path / "r", "R", ["node/1", "edge/2"], ["cycle/2"])
    bad = dict(SUB, name="Deg", examples=[dict(SUB["examples"][0], expect={"sat": False, "models": 1})])
    llm = Scripted({"reason": "r", "plan": "p", "subproblems": [bad]},
                   {"reason": "split", "plan": "apply tiger/deg", "subproblems": [SUB]})
    report = Agent(llm).decompose(root)
    assert "lowercase" in llm.questions[1] and "contradict" in llm.questions[1]
    [child] = report.created
    assert child.template_name == "tiger/deg" and child.inputs == ["node/1", "edge/2"]
    assert [e.name for e in child.examples] == ["stuck", "tri"]
    assert (child.path / "examples" / "stuck.expect.yaml").read_text() == "sat: false\n"
    assert "## Decomposition into deg" in root.attempts and "apply tiger/deg" in root.attempts


def test_decompose_keeps_existing_subproblems(tmp_path):
    root = init(tmp_path / "r", "R", ["node/1", "edge/2"], ["cycle/2"])
    init(root.path / "sub" / "deg", "Mine", ["a/1"], [])
    report = Agent(Scripted({"reason": "", "plan": "", "subproblems": [SUB]})).decompose(root)
    assert report.created == [] and "exists already" in report.lines[0]
    assert Node(root.path / "sub" / "deg").title == "Mine"


def test_examples_are_added_never_replaced(guess):
    new = {"name": "loop", "input": "node(1). edge(1,1).", "expect": {"contains": ["cycle(1,1)."]}}
    old = {"name": "forced", "input": "node(9).", "expect": {"sat": True}}
    report = Agent(Scripted({"reason": "self loop", "examples": [new, old]})).examples(guess)
    assert [e.name for e in guess.examples] == ["forced", "loop", "two_loops"]
    assert (guess.path / "examples" / "forced.in.lp").read_text().startswith("node(1..3)")
    assert "1 new examples of 2" in report.lines


def test_step_chooses_and_acts(guess):
    llm = Scripted({"action": "encode", "reason": "small", "hint": "use a choice rule"},
                   {"reason": "", "code": GOOD})
    report = Agent(llm).step(guess)
    assert report.lines == ["chose encode"] and report.then.action == "encode"
    assert "use a choice rule" in llm.questions[1]
    assert Agent(Scripted()).step(guess).lines == ["chose done"]  # solved: no LLM call


def test_step_on_a_subproblem(tmp_path):
    shutil.copytree(DEMO, tmp_path / "h", ignore=shutil.ignore_patterns("attempts*"))
    root = Node(tmp_path / "h")
    (root.path / "sub" / "guess" / "solution.lp").unlink()
    assert Agent.choices(root) == ["child:guess", "refine", "decompose", "examples"]
    llm = Scripted({"action": "child:guess", "reason": "", "hint": ""},
                   {"action": "encode", "reason": "", "hint": ""},
                   {"reason": "", "code": GOOD})
    report = Agent(llm).step(root)
    assert report.then.node.template_name == "tiger/guess" and report.then.then.action == "encode"
    assert checks.status(root) == "solved" and attempts.current(Node(root.path / "sub" / "guess")).number == 1


def test_examples_with_errors_can_be_rewritten(guess):
    (guess.path / "examples" / "forced.expect.yaml").write_text("sat: false\nmodels: 1\n")  # contradiction
    assert Agent.broken_examples(guess) == {"forced"}
    fixed = {"name": "forced", "input": "node(1..3). edge(1,2). edge(2,3). edge(3,1).", "expect": {"models": 1}}
    Agent(Scripted({"reason": "fix", "examples": [fixed]})).examples(guess)
    assert (guess.path / "examples" / "forced.expect.yaml").read_text() == "models: 1\n"
    assert Agent.broken_examples(guess) == set()


def test_untested_constraints_are_reviewed_once(guess):
    weak = GOOD + ":- cycle(X,X).\n"  # no example has a self loop: no example tests it
    guess.write_solution(weak)
    assert mutants.untested(guess) == ["#false :- cycle(X,X)."]
    assert Agent.choices(guess) == ["done", "examples"]
    llm = Scripted({"reason": "test the self loop", "action": "examples", "hint": "a node with only a self loop"},
                   {"reason": "self loop", "examples": [{"name": "self", "input": "node(1). edge(1,1).",
                                                        "expect": {"sat": False}}]})
    report = Agent(llm).step(guess)
    assert report.then.action == "examples" and "Constraints no example tests" in llm.questions[0]
    assert "## Reviewed attempt 1: examples" in guess.attempts
    assert mutants.untested_cached(guess) == []  # the new example tests it
    assert Agent.choices(guess) == ["done"]


def test_review_happens_once_per_attempt(guess):
    guess.write_solution(GOOD + ":- cycle(X,X).\n")
    Agent(Scripted({"reason": "redundant but harmless", "action": "done", "hint": ""})).step(guess)
    assert "## Reviewed attempt 1: done" in guess.attempts
    assert Agent.choices(guess) == ["done"] and Agent(Scripted()).step(guess).lines == ["chose done"]
    assert (guess.path / "attempts" / "001" / "mutants.json").exists()


def test_a_solved_node_is_done_whatever_its_subproblems(tmp_path):
    shutil.copytree(DEMO, tmp_path / "h", ignore=shutil.ignore_patterns("attempts*"))
    root = Node(tmp_path / "h")
    guess = Node(root.path / "sub" / "guess")
    guess.write_solution(GOOD + ":- cycle(X,X).\n")
    assert checks.status(root) == "solved" and Agent.choices(root) == ["done"]  # the root itself is fine
    (root.path / "solution.lp").unlink()  # not solved: its subproblems are looked at, guess has to be reviewed
    assert "child:guess" in Agent.choices(root)
