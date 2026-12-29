"""Skills: notes on ASP that the model asks for, or that tiger gives when it sees their symptom."""

from pathlib import Path

from tiger import checks, results, skills
from tiger.node import Node, init

DEMOS = Path(__file__).parent / "demo"
# pigeons in fewer holes: no answer set, and a long search to find it out
PIGEONS = ("{ in(P,H) : hole(H) } = 1 :- pigeon(P).\n:- hole(H), #count { P : in(P,H) } > 1.\n"
           "out(P) :- in(P,_).\n")


def test_the_skills(monkeypatch):
    found = skills.available()
    assert set(found) == {"choices", "debugging", "grids", "grounding", "optimization", "planning", "reachability",
                          "templates"}
    assert all(s.description and s.text and not s.text.startswith("---") for s in found.values())
    assert {s.push for s in found.values()} == {"", *skills.WHY}  # every symptom has a skill
    assert "No skill named 'nope'. The skills: choices, debugging" in skills.text("nope")
    assert skills.text("reachability").startswith("# Reachability")
    monkeypatch.setenv("TIGER_TEMPLATES", "off")
    assert set(skills.available()) == set(found) - {"templates"}


def test_a_folder_of_prompts_replaces_a_skill_or_leaves_it_out(tmp_path, monkeypatch):
    (tmp_path / "skills").mkdir()
    (tmp_path / "skills" / "grounding.md").write_text("")  # left out
    (tmp_path / "skills" / "mine.md").write_text('---\ndescription: "a note: mine"\n---\nThe note.\n')
    monkeypatch.setenv("TIGER_PROMPTS", str(tmp_path))
    found = skills.available()
    assert "grounding" not in found and found["mine"].text == "The note." and "optimization" in found


def test_the_symptoms_in_the_examples():
    assert skills.symptoms(Node(DEMOS / "exams")) == {skills.OPTIMUM}


def test_a_timeout_gives_the_grounding_skill_once(tmp_path):
    n = init(tmp_path / "n", "N", ["pigeon/1", "hole/1"], ["out/1"])
    (n.path / "examples" / "e.in.lp").write_text("pigeon(1..13). hole(1..12).\n")
    (n.path / "examples" / "e.expect.yaml").write_text("sat: false\ntimeout: 1\n")
    n.write_solution(PIGEONS)
    pushed = set()
    assert checks.check_all(n)[0].status == checks.TIMEOUT
    assert "the skill `grounding` applies" in results.results(n, pushed) and pushed == {"grounding"}
    assert "the skill `grounding` applies" not in results.results(n, pushed)
