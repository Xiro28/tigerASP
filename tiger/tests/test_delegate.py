"""A block of the draft delegated to a subagent (delegate), and the rounds of sessions on a node."""

import asyncio

import yaml

from tiger import attempts, delegate
from tiger.node import Node, init
from tiger.session import Session, attempts_summary
from tiger.tools import Workbench

REACH = "% --- reach ---\nreach(X) :- start(X).\nreach(Y) :- reach(X), edge(X,Y).\n"
DRAFT = REACH + "% --- far ---\nfar(X) :- reach(X), not start(X).\n"
UNDIRECTED = "reach(X) :- start(X).\nreach(Y) :- reach(X), edge(X,Y).\nreach(Y) :- reach(X), edge(Y,X).\n"


def problem(tmp_path) -> Node:
    """far: the nodes reached from start, the edges taken in both directions; the draft takes them one way."""
    node = init(tmp_path / "far", "Far", ["start/1", "edge/2"], ["far/1"], "The nodes reachable from the start, "
                "but not the start, an edge taken either way.")
    for name, facts, expect in [("forward", "start(1). edge(1,2).", ["far(2)."]),
                                ("chain", "start(1). edge(1,2). edge(2,3).", ["far(2). far(3)."]),
                                ("backward", "start(1). edge(2,1).", ["far(2)."])]:
        (node.path / "examples" / f"{name}.in.lp").write_text(facts + "\n")
        (node.path / "examples" / f"{name}.expect.yaml").write_text(yaml.safe_dump({"all": expect}))
    return node


def test_the_interface_of_a_block_is_inferred(tmp_path):
    block, problems = delegate.interface(problem(tmp_path), DRAFT, REACH.split("\n", 1)[1])
    assert not problems, problems
    assert block.inputs == ["edge/2", "start/1"] and block.outputs == ["reach/1"] and not block.rejects


def test_a_block_that_cannot_be_delegated_is_said_why(tmp_path):
    node = problem(tmp_path)
    assert "not in the draft" in delegate.interface(node, DRAFT, "reach(X) :- begin(X).")[1][0]
    assert "whole draft" in delegate.interface(node, DRAFT, DRAFT)[1][0]
    both = DRAFT + "reach(X) :- edge(X,_).\n"
    assert "defined both in the block and in the rest" in delegate.interface(node, both, REACH)[1][0]
    unused = DRAFT + "% --- noise ---\nnoise(X) :- edge(X,_).\n"
    assert "defines nothing the rest" in delegate.interface(node, unused, "noise(X) :- edge(X,_).")[1][0]


def test_a_delegated_block_is_solved_beside_and_its_call_replaces_it(tmp_path):
    node = problem(tmp_path)
    seen = {}

    async def subagent(child: Node, note: str, alone: bool = True) -> str:
        seen["examples"] = {e.name: yaml.safe_load(e.expect.read_text()) for e in child.examples}
        seen["first"] = child.solution
        seen["text"] = child.text if hasattr(child, "text") else (child.path / "problem.md").read_text()
        await asyncio.sleep(0)
        child.write_solution(UNDIRECTED)
        return f"{child.template_name}: solved"

    bench = Workbench(node, run_child=subagent)

    async def session():
        said = [await bench.acall("write", {"program": DRAFT})]
        said.append(await bench.acall("delegate", {"block": REACH, "name": "reach", "why": "backward fails",
                                                   "description": "The nodes reached from start/1, edges either way."}))
        await asyncio.sleep(0.05)
        said.append(await bench.acall("read", {}))
        return said
    wrote, delegated, after = asyncio.run(session())
    assert "2 of 3 examples pass" in wrote
    assert "Delegated to @tiger/reach: input edge/2, start/1; output reach/1; 2 regression examples" in delegated
    assert seen["examples"] == {"parent_chain": {"contains": ["reach(1). reach(2). reach(3)."]},
                                "parent_forward": {"contains": ["reach(1). reach(2)."]}}
    assert "reach(Y) :- reach(X), edge(X,Y)." in seen["first"] and "backward: fail" in seen["text"]
    assert "@tiger/reach: solved" in after and "in place of the block: 3 examples pass (2 with the block)" in after
    assert '__apply_template__("@tiger/reach").' in bench.draft and "edge(X,Y)" not in bench.draft
    assert node.solution == bench.draft  # better: the solution now


def test_a_delegated_block_that_does_no_better_stays(tmp_path):
    node = problem(tmp_path)

    async def subagent(child: Node, note: str, alone: bool = True) -> str:
        child.write_solution("reach(X) :- start(X).\n")
        return f"{child.template_name}: solved"
    bench = Workbench(node, run_child=subagent)

    async def session():
        await bench.acall("write", {"program": DRAFT})
        await bench.acall("delegate", {"block": REACH, "name": "reach", "description": "Reach."})
        return await bench.settle()
    [said] = asyncio.run(session())
    assert "the draft passes 0 examples, 2 with the block: the block stays" in said and REACH in bench.draft


def test_a_round_that_stalls_ends_and_the_next_starts_from_the_best(tmp_path, monkeypatch):
    from tiger.tests.scripted import Tools
    monkeypatch.setenv("TIGER_ROUND", "2")
    monkeypatch.setenv("TIGER_ROUNDS", "2")
    node = problem(tmp_path)
    llm = Tools([("write", {"program": DRAFT})],
                [("edit", {"old_text": "reach(X), not start(X)", "new_text": "reach(X), start(X)"})],
                [("edit", {"old_text": "reach(X), start(X)", "new_text": "reach(X), edge(X,_)"})],
                [("read", {})], [("check", {})], [("read", {})])
    report = Session(llm, turns=3).run(node)
    assert "The round ends: 2 changes of the draft in a row did no better" in llm.results[2]
    [opening] = [q for q in llm.questions if "A new round" in q]
    assert "A new round, with a fresh context: the draft is the best attempt so far" in opening
    assert "The last round ended: 2 changes of the draft in a row did no better than the best attempt." in opening
    assert "Attempts so far (1):" in opening and report.ended == "turns"
    assert "far(X) :- reach(X), not start(X)." in llm.results[3]  # read: the best attempt's code


def test_attempts_are_summarized(tmp_path):
    node = problem(tmp_path)
    attempts.record(node, DRAFT, "draft", reason="first try")
    attempts.record(node, "far(X) :- start(X).\n", "draft")
    summary = attempts_summary(node)
    assert summary.startswith("Attempts so far (2):")
    assert "- attempt 1 (draft): 2 of 3 pass (the solution, the best so far); first try" in summary


ONE_FAR = "% --- at most one far node ---\n:- far(X), far(Y), X < Y.\n"
POINTED = UNDIRECTED + "\n% --- far ---\nfar(X) :- reach(X), not start(X).\n\n" + ONE_FAR


def test_the_block_the_failures_point_at_is_suggested_and_delegated_when_a_round_stalls(tmp_path):
    from tiger import checks
    node = problem(tmp_path)
    found = delegate.pointed(node, POINTED, checks.check_all(node, code=POINTED))
    assert found is not None and found[0].strip() == ONE_FAR.strip() and found[2] == 1
    assert found[1].inputs == ["far/1"] and found[1].rejects and delegate.name_for(node, found[1]) == "check_far"

    async def subagent(child: Node, note: str, alone: bool = True) -> str:
        child.write_solution("% no constraint: the text has none\n")
        return f"{child.template_name}: solved"
    bench = Workbench(node, run_child=subagent)

    async def session():
        await bench.acall("write", {"program": POINTED})
        suggested = bench._suggested(checks.check_all(node, code=bench.draft))
        bench.ended, bench.ending = "round", "8 changes of the draft in a row did no better"
        return suggested, await bench.auto_delegate(), await bench.settle()
    suggested, delegated, [landed] = asyncio.run(session())
    assert "The failures point at this block" in suggested and "the name check_far" in suggested
    assert "tiger delegates it when the round ends" in suggested
    assert delegated.startswith("Delegated to @tiger/check_far: input far/1; output -")
    assert "in place of the block: 3 examples pass (2 with the block)" in landed
    assert '__apply_template__("@tiger/check_far").' in node.solution
