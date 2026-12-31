"""The problem solved in Python first: the program is judged, its outputs try the pieces of an encoding."""
import pytest

from core import python_first as pf
from core.folder import Folder

PROBLEM = "# P\n\nGive each node one value, different at the two ends of a link.\n\n## Output\n- `q(X,C)`: node X has value C\n"
FACTS = "p(1..3). r(1,2). r(2,3). c(1..2). s(1,1)."
GOOD = '''
def differ(facts, solution):
    v = {x: c for _, x, c in solution}
    return all(v.get(a) is None or v.get(a) != v.get(b) for a, b in facts["r"])
def one(facts, solution):
    return sorted(x for _, x, c in solution) == sorted(x for x, in facts["p"])
def given(facts, solution):
    return all(("q", x, c) in solution for x, c in facts["s"])
CONDITIONS = {"ends differ": differ, "one value each": one, "given values": given}
def solve(facts):
    nodes = [x for x, in facts["p"]]
    def go(i, v):
        if i == len(nodes):
            return [("q", x, c) for x, c in v.items()]
        for c, in facts["c"]:
            if dict(facts["s"]).get(nodes[i], c) == c and all(v.get(a if b == nodes[i] else b) != c for a, b in facts["r"] if nodes[i] in (a, b)):
                if found := go(i + 1, v | {nodes[i]: c}):
                    return found
    return go(0, {})
'''


class Fake:
    """An LLM that gives some answers."""
    model = "fake"

    def __init__(self, *answers):
        self.answers, self.asked = list(answers), []

    def chat(self, messages, **_):
        self.asked.append(messages)
        return {"role": "assistant", "content": self.answers.pop(0)}

    def tagged(self, **_):
        from contextlib import nullcontext
        return nullcontext()

    timed = lambda self, *_, **__: self.tagged()  # noqa: E731


@pytest.fixture
def folder(tmp_path):
    f = Folder(tmp_path)
    f.write("problem.md", PROBLEM)
    f.write("instances/a.lp", FACTS)
    f.write("instances/a.expected", "q(1,1). q(2,2). q(3,1).")
    return f


def block(code):
    return f"```python\n{code}\n```"


def test_a_wrong_program_is_corrected_and_leaves_its_outputs(folder):
    llm = Fake(block(GOOD.replace("!= c for", "!= 9 for")), block(GOOD))
    known = pf.solve_first(folder, llm)
    assert "wrong output" in llm.asked[1][-1]["content"] and known == pf.reference(folder)
    assert known["checked"] == ["a"] and set(known["output"]) == {"q(1,1)", "q(2,2)", "q(3,1)"}
    assert {w["condition"] for w in known["wrong"]} == {0, 1, 2} and not folder.visible(folder.path / pf.FILE)


@pytest.mark.parametrize("code, said", [
    ("import os\n" + GOOD, "import os is not allowed"),
    (GOOD.replace("def solve(facts):", "def solve(facts):\n    while True: pass"), "stopped after 1 seconds"),
    (GOOD.replace("def solve(facts):", "def solve(facts):\n    return None"), "finds no solution"),
    (GOOD.replace('return all(("q"', 'return not all(("q"'), 'the condition "given values" is False on a right output'),
    (GOOD.replace('[("q", x', '[("z", x'), "problem.md asks for q/2")])
def test_what_is_wrong_in_a_program_is_said(folder, monkeypatch, code, said):
    monkeypatch.setattr(pf, "execute", lambda c, call, a, s=1, run=pf.execute: run(c, call, a, 1 if call == "tiger_solve" else s))
    assert said in " ".join(pf.tried(folder, code)[1])


def test_a_condition_stricter_than_the_checker_is_refused(folder, monkeypatch):
    monkeypatch.setattr(Folder, "expected", lambda self, name: lambda atoms: "")  # it accepts everything
    found, errors = pf.tried(folder, GOOD)
    assert not found and "the checker accepts" in errors[0]


def test_pieces_are_tried_one_condition_at_a_time(folder):
    known, _ = pf.tried(folder, GOOD)

    def tried(piece, i):
        return pf.check(piece, FACTS, known, [i])
    right = tried(":- r(X,Y), q(X,C), q(Y,C).", 0)
    assert right["right"] and right["wrong"] and not any(w["accepted"] for w in right["wrong"])
    weak = tried(":- r(X,Y), q(X,C), q(Y,C), X > 5.", 0)
    assert weak["right"] and all(w["accepted"] for w in weak["wrong"]) and "ACCEPTS" in pf.piece_text(known, weak, [0])
    assert "REFUSES" in pf.piece_text(known, tried(":- q(X,C), q(Y,C), X != Y.", 0), [0])
    assert tried("1 { q(X,C) : c(C) } 1 :- p(X).", 1)["right"] and "error" in tried(":- q(X,C)", 0)


def test_an_output_made_from_a_predicate_of_the_encoding_is_derived(folder):
    """Given as facts, q would pass by the constraints on t."""
    known, _ = pf.tried(folder, GOOD)
    whole = "1 { t(X,C) : c(C) } 1 :- p(X). q(X,C) :- t(X,C). :- s(X,C), not t(X,C). :- r(X,Y), t(X,C), t(Y,C). #show q/2."
    assert pf.encoding_text(whole, FACTS, known) == ""
    said = pf.encoding_text(whole.replace(":- r(X,Y), t(X,C), t(Y,C).", ""), FACTS, known)
    assert "ends differ" in said and "given values" not in said


def test_without_a_right_program_the_agent_goes_on(folder):
    assert pf.solve_first(folder, Fake(*["no code"] * pf.ANSWERS)) == {} and pf.reference_text(pf.reference(folder)) == ""


def test_atoms_go_to_python_and_back():
    assert pf.facts_of('p(1,a). p((1,2),"x y"). r.') == {"p": [[1, "a"], [[1, 2], '"x y"']], "r": [[]]}
    assert pf.atoms_of([["q", [1, "a"], [3]], ["r"]]) == ["q((1,a),(3,))", "r"]


def test_the_agent_tries_a_piece_and_reads_the_program(folder, monkeypatch):
    import agent as module
    from agent import Agent, CheckPiece, Clingo
    monkeypatch.setattr(module, "ASP_TOOLS", [Clingo, CheckPiece])
    agent = Agent(folder, Fake())
    assert agent.asp_tools() == [Clingo] and "Python" not in agent.told("direct", "WRITE", "S")
    known, _ = pf.tried(folder, GOOD)
    folder.write_json(pf.FILE, known)
    told = agent.told("direct", "WRITE", "S")
    assert "def solve(facts)" in told and "1. ends differ" in told and "def solve" not in agent.told("direct", "PLAN", "S")
    assert "accepts the right output" in agent.tool("check_piece", {"code": ":- r(X,Y), q(X,C), q(Y,C).", "condition": 1})
    assert "does not run" in agent.tool("check_piece", {"code": ":- q(X,C)", "condition": 1})
