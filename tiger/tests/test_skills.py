"""Skills: notes on ASP that the model asks for, or that tiger gives when it sees their symptom."""

from pathlib import Path

from tiger import skills
from tiger.node import Node, init
from tiger.session import Session
from tiger.tests.test_session import Tools
from tiger.tools import Workbench

DEMOS = Path(__file__).parent.parent / "demo"
# pigeons in fewer holes: no answer set, and a long search to find it out
PIGEONS = ("{ in(P,H) : hole(H) } = 1 :- pigeon(P).\n:- hole(H), #count { P : in(P,H) } > 1.\n"
           "out(P) :- in(P,_).\n")


def test_the_skills_are_listed_with_their_descriptions():
    found = skills.available()
    assert set(found) == {"choices", "debugging", "decomposition", "examples", "grids", "grounding", "optimization",
                          "planning", "reachability", "templates"}
    assert "- decomposition:" in skills.listing() and "- decomposition:" not in skills.listing(without=("decomposition",))
    assert all(s.description and s.text and not s.text.startswith("---") for s in found.values())
    assert {s.push for s in found.values()} == {"", *skills.WHY}  # every symptom has a skill
    listing = skills.listing()
    assert listing.startswith("## Skills") and "- reachability: Reachability, connectivity" in listing
    assert "No skill named 'nope'. The skills: choices, debugging" in skills.text("nope")
    assert skills.text("reachability").startswith("# Reachability")


def test_a_folder_of_prompts_replaces_a_skill_or_leaves_it_out(tmp_path, monkeypatch):
    (tmp_path / "skills").mkdir()
    (tmp_path / "skills" / "grounding.md").write_text("")  # left out
    (tmp_path / "skills" / "mine.md").write_text('---\ndescription: "a note: mine"\n---\nThe note.\n')
    monkeypatch.setenv("TIGER_PROMPTS", str(tmp_path))
    found = skills.available()
    assert "grounding" not in found and found["mine"].text == "The note." and "optimization" in found


def test_the_symptoms_in_the_examples():
    assert skills.symptoms(Node(DEMOS / "exams")) == {skills.OPTIMUM}
    assert skills.symptoms(Node(DEMOS / "graeco_latin")) == set()


def test_a_timeout_gives_the_grounding_skill_once(tmp_path):
    node = init(tmp_path / "n", "Pigeons", ["pigeon/1", "hole/1"], ["out/1"])
    (node.path / "examples").mkdir(exist_ok=True)
    (node.path / "examples" / "many.in.lp").write_text("pigeon(1..13). hole(1..12).\n")
    (node.path / "examples" / "many.expect.yaml").write_text("sat: false\ntimeout: 0.5\n")
    bench = Workbench(Node(node.path))
    first = bench.write(PIGEONS)
    assert "many: timeout" in first and "An example timed out: the skill `grounding` applies." in first
    assert "# Grounding and search" in first and "<system-reminder>" in first
    again = bench.edit("out(P)", "out(P)")
    assert "the skill `grounding`" not in again and "# Grounding and search" not in again  # once a session
    assert "grounding ended in" in again  # what timed out: the search
    other = Workbench(Node(node.path))
    other.skill("grounding")  # asked for: not given again
    assert "the skill `grounding`" not in other.write(PIGEONS)


def test_optimum_examples_give_the_optimization_skill_with_the_prompt(tmp_path):
    import shutil
    shutil.copytree(DEMOS / "exams" / "sub" / "spread", tmp_path / "spread",
                    ignore=shutil.ignore_patterns("attempts*", "solution.lp", "conversations"))
    llm = Tools([("skill", {"name": "optimization"})], [("done", {"reason": "nothing"})], "stop", "stop")
    Session(llm, turns=3).run(Node(tmp_path / "spread"))
    first = llm.questions[0]
    assert "## Skills" in first and "The examples expect an optimal cost: the skill `optimization` applies." in first
    assert llm.results[0].startswith("# Optimization")


def test_untested_constraints_give_the_examples_skill_when_the_draft_is_recorded(tmp_path):
    import shutil
    from tiger.tests.test_session import DEMO, GOOD
    shutil.copytree(DEMO / "sub" / "guess", tmp_path / "guess", ignore=shutil.ignore_patterns("attempts*", "solution.lp"))
    bench = Workbench(Node(tmp_path / "guess"))
    said = bench.write(GOOD + ":- cycle(X,X).\n")  # a constraint no example tests
    assert "Recorded as attempt 1" in said and "without any one of these constraints" in said
    assert "Some constraints are tested by no example: the skill `examples` applies." in said
    assert "the skill `examples`" not in bench.write(GOOD + ":- cycle(X,X).\n% again\n")


def test_a_session_starts_with_what_tiger_finds_now(tmp_path):
    import shutil
    from tiger.tests.test_session import DEMO, GOOD
    shutil.copytree(DEMO / "sub" / "guess", tmp_path / "guess", ignore=shutil.ignore_patterns("attempts*", "solution.lp"))
    node = Node(tmp_path / "guess")
    Workbench(node).write(GOOD + ":- cycle(X,X).\n") and Workbench(node, draft=GOOD + ":- cycle(X,X).\n").submit("x")
    llm = Tools([("done", {"reason": "ok"})])
    Session(llm, turns=2).run(node, hint="look again")
    first = llm.questions[0]
    assert "<system-reminder>" in first and "without any one of these constraints" in first
    assert "the skill `examples` applies" in first and "## History" not in first
