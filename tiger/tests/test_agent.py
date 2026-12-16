"""The agent with a scripted LLM: what each action writes in the folder."""

import json
import shutil
from pathlib import Path

import pytest

from tiger import attempts, checks, mutants, state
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


APPLY_DEG = '__apply_template__("tiger/deg").\n#show cycle/2.\n'


def test_decompose_writes_subproblems(tmp_path):
    root = init(tmp_path / "r", "R", ["node/1", "edge/2"], ["cycle/2"])
    bad = dict(SUB, name="Deg", examples=[dict(SUB["examples"][0], expect={"sat": False, "models": 1})])
    llm = Scripted({"reason": "r", "subproblems": [bad], "code": APPLY_DEG},
                   {"reason": "degrees are a general problem", "subproblems": [SUB], "code": APPLY_DEG})
    report = Agent(llm).decompose(root)
    assert "lowercase" in llm.questions[1] and "contradict" in llm.questions[1]
    [child] = report.created
    assert child.template_name == "tiger/deg" and child.inputs == ["node/1", "edge/2"]
    assert [e.name for e in child.examples] == ["stuck", "tri"]
    assert (child.path / "examples" / "stuck.expect.yaml").read_text() == "sat: false\n"
    assert "## Decomposition into deg" in root.attempts and "degrees are a general problem" in root.attempts
    # the code is the solution of the node already: it waits for its subproblem
    assert root.solution == APPLY_DEG and report.tried[0].info["action"] == "decompose"
    assert checks.status(root) == "decomposed"


def test_decompose_keeps_existing_subproblems(tmp_path):
    root = init(tmp_path / "r", "R", ["node/1", "edge/2"], ["cycle/2"])
    init(root.path / "sub" / "deg", "Mine", ["a/1"], [])
    report = Agent(Scripted({"reason": "", "subproblems": [SUB], "code": APPLY_DEG})).decompose(root)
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
    llm = Scripted({"action": "solve", "reason": "small", "hint": "use a choice rule"},
                   {"reason": "", "code": GOOD})
    report = Agent(llm).step(guess)
    assert report.lines == ["chose solve"] and report.then.action == "encode"  # no solution yet: from scratch
    assert "use a choice rule" in llm.questions[1]
    llm = Scripted({"reason": "every requirement is tested", "examples": []})  # solved: the text is looked at once
    assert Agent(llm).step(guess).lines == ["chose examples"] and "requirement by requirement" in llm.questions[0]
    assert Agent.TEXT_REVIEWED in guess.attempts and state.load(guess).text_reviewed
    assert Agent(Scripted()).step(guess).lines == ["chose done"]  # then done: no LLM call


def test_step_on_a_subproblem(tmp_path):
    shutil.copytree(DEMO, tmp_path / "h", ignore=shutil.ignore_patterns("attempts*"))
    root = Node(tmp_path / "h")
    (root.path / "sub" / "guess" / "solution.lp").unlink()
    assert [c.path.name for c in Agent.pending(root)] == ["guess"]
    llm = Scripted({"action": "solve", "reason": "", "hint": ""},  # the subproblem comes first: no question on root
                   {"reason": "", "code": GOOD})
    report = Agent(llm).step(root)
    assert report.lines == ["chose child guess"] and "the subproblem guess comes first" in report.reason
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
    state.update(guess, lambda s: setattr(s, "text_reviewed", True))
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
    state.update(guess, lambda s: setattr(s, "text_reviewed", True))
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
    assert [c.path.name for c in Agent.pending(root)] == ["guess"]


def test_malformed_examples_are_reported():
    problems = Agent.example_problems([
        {"name": "Bad", "input": "p(1).", "expect": {"sat": True}},
        {"name": "facts", "input": "p(1).", "expect": {"contains": ["a(."]}},
        {"name": "brave", "input": "p(1).", "expect": {"brave": "b(."}},
        {"name": "empty", "input": "p(1).", "expect": {"contains": []}},
        {"name": "malformed", "input": "p(1).", "expect": {"models": "many"}},
    ])
    assert problems[0] == "example Bad: the name must be lowercase letters, digits and _"
    assert problems[1].startswith("example facts: not a set of facts") and problems[2].startswith("example brave: not a")
    assert problems[3:] == ["example empty: no expectations",
                            "example malformed: expect: models must be a number or {min: N, max: M}"]


def test_malformed_decompositions_are_reported():
    subs = [dict(SUB, name="x", input=["bad"]), dict(SUB, name="x", output=["Q/1"])]
    assert Agent.decomposition_problems(None, {"subproblems": subs, "code": '__apply_template__("tiger/x").'}) == [
        "x: input: not a predicate signature (name/arity): 'bad'", "x: two subproblems with this name",
        "x: output: not a predicate signature (name/arity): 'Q/1'"]
    assert Agent.decomposition_problems(None, {"subproblems": []}) == []  # a decision not to decompose


def test_a_decomposition_with_a_wrong_subproblem_is_not_written(tmp_path):
    root = init(tmp_path / "r", "R", ["node/1", "edge/2"], ["cycle/2"])
    seen = []
    code = APPLY_DEG + '__apply_template__("tiger/Bad").\n'
    report = Agent(Scripted({"reason": "r", "subproblems": [SUB, dict(SUB, name="Bad")], "code": code}),
                   progress=seen.append, fixes=0).decompose(root)
    assert report.created == [] and not root.children  # its code would apply a template that does not exist
    assert "not written: Bad: the name must be lowercase letters, digits and _" in report.lines
    assert seen  # the agent says what it is doing


def test_a_wrong_example_of_a_subproblem_is_left_out(tmp_path):
    root = init(tmp_path / "r", "R", ["node/1", "edge/2"], ["cycle/2"])
    bad = {"name": "empty", "input": "node(1).", "expect": {}}
    sub = dict(SUB, examples=SUB["examples"] + [bad])
    report = Agent(Scripted({"reason": "r", "subproblems": [sub], "code": APPLY_DEG}), fixes=0).decompose(root)
    assert [c.path.name for c in report.created] == ["deg"]
    assert "left out: deg: example empty: no expectations" in report.lines
    assert not (root.path / "sub" / "deg" / "examples" / "empty.in.lp").exists()


def test_refine_and_compose_need_something_to_start_from(tmp_path, guess):
    with pytest.raises(ValueError, match="has no solution to refine"):
        Agent(Scripted()).refine(guess)
    with pytest.raises(ValueError, match="has no subproblems to compose"):
        Agent(Scripted()).compose(guess)
    shutil.copytree(DEMO, tmp_path / "h", ignore=shutil.ignore_patterns("attempts*"))
    root = Node(tmp_path / "h")
    code = root.solution
    report = Agent(Scripted({"reason": "apply both", "code": code})).compose(root)
    assert report.tried[0].info["action"] == "compose" and report.tried[0].passed == 3


def test_choices_of_a_leaf_with_a_solution(guess):
    guess.write_solution("#show cycle/2.\n")
    assert Agent.choices(guess) == ["solve", "decompose", "examples"]


def test_solve_fixes_a_solution_composes_subproblems_or_encodes(tmp_path, guess):
    calls = []
    agent = Agent(Scripted())
    agent.refine, agent.compose, agent.encode = (lambda n, h="": calls.append("refine"),
                                                 lambda n, h="": calls.append("compose"),
                                                 lambda n, h="": calls.append("encode"))
    agent.solve(guess)
    guess.write_solution("#show cycle/2.\n")
    agent.solve(guess)
    shutil.copytree(DEMO, tmp_path / "h", ignore=shutil.ignore_patterns("attempts*"))
    (tmp_path / "h" / "solution.lp").unlink()
    agent.solve(Node(tmp_path / "h"))
    assert calls == ["encode", "refine", "compose"]


def test_the_decomposer_may_decline(tmp_path):
    root = init(tmp_path / "r", "R", ["node/1", "edge/2"], ["cycle/2"])
    assert "decompose" in Agent.choices(root)
    report = Agent(Scripted({"reason": "one structure: encode it directly", "subproblems": [], "code": ""})).decompose(root)
    assert report.lines == ["no decomposition: one structure: encode it directly"] and not root.children
    assert "decompose" not in Agent.choices(root)  # not offered again...
    attempts.record(root, "#show cycle/2.\n", "manual")
    assert "decompose" in Agent.choices(root)  # ...until something else was tried


def test_the_code_of_a_decomposition_is_checked(tmp_path):
    root = init(tmp_path / "r", "R", ["size/1", "clue/4"], ["cell/4"])
    latin = dict(SUB, name="latin", input=["size/1", "given/3"], output=["value/3"])

    def problems(code):
        return Agent.code_problems(root, {"subproblems": [latin], "code": code})
    good = ('__apply_template__("tiger/latin", (given, first_clue), (value, first)).\n'
            '__apply_template__("tiger/latin", (given, second_clue), (value, second)).\n'
            'first_clue(R,C,A) :- clue(R,C,A,_).\nsecond_clue(R,C,B) :- clue(R,C,_,B).\n'
            'cell(R,C,A,B) :- first(R,C,A), second(R,C,B).\n')
    assert problems(good) == []
    assert problems("") == ["code: missing: the program of this node, applying the templates of the subproblems"]
    assert problems("a(.")[0].startswith("code: ")
    assert problems('__apply_template__("tiger/latin", (cell, first)).') == [
        'code: in "tiger/latin", (cell, first): cell is not an input or output of latin (given, size, value)']
    assert problems('__apply_template__("tiger/square").') == [
        'code: "tiger/square" is not a subproblem of this node (they are: "tiger/latin")',
        'code: the subproblem latin is never applied (__apply_template__("tiger/latin", ...))']
    assert problems('__apply_template__("tiger/latin", (value, f(1))).') == [
        'code: in "tiger/latin", a mapping is a pair of predicate names: (predicate of the subproblem, predicate here)']
    assert problems('__apply_template__("@dumbo/symmetric closure", (relation, a), (closure, b)).\n'
                    '__apply_template__("tiger/latin").') == []


def test_the_status_line_says_what_a_decomposition_waits_for(tmp_path):
    from tiger import context
    root = init(tmp_path / "r", "R", ["node/1", "edge/2"], ["cycle/2"])
    Agent(Scripted({"reason": "r", "subproblems": [SUB], "code": APPLY_DEG})).decompose(root)
    assert context.status_line(root).startswith(
        "the solution (attempt 1) applies subproblems not solved yet (tiger/deg): it cannot run until they are")
    assert [c.path.name for c in Agent.pending(root)] == ["deg"]


def test_a_decomposition_may_not_apply_a_hidden_template(tmp_path):
    root = init(tmp_path / "r", "R", ["node/1", "edge/2"], ["cycle/2"])
    text = (root.path / "problem.md").read_text()
    (root.path / "problem.md").write_text(text.replace("---\n", "---\nhide_templates: ['@dumbo/*']\n", 1))
    code = APPLY_DEG + '__apply_template__("@dumbo/reachable nodes", (start, s), (link, cycle), (reach, r)).\n'
    [problem] = Agent.code_problems(root, {"subproblems": [SUB], "code": code})
    assert problem.startswith('code: the template "@dumbo/reachable nodes", which is hidden in this tree')


def test_a_decline_with_a_program_is_an_encode_attempt(guess):
    report = Agent(Scripted({"reason": "one structure", "subproblems": [], "code": GOOD})).decompose(guess)
    assert report.tried[0].info["action"] == "encode" and report.tried[0].passed == 2
    assert guess.solution == GOOD and "decompose" not in Agent.choices(guess)


def test_a_declined_program_that_does_not_run_is_fixed(guess):
    llm = Scripted({"reason": "one structure", "subproblems": [], "code": "cycle(X,Y) :- node(X)."},
                   {"reason": "safe now", "code": GOOD})
    report = Agent(llm).decompose(guess)
    assert [a.info["action"] for a in report.tried] == ["encode", "fix"] and report.tried[-1].passed == 2
    assert "unsafe" in llm.questions[1]


def test_stuck_after_attempts_that_do_not_improve(guess):
    from tiger import context
    worse = "#show cycle/2."
    attempts.record(guess, worse, "encode")
    assert context.stuck(guess)[0] == 0 and context.stuck_text(guess) == ""
    attempts.record(guess, worse + "\n% again", "refine")
    attempts.record(guess, worse + "\n% and again", "refine")
    count, failing = context.stuck(guess)
    assert count == 2 and failing
    assert "## Stuck" in context.describe(guess) and "failing in all of them" in context.stuck_text(guess)
    attempts.record(guess, (DEMO / "sub" / "guess" / "solution.lp").read_text(), "refine")
    assert context.stuck(guess) == (0, [])


def test_a_new_example_the_solution_disputes_is_rechecked(guess):
    guess.write_solution(GOOD)
    assert checks.status(guess) == "solved"
    wrong = {"name": "pair", "input": "node(1..2). edge(1,2). edge(2,1).", "expect": {"models": 2}}
    right = dict(wrong, expect={"models": 1})
    llm = Scripted({"reason": "two nodes", "examples": [wrong]}, {"reason": "one way only", "examples": [right]})
    report = Agent(llm).examples(guess)
    assert "The solution's answer sets on it" in llm.questions[1] and "cycle(1,2). cycle(2,1)." in llm.questions[1]
    assert (guess.path / "examples" / "pair.expect.yaml").read_text() == "models: 1\n"
    assert "rechecked 1 disputed examples: 1 now agree with the solution" in report.lines
    assert checks.status(guess) == "solved"

    other = dict(wrong, name="pair2")
    report = Agent(Scripted({"reason": "", "examples": [other]}, {"reason": "it is two", "examples": [other]})) \
        .examples(guess)
    assert "kept against it: pair2" in report.lines[-1]
    assert "## Example pair2 kept against the solution" in guess.attempts


def test_no_recheck_when_the_solution_was_not_solved(guess):
    wrong = {"name": "pair", "input": "node(1..2). edge(1,2). edge(2,1).", "expect": {"models": 2}}
    llm = Scripted({"reason": "", "examples": [wrong]})
    Agent(llm).examples(guess)
    assert len(llm.questions) == 1


def test_the_thought_is_short_by_schema():
    from tiger.agent import CODE, THOUGHT_CHARS
    assert CODE["required"][0] == "thought" and CODE["properties"]["thought"]["maxLength"] == THOUGHT_CHARS


def test_an_example_kept_against_the_solution_can_be_corrected_later(guess):
    wrong = {"name": "forced", "input": "node(1..3). edge(1,2). edge(2,3). edge(3,1).", "expect": {"sat": False}}
    assert Agent.write_examples(guess, [wrong]) == 0  # a correct example is never replaced...
    state.update(guess, lambda s: setattr(s, "disputed", ["forced"]))
    assert Agent.disputed_names(guess) == {"forced"}
    assert Agent.write_examples(guess, [wrong]) == 1  # ...but one kept against the solution may be corrected
    assert (guess.path / "examples" / "forced.expect.yaml").read_text() == "sat: false\n"


def test_every_answer_has_short_free_text():
    from tiger.agent import CODE, DECOMPOSITION, EXAMPLES_SCHEMA, REASON_CHARS, THOUGHT_CHARS
    for schema in (CODE, DECOMPOSITION, EXAMPLES_SCHEMA):
        assert schema["required"][0] == "thought" and schema["properties"]["thought"]["maxLength"] == THOUGHT_CHARS
        assert schema["properties"]["reason"]["maxLength"] == REASON_CHARS


def test_new_examples_that_do_not_test_their_constraint_are_asked_again(guess):
    guess.write_solution(GOOD + ":- cycle(X,X).\n")
    state.update(guess, lambda s: setattr(s, "text_reviewed", True))
    useless = {"name": "useless", "input": "node(1..2). edge(1,1).", "expect": {"sat": False}}  # no answer set anyway
    useful = {"name": "self", "input": "node(1). edge(1,1).", "expect": {"sat": False}}  # only the constraint rejects it
    llm = Scripted({"thought": "", "reason": "a self loop", "examples": [useless]},
                   {"thought": "", "reason": "change one thing", "examples": [useful]})
    report = Agent(llm).examples(guess)
    assert "still tested by no example" in llm.questions[1] and "#false :- cycle(X,X)." in llm.questions[1]
    assert report.lines[-1] == "1 more examples; still tested by no example: 0 of 1"
    assert Agent.STILL_UNTESTED not in guess.attempts


def test_a_stuck_node_may_ask_a_human_and_then_waits(guess, monkeypatch):
    import os
    import time
    from tiger import context
    guess.write_solution("#show cycle/2.\n")
    monkeypatch.setattr(context, "stuck", lambda n: (3, ["forced"]))
    assert Agent.choices(guess)[-1] == "ask" and "the last 3 attempts did not improve" in Agent.ask_reasons(guess)[0]
    llm = Scripted({"reason": "the example looks wrong", "action": "ask", "hint": ""},
                   {"thought": "", "blocker": "example", "question": "Is forced right?", "evidence": "a triangle"})
    report = Agent(llm).step(guess)
    assert report.then.action == "ask" and "the last 3 attempts did not improve" in llm.questions[1]
    question = (guess.path / "question.md").read_text()
    assert "What blocks it: example\n\nIs forced right?" in question and "## Evidence\n\na triangle" in question
    assert Agent.waiting_in(guess).path == guess.path
    assert Agent(Scripted()).step(guess).lines == ["chose wait"]  # no LLM call while it waits
    example = next((guess.path / "examples").glob("*.expect.yaml"))
    later = time.time() + 5
    os.utime(example, (later, later))  # a human changed an example: that answers it
    assert not Agent.waiting(guess) and not (guess.path / "question.md").exists()
    assert "## Question answered: the text or the examples were changed" in guess.attempts


def test_the_model_may_correct_its_own_examples_that_the_solution_fails(tmp_path):
    from tiger import context
    shutil.copytree(DEMO, tmp_path / "demo", ignore=shutil.ignore_patterns("attempts*", "conversations"))
    root = Node(tmp_path / "demo")
    sub = Node(root.path / "sub" / "guess")
    sub.write_solution(GOOD)
    names = {e.name for e in sub.examples}
    assert context.model_written(sub) == names  # a subproblem's examples are the model's (its decomposition)
    passing = next(iter(names))
    other = {"name": passing, "input": "node(1). edge(1,1).", "expect": {"sat": False}}
    assert Agent.write_examples(sub, [other]) == 0  # one the solution passes stays
    wrong = {"name": "wrong", "input": "node(1). edge(1,1).", "expect": {"sat": False}}
    assert Agent.write_examples(sub, [wrong]) == 1
    sub.write_solution("{ cycle(X,Y) : edge(X,Y) }.\n")  # now it fails "wrong": the model may correct it
    fixed = dict(wrong, expect={"sat": True})
    assert Agent.write_examples(sub, [fixed]) == 1 and "sat: true" in (sub.path / "examples/wrong.expect.yaml").read_text()
    assert "may be wrong" in context.describe(sub)

    human = next(e.name for e in root.examples)
    root.write_solution("#show cycle/2.\n")  # fails the human's examples: they are never replaced
    assert Agent.write_examples(root, [dict(wrong, name=human)]) == 0
    assert Agent.write_examples(root, [wrong]) == 1 and context.model_written(root) == {"wrong"}
    assert "a fact, checked by tiger" in context.describe(root)



def test_a_subproblem_comes_with_a_few_examples_by_schema():
    from tiger.agent import SUBPROBLEM
    assert SUBPROBLEM["properties"]["examples"]["minItems"] == 3


def test_a_subproblem_reads_the_parents_predicates_in_the_parents_format(tmp_path):
    root = init(tmp_path / "r", "R", ["size/1", "edge/2"], ["far/1"],
                "- `size(N)`: the nodes are `1..N`.\n- `edge(A,B)`: an edge.\n")
    for name, facts in (("a", "size(3). edge(1,2). edge(2,3)."), ("b", "size(3). edge(1,2). edge(1,3).")):
        (root.path / "examples" / f"{name}.in.lp").write_text(facts + "\n")
        (root.path / "examples" / f"{name}.expect.yaml").write_text("all: ['far(3).']\n")
    sub = {"name": "ecc", "title": "Eccentricity", "description": "The farthest node.", "input": ["size/1", "edge/2"],
           "output": ["far/1"], "examples": [
               {"name": "list", "input": "size(1). size(2). edge(1,2).", "expect": {"all": ["far(2)."]}},
               {"name": "count", "input": "size(3). edge(1,2). edge(2,3).", "expect": {"all": ["far(3)."]}}]}
    code = '__apply_template__("tiger/ecc").\n'
    llm = Scripted({"reason": "r", "subproblems": [sub], "code": code})
    report = Agent(llm, fixes=0).decompose(root)
    assert any("left out: ecc: example list: it has 2 facts of size" in line for line in report.lines), report.lines
    [child] = report.created
    assert [e.name for e in child.examples] == ["count"]
    assert "- `size(N)`: the nodes are `1..N`." in child.description and "- `edge(A,B)`: an edge." in child.description
    # the conversation is saved where it belongs, not under the name of a subproblem
    assert not (root.path / "ecc").exists() and list((root.path / "conversations").glob("*-decompose.json"))


def test_a_renamed_predicate_is_said_so_in_the_subproblems_text(tmp_path):
    root = init(tmp_path / "r", "R", ["link/2"], ["far/1"], "- `link(A,B)`: a link.\n")
    sub = {"name": "ecc", "title": "E", "description": "Farthest.", "input": ["edge/2"], "output": ["far/1"],
           "examples": [{"name": "one", "input": "edge(1,2).", "expect": {"all": ["far(2)."]}}]}
    code = '__apply_template__("tiger/ecc", (edge, link)).\n'
    [child] = Agent(Scripted({"reason": "r", "subproblems": [sub], "code": code}), fixes=0).decompose(root).created
    assert "- `link(A,B)`: a link. (here `edge`, the parent's `link`)" in child.description


def test_a_subproblem_may_take_another_shape_through_a_derived_predicate_and_a_rename(tmp_path):
    root = init(tmp_path / "r", "R", ["size/1"], ["far/1"], "- `size(N)`: the nodes are `0..N-1`.\n")
    for name, facts in (("a", "size(2)."), ("b", "size(3).")):
        (root.path / "examples" / f"{name}.in.lp").write_text(facts + "\n")
    sub = {"name": "last", "title": "L", "description": "The largest node.", "input": ["node/1"], "output": ["far/1"],
           "examples": [{"name": "two", "input": "node(0). node(1).", "expect": {"all": ["far(1)."]}}]}
    code = 'item(I) :- size(N), I = 0..N-1.\n__apply_template__("tiger/last", (node, item)).\n'
    answer = {"reason": "r", "subproblems": [sub], "code": code}
    assert Agent.decomposition_problems(root, answer) == []
    [child] = Agent(Scripted(answer), fixes=0).decompose(root).created
    assert [e.name for e in child.examples] == ["two"] and "size(N)" not in child.description


class BySample(Scripted):
    """An LLM whose answer depends on the sample the conversation is (asked at once, in threads)."""

    def __init__(self, by_sample: dict[int, dict]):
        super().__init__()
        self.by_sample = by_sample

    def ask(self, conversation, text, schema, progress=None, system=None, action=None):
        conversation.messages.append({"role": "user", "content": text})
        answer = self.by_sample[conversation.sample]
        conversation.messages.append({"role": "assistant", "content": json.dumps(answer)})
        return answer


def test_samples_are_asked_at_once_and_the_best_is_the_solution(guess):
    worse = "{ cycle(X,Y) : edge(X,Y) }.\n"
    llm = BySample({0: {"reason": "too loose", "code": worse}, 1: {"reason": "right", "code": GOOD},
                    2: {"reason": "right too", "code": GOOD + "% again\n"}})
    report = Agent(llm, samples=3).encode(guess)
    assert [a.passed for a in report.tried] == [1, 2]  # the third is not recorded: the second passes all
    assert guess.solution == GOOD and "an earlier sample passes every example" in report.lines[0]
    names = sorted(f.name for f in (guess.path / "conversations").glob("*.json"))
    assert names == ["001-encode.json", "002-encode.json", "003-encode.json"]
    assert report.tried[1].info["conversation"] == "conversations/002-encode.json"


def test_seeds_differ_between_samples():
    from tiger.llm import Conversation
    assert Conversation(sample=2).sample == 2 and Conversation().sample == 0


# extract: the Hamiltonian cycle written directly, with a connectivity check that looks only two steps ahead
DEGREE = GOOD
REACH = ("first(X) :- X = #min { Y : node(Y) }.\nreached(X) :- first(X).\nreached(Y) :- first(X), cycle(X,Y).\n"
         "reached(Z) :- first(X), cycle(X,Y), cycle(Y,Z).\n:- node(X), not reached(X).\n")
SPLIT_CODE = '__apply_template__("tiger/degree").\n__apply_template__("tiger/reach").\n'


def part(name, inputs, outputs, code, examples):
    return {"name": name, "title": name, "description": name, "input": inputs, "output": outputs, "code": code,
            "examples": examples}


DEGREE_PART = part("degree", ["node/1", "edge/2"], ["cycle/2"], DEGREE, [
    {"name": "tri", "input": "node(1..3). edge(1,2). edge(2,3). edge(3,1).",
     "expect": {"contains": ["cycle(1,2). cycle(2,3). cycle(3,1)."], "models": 1}},
    {"name": "stuck", "input": "node(1..2). edge(1,2).", "expect": {"sat": False}}])
REACH_PART = part("reach", ["node/1", "cycle/2"], [], REACH, [
    {"name": "square", "input": "node(1..4). cycle(1,2). cycle(2,3). cycle(3,4). cycle(4,1).", "expect": {"sat": True}},
    {"name": "two", "input": "node(1..4). cycle(1,2). cycle(2,1). cycle(3,4). cycle(4,3).", "expect": {"sat": False}}])


@pytest.fixture
def stuck_root(tmp_path) -> Node:
    shutil.copytree(DEMO, tmp_path / "h", ignore=shutil.ignore_patterns("attempts*", "sub", "solution.lp"))
    root = Node(tmp_path / "h")
    for i in range(3):
        attempts.record(root, DEGREE + REACH + f"% try {i}\n", "refine")
    return root


def test_a_stuck_program_is_split_into_its_parts_with_their_rules(stuck_root):
    assert "extract" in Agent.choices(stuck_root)
    llm = Scripted({"reason": "guess and check", "subproblems": [DEGREE_PART, REACH_PART], "code": SPLIT_CODE})
    report = Agent(llm).extract(stuck_root)
    assert [c.path.name for c in report.created] == ["degree", "reach"]
    degree, reach = report.created
    assert degree.solution == DEGREE and attempts.current(degree).info["action"] == "extract"
    assert checks.status(degree) == "solved" and checks.status(reach) == "failing"  # the wrong part shows
    assert any("tiger/reach: its rules pass 1 of 2" in line and "wrong" in line for line in report.lines)
    assert stuck_root.solution == SPLIT_CODE and report.tried[0].info["action"] == "extract"
    assert "reach" in [c.path.name for c in Agent.pending(stuck_root)]  # degree too, for its review


def test_a_split_that_changes_the_program_is_asked_again(stuck_root):
    loose = dict(REACH_PART, code=REACH.replace(":- node(X), not reached(X).\n", ""))  # the check is lost
    llm = Scripted({"reason": "", "subproblems": [DEGREE_PART, loose], "code": SPLIT_CODE},
                   {"reason": "", "subproblems": [DEGREE_PART, REACH_PART], "code": SPLIT_CODE})
    report = Agent(llm).extract(stuck_root)
    assert "does not behave as the current program" in llm.questions[1]
    assert [c.path.name for c in report.created] == ["degree", "reach"]


def test_a_declined_split_is_not_offered_again_until_another_attempt(stuck_root):
    Agent(Scripted({"reason": "one concern", "subproblems": [], "code": ""})).extract(stuck_root)
    assert "extract" not in Agent.choices(stuck_root) and "## Extraction declined" in stuck_root.attempts


def test_a_probe_is_run_and_answered_before_the_code(guess):
    llm = Scripted({"reason": "", "code": "", "probe": {"program": "{ cycle(X,Y) : edge(X,Y) } = 1 :- node(X).",
                                                         "input": "forced"}},
                   {"reason": "", "code": "", "probe": {"program": "p(X) :- q(X).", "input": "q(1)."}},
                   {"reason": "now the code", "code": GOOD, "probe": {"program": "", "input": ""}})
    report = Agent(llm, probes=2).encode(guess)
    assert "Before you answer, you may run a program" in llm.questions[0]
    assert "answer set 1:" in llm.questions[1] and "cycle(" in llm.questions[1] and "Probes left: 1" in llm.questions[1]
    assert "p(1). q(1)." in llm.questions[2] and "No probes left" in llm.questions[2]
    assert report.tried[0].passed == 2


def test_probe_results():
    assert "no answer set" in Agent.run_probe(Node(DEMO / "sub" / "guess"), ":- node(1).", "forced")
    assert "error" in Agent.run_probe(Node(DEMO / "sub" / "guess"), "p(X).", "")


# the human's examples count first: a wrong example of the model does not override a right solution
WRONG_BY_MODEL = {"name": "unique", "input": "node(1..2). edge(1,2). edge(2,1). edge(1,1). edge(2,2).",
                  "expect": {"models": 1}}  # wrong: the two loops and the two self loops are both answers


@pytest.fixture
def disputed_root(tmp_path) -> Node:
    """The guess node as a root (its examples are the human's), solved, with a wrong example of the model kept
    against the solution."""
    shutil.copytree(DEMO / "sub" / "guess", tmp_path / "g", ignore=shutil.ignore_patterns("attempts*"))
    root = Node(tmp_path / "g")
    attempts.sync(root)
    assert Agent.write_examples(root, [WRONG_BY_MODEL]) == 1
    state.update(root, lambda s: setattr(s, "disputed", ["unique"]))
    return root


def test_the_humans_examples_count_first_for_the_best_attempt(disputed_root):
    right = disputed_root.solution
    fits_the_model = "cycle(X,Y) :- edge(X,Y), X != Y.\n"  # passes the wrong example and one of the human's
    a = attempts.record(disputed_root, fits_the_model, "refine")
    assert attempts.score(disputed_root, a) == (1, 2)
    assert attempts.score_of(disputed_root, checks.check_all(disputed_root, code=right)) == (2, 2)  # as many...
    assert disputed_root.solution == right  # ...but the human's come first
    assert attempts.best(disputed_root).code == right


def test_failing_only_disputed_examples_is_not_stuck_and_may_be_accepted(disputed_root):
    from tiger import context
    for i in range(3):  # attempts that do not improve
        attempts.record(disputed_root, disputed_root.solution + f"% {i}\n", "refine")
    assert context.only_disputed_fail(disputed_root) and context.stuck(disputed_root) == (0, [])
    assert Agent.choices(disputed_root) == ["done", "examples", "ask"]
    llm = Scripted({"reason": "the example is wrong: two answers exist", "action": "done", "hint": ""})
    report = Agent(llm).step(disputed_root)
    assert report.lines[-1] == "chose done" and Agent.accepted(disputed_root)
    assert "## Accepted attempt" in disputed_root.attempts
    assert Agent.decide(Agent(Scripted()), disputed_root).action == "done"  # no LLM call any more


def test_a_split_does_not_replace_a_solution_right_on_the_humans_examples(disputed_root):
    right = disputed_root.solution
    sub = dict(SUB, examples=SUB["examples"])
    llm = Scripted({"reason": "degrees", "subproblems": [sub], "code": APPLY_DEG})
    report = Agent(llm).decompose(disputed_root)
    assert disputed_root.solution == right and "it stays until the split" in report.lines[-1]
    assert report.tried[0].info["action"] == "decompose"
    deg = Node(disputed_root.path / "sub" / "deg")
    deg.write_solution(GOOD)  # the subproblem is solved: the split is compared again, once
    state.update(deg, lambda s: s.reviewed.extend(range(1, 5)))
    lines = Agent.reconsider(disputed_root)
    assert lines == [f"the split (attempt {report.tried[0].number}) does as well as the solution now: it is the "
                     f"solution"]
    assert disputed_root.solution == APPLY_DEG and Agent.reconsider(disputed_root) == []
