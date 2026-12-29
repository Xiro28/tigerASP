"""The MCP server's second toolset (TIGER_MCP_TOOLS=v2, tiger/mcp_server.py): compare, add_example, step, check_step
and apply_template, on small generic problems (graph colouring, reachability). The default toolset is frozen in
test_agent_text_frozen.py; the names, descriptions and schemas of this one in mcp_v2_snapshot.json, beside this file.

    TIGER_FREEZE_TEXT=1 poetry run pytest tiger/tests/test_mcp_tools_v2.py   writes the snapshot again (only for a
                                                                            reviewed change of the text)
"""

import asyncio
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from tiger import bench, checks, mcp_server, mistakes, running
from tiger.node import Node, init

SNAPSHOT = Path(__file__).with_name("mcp_v2_snapshot.json")
DEFAULT = {"write_solution", "edit_solution", "check", "run", "find_templates", "template", "skill"}
ADJACENT = dict(name="adjacent", inputs=["edge/2"], outputs=["adj/2: two nodes joined by an edge"],
                rules="adj(X,Y) :- edge(X,Y).\nadj(Y,X) :- edge(X,Y).",
                tests=[{"name": "one edge", "input": "edge(1,2).", "expect": {"all": ["adj(1,2). adj(2,1)."]}}])
GUESS = dict(name="guess", inputs="node/1, col/1, adj/2", outputs="color/2",
             rules="{ color(X,C) : col(C) } = 1 :- node(X).\n:- adj(X,Y), color(X,C), color(Y,C).",
             tests=[{"name": "two", "input": "node(1..2). col(r). col(g). adj(1,2). adj(2,1).",
                     "expect": {"models": 2, "rejects": ["color(1,r). color(2,r)."]}}])


def colouring(tmp_path) -> Node:
    n = init(tmp_path / "col", "Colouring", ["node/1", "edge/2", "col/1"], ["color/2"])
    (n.path / "examples" / "tri.in.lp").write_text("node(1..3). edge(1,2). edge(2,3). edge(1,3). col(r). col(g). "
                                                   "col(b).\n")
    (n.path / "examples" / "tri.expect.yaml").write_text(yaml.safe_dump({"models": 6, "contains": [
        "color(1,r). color(2,g). color(3,b)."]}))
    return n


def reachability(tmp_path) -> Node:
    n = init(tmp_path / "reach", "Reachability", ["start/1", "road/2"], ["seen/1"])
    (n.path / "examples" / "line.in.lp").write_text("start(a). road(a,b). road(b,c). road(d,a).\n")
    (n.path / "examples" / "line.expect.yaml").write_text(yaml.safe_dump({"all": ["seen(a). seen(b). seen(c)."]}))
    return n


def caller(n: Node, tools: str | None = "v2"):
    server = mcp_server.server(n.path, tools)

    def call(tool: str, **arguments) -> str:
        result = asyncio.run(server.call_tool(tool, arguments))
        content = result[0] if isinstance(result, tuple) else result.content
        return "\n".join(getattr(c, "text", str(c)) for c in content)
    return call


def listed(n: Node, tools: str | None) -> list:
    return asyncio.run(mcp_server.server(n.path, tools).list_tools())


# ------------------------------------------------------------------------------------------------- the switch
def test_the_switch_adds_the_five_tools_and_is_off_by_default(tmp_path, monkeypatch):
    n = colouring(tmp_path)
    monkeypatch.delenv(mcp_server.Toolsets.ENV, raising=False)
    assert {t.name for t in listed(n, None)} == DEFAULT
    assert {t.name for t in listed(n, "")} == DEFAULT
    assert {t.name for t in listed(n, "v2")} == DEFAULT | set(mcp_server.Toolsets.V2)
    monkeypatch.setenv(mcp_server.Toolsets.ENV, "v2")
    assert {t.name for t in listed(n, None)} == DEFAULT | set(mcp_server.Toolsets.V2)
    assert {t.name for t in listed(n, "")} == DEFAULT  # given, the toolset wins over the environment
    with pytest.raises(ValueError, match="v2"):
        mcp_server.server(n.path, "v3")
    monkeypatch.setenv(mcp_server.Toolsets.ENV, "v3")
    with pytest.raises(ValueError, match="TIGER_MCP_TOOLS"):
        mcp_server.toolset()


def test_the_seven_tools_are_the_same_in_both_toolsets(tmp_path):
    n = colouring(tmp_path)
    shown = lambda tools: {t.name: (t.description, t.input_schema) for t in listed(n, tools)}  # noqa: E731
    v2 = shown("v2")
    assert {name: v2[name] for name in DEFAULT} == shown("")


def snapshot(tmp_path) -> dict:
    n = colouring(tmp_path)
    return {"tools": [{"name": t.name, "description": t.description, "input": t.input_schema}
                      for t in sorted(listed(n, "v2"), key=lambda t: t.name) if t.name in mcp_server.Toolsets.V2]}


def test_the_v2_tools_are_frozen(tmp_path):
    now = json.loads(json.dumps(snapshot(tmp_path), sort_keys=True, ensure_ascii=False))
    if os.environ.get("TIGER_FREEZE_TEXT") == "1":
        SNAPSHOT.write_text(json.dumps(now, indent=1, sort_keys=True, ensure_ascii=False) + "\n")
    assert now == json.loads(SNAPSHOT.read_text())


def test_each_new_description_is_one_plain_sentence(tmp_path):
    for t in snapshot(tmp_path)["tools"]:
        text = " ".join(t["description"].split())
        assert text.endswith(".") and text.count(". ") == 0 and "e.g." not in text, t["name"]


def test_kilo_gets_the_switch_from_tiger_bench(tmp_path, monkeypatch):
    settings = SimpleNamespace(url="http://server:11434", model="m", num_ctx=8192)
    monkeypatch.delenv(mcp_server.Toolsets.ENV, raising=False)
    command = lambda **kw: bench.kilo_config(settings, tmp_path, 1000, **kw)["mcp"]["tiger"]["command"]  # noqa
    assert command() == ["tiger", "mcp", str(tmp_path)]  # the default, as it was
    assert command(tools="v2") == ["tiger", "mcp", str(tmp_path), "--tools", "v2"]
    monkeypatch.setenv(mcp_server.Toolsets.ENV, "v2")  # as tiger bench --mcp-tools v2 sets it
    assert command() == ["tiger", "mcp", str(tmp_path), "--tools", "v2"]
    assert "mcp" not in bench.kilo_config(settings, tmp_path, 1000, bare=True)


def test_tiger_mcp_refuses_an_unknown_toolset(tmp_path):
    from typer.testing import CliRunner
    from tiger.cli import app
    n = colouring(tmp_path)
    result = CliRunner().invoke(app, ["mcp", str(n.path), "--tools", "v3"])
    assert result.exit_code == 2 and "v2" in result.output


# ------------------------------------------------------------------------------------------------- compare
def test_compare_an_answer_set_with_an_example(tmp_path):
    call = caller(colouring(tmp_path))
    said = call("compare", example="tri", answer_set="color(1,r). color(2,r). color(3,b). node(1).")
    assert "1 other atom left out" in said and "missing color(2,g)." in said and "not expected color(2,r)." in said
    assert "it is an answer set the example lists (contains)" in call(
        "compare", example="tri", answer_set="color(1,r). color(2,g). color(3,b).")
    assert "There is no example 'square'" in call("compare", example="square", answer_set="a.")
    assert "not a set of facts" in call("compare", example="tri", answer_set="color(1,r")
    assert "solution.lp is empty" in call("compare", example="tri")


def test_compare_the_answer_sets_of_the_solution(tmp_path):
    n = colouring(tmp_path)
    call = caller(n)
    (n.path / "examples" / "pair.in.lp").write_text("node(1..2). edge(1,2). col(r). col(g).\n")
    (n.path / "examples" / "pair.expect.yaml").write_text(yaml.safe_dump({
        "all": ["color(1,r). color(2,g).", "color(1,g). color(2,r)."], "never": "color(1,1)."}))
    n.write_solution("{ color(X,C) : col(C) } = 1 :- node(X).\n")  # the edges not read
    said = call("compare", example="pair")
    assert said.startswith("solution.lp on pair: fail") and "Answer set 1:" in said
    assert "the example lists every answer set (all)" in said


def test_compare_with_a_judge_and_the_expectations_one_answer_set_cannot_meet(tmp_path):
    n = colouring(tmp_path)
    (n.path / "judge.py").write_text("import sys\natoms = sys.stdin.read().split()\n"
                                     "sys.exit(0 if 'color(1,r)' in atoms else print('1 is not red') or 1)\n")
    (n.path / "examples" / "j.in.lp").write_text("node(1). col(r). col(g).\n")
    (n.path / "examples" / "j.expect.yaml").write_text(yaml.safe_dump({"judge": "judge.py", "models": 2,
                                                                       "cautious": "color(1,r)."}))
    call = caller(n)
    said = call("compare", example="j", answer_set="color(1,g).")
    assert "the judge rejects it: 1 is not red" in said and "lacks atoms that every answer set has" in said
    assert "expects 2 answer sets" in said
    assert "the judge accepts it" in call("compare", example="j", answer_set="color(1,r).")


# ------------------------------------------------------------------------------------------------- judge
JUDGE = """import sys
if '--facts' in sys.argv and 'odd' in open(sys.argv[-1]).read():
    print('odd input'); sys.exit(2)
atoms = sys.stdin.read().split()
sys.exit(0 if 'color(1,r)' in atoms else print('1 is not red') or 1)
"""


def judged(tmp_path, program: str) -> Node:
    n = colouring(tmp_path)
    (n.path / "judge.py").write_text(JUDGE)
    (n.path / "examples" / "j.in.lp").write_text("node(1). col(r).\n")
    (n.path / "examples" / "j.expect.yaml").write_text(yaml.safe_dump({"judge": "judge.py"}))
    (n.path / "solution.lp").write_text(program)
    return n


def test_judge_facts_of_the_agents_own(tmp_path):
    n = judged(tmp_path, "color(X,C) :- node(X), C = #min { D : col(D) }.\n")
    call = caller(n)
    said = call("judge", input="node(1). col(r).")
    assert said.startswith("your facts: pass in ") and "the judge accepts the answer set" in said
    said = call("judge", input="node(1). col(g). col(r).")
    assert said.startswith("your facts: fail in ") and "1 is not red" in said
    said = call("judge", input="node(1). col(odd).")
    assert "no verdict" in said and "cannot judge these facts: odd input" in said
    assert "not a set of facts" in call("judge", input="node(X) :- .")
    assert "There is no example 'k'" in call("judge", input="k")


def test_the_judge_reads_ground_facts(tmp_path):  # an interval of the agent's facts is written out
    n = judged(tmp_path, "color(X,r) :- node(X).\n")
    (n.path / "judge.py").write_text("import sys\nsys.exit(2 if '..' in open(sys.argv[-1]).read() else 0)\n")
    assert caller(n)("judge", input="node(1..3). col(r).").startswith("your facts: pass in ")


def test_the_judge_says_when_the_best_is_not_known(tmp_path):
    n = judged(tmp_path, "color(X,r) :- node(X).\n")
    call = caller(n)
    said = "valid; whether it is the best is not known"
    assert said not in call("judge", input="node(1). col(r).")
    (n.path / "solution.lp").write_text("{ color(X,C) : col(C) } = 1 :- node(X).\n:~ color(X,g). [1,X]\n")
    assert said in call("judge", input="node(1). col(r).")
    (n.path / "solution.lp").write_text("color(X,r) :- node(X).\n")  # it does not optimize, the problem does
    (n.path / ".judge" / "instances").mkdir(parents=True)
    (n.path / ".judge" / "instances" / "j.best").write_text("cost: 1\n")
    assert said in call("judge", input="node(1). col(r).")


def test_judge_the_examples(tmp_path):
    call = caller(judged(tmp_path, "color(X,r) :- node(X).\n"))
    assert call("judge", input="j").startswith("j: pass in ")
    lines = call("judge").splitlines()
    assert len(lines) == 2 and lines[0].startswith("j: pass") and lines[1].startswith("tri: fail")


def test_judge_when_there_is_nothing_to_judge(tmp_path, monkeypatch):
    n = judged(tmp_path, ":- node(1).\n")
    call = caller(n)
    assert "no verdict" in call("judge", input="node(1). col(r).")  # no answer set
    monkeypatch.setattr(running, "JUDGE_RUN_TIMEOUT", 1)
    (n.path / "solution.lp").write_text("p(1..13). h(1..12). { a(X,Y) : h(Y) } = 1 :- p(X). :- a(X,Y), a(Z,Y), X < Z.\n")
    assert "timeout" in call("judge", input="node(1). col(r).")
    (n.path / "solution.lp").write_text("")
    assert "Nothing to judge" in call("judge")
    (n.path / "solution.lp").write_text("color(X,r) :- node(X).\n")
    (n.path / "examples" / "j.expect.yaml").unlink()
    assert "has no judge" in call("judge", input="node(1). col(r).")


def test_kilo_waits_for_a_long_call(tmp_path):  # its own limit, 60 s, lost the results of slow checks
    settings = SimpleNamespace(url="http://server:11434", model="m", num_ctx=8192)
    assert bench.kilo_config(settings, tmp_path, 1000)["mcp"]["tiger"]["timeout"] == 600_000


# ------------------------------------------------------------------------------------------------- add_example
def test_add_example_writes_an_example_that_check_then_runs(tmp_path):
    n = colouring(tmp_path)
    call = caller(n)
    said = call("add_example", name="Pair", input="node(1..2). edge(1,2). col(r).", expect='{"sat": false}')
    assert said == "Example pair written in examples/."
    assert yaml.safe_load((n.path / "examples" / "pair.expect.yaml").read_text()) == {"sat": False}
    assert "is in examples/ as given" in call("add_example", name="pair", input="node(1..2). edge(1,2). col(r).",
                                              expect={"sat": False})
    said = call("add_example", name="one", input="node(1). col(r).", expect='all: ["color(1,r)."]')  # YAML text
    assert said == "Example one written in examples/."
    n.write_solution("{ color(X,C) : col(C) } = 1 :- node(X).\n:- edge(X,Y), color(X,C), color(Y,C).\n")
    assert {o.example for o in checks.check_all(Node(n.path))} == {"tri", "pair", "one"}
    said = call("add_example", name="two", input="node(1..2). col(r). col(g).", expect={"models": 4})
    assert "solution.lp on two: pass" in said


def test_add_example_says_what_is_wrong_and_never_replaces_the_humans(tmp_path):
    call = caller(colouring(tmp_path))
    said = call("add_example", name="bad", input="node(1). colour(r).", expect={"sat": True})
    assert said.startswith("Not written:") and "colour/1" in said
    assert "Not written:" in call("add_example", name="x", input="node(1).", expect={"contains": ["color(1,r"]})
    assert "no object of expectations" in call("add_example", name="x", input="node(1).", expect="nonsense")
    said = call("add_example", name="tri", input="node(1).", expect={"sat": True})
    assert "not written again" in said and "it is the human's" in said


# ------------------------------------------------------------------------------------------------- step, check_step
def test_a_step_is_a_template_of_the_program_with_its_tests_inside(tmp_path):
    n = colouring(tmp_path)
    call = caller(n)
    said = call("step", **ADJACENT)
    assert said.startswith("Step adjacent written in solution.lp.\nIts tests (the step alone): all 1 pass.")
    code = (n.path / "solution.lp").read_text()
    assert code.startswith('__template__("adjacent").\n    __input__(edge, 2).\n'
                           '    __output__(adj, 2, "two nodes joined by an edge").\n    adj(X,Y) :- edge(X,Y).\n')
    assert '    __test__("one_edge").\n        edge(1,2).\n        __apply_template__("adjacent").\n' in code
    assert code.endswith('__end__.\n__apply_template__("adjacent").\n')
    said = call("step", **GUESS)
    assert "Its tests (the step alone): all 1 pass." in said and "tiger ran solution.lp: all 1 examples pass." in said
    assert "test " not in said.split("tiger ran solution.lp")[1]  # the steps' tests are no tests of the program
    assert {o.example for o in checks.check_all(Node(n.path))} == {"tri"}


def test_a_step_given_again_replaces_its_template(tmp_path):
    n = colouring(tmp_path)
    call = caller(n)
    call("step", **ADJACENT)
    call("step", **GUESS)
    said = call("step", **(ADJACENT | {"rules": "adj(X,Y) :- edge(X,Y)."}))
    assert said.startswith("Step adjacent replaced in solution.lp.") and "0 of 1 pass" in said
    assert "test one_edge: fail" in said
    code = (n.path / "solution.lp").read_text()
    assert code.count('__template__("adjacent")') == 1 and code.count('\n__apply_template__("adjacent").') == 1
    assert code.index('__template__("adjacent")') < code.index('__template__("guess")')


def test_step_takes_its_lists_as_json_text_and_refuses_what_is_wrong(tmp_path):
    n = colouring(tmp_path)
    call = caller(n)
    said = call("step", name="adjacent", inputs='["edge/2"]', outputs='["adj/2"]', rules=ADJACENT["rules"],
                tests=json.dumps(ADJACENT["tests"]))
    assert "all 1 pass" in said
    said = call("step", name="guess", inputs="node/1, col/1", outputs="color", rules="x.",
                tests=[{"input": "foo(1).", "expect": {"sat": True}}, "nothing"])
    assert said.startswith("Not written:") and "'color' is not name/arity" in said
    assert "foo/1, which is no input of this step" in said and "'nothing' is no test" in said
    assert "__template__" not in call("step", name="x", inputs="", outputs="", rules="")  # no outputs: refused
    assert "without __template__" in call("step", name="x", inputs="", outputs="a/1",
                                          rules='__template__("x").\na(1).\n__end__.')
    assert '__template__("guess")' not in (n.path / "solution.lp").read_text()


def test_check_step_runs_one_step_alone(tmp_path):
    n = colouring(tmp_path)
    call = caller(n)
    call("step", **ADJACENT)
    call("step", **GUESS)
    with (n.path / "solution.lp").open("a") as f:
        f.write(":- color(1,r).\n")  # a rule of the program, not of the step: not in its tests
    assert call("check_step", name="guess") == "Its tests (the step alone): all 1 pass.\ntest two: pass"
    assert "There is no step 'colour' in solution.lp: its templates are adjacent, guess." == call(
        "check_step", name="colour")
    n.write_solution('__template__("bare").\n    __output__(a, 1).\n    a(1).\n__end__.\n')
    assert call("check_step", name="bare") == "The step bare has no tests."


def test_a_step_with_a_helper_not_named_with_two_underscores_keeps_its_tests(tmp_path):
    n = colouring(tmp_path)
    call = caller(n)
    # mine is its own (a predicate outside its interface): renamed __mine, and its tests were lost with the renaming
    step = dict(name="adjacent", inputs=["edge/2"], outputs=["adj/2"],
                rules="mine(X,Y) :- edge(X,Y).\nadj(X,Y) :- mine(X,Y).\nadj(Y,X) :- mine(X,Y).",
                tests=[{"name": "mine", "input": "edge(1,2).", "expect": {"all": ["adj(1,2). adj(2,1)."]}}])
    assert "Its tests (the step alone): all 1 pass." in call("step", **step)
    said = call("step", **(step | {"rules": "mine(X,Y) :- edge(X,Y).\nadj(X,Y) :- mine(X,Y)."}))
    assert "0 of 1 pass" in said and "test mine: fail" in said
    assert "has no tests" not in said


def test_a_step_that_applies_a_library_template(tmp_path):
    n = reachability(tmp_path)
    call = caller(n)
    said = call("step", name="seen", inputs="start/1, road/2", outputs="seen/1",
                rules='__apply_template__("@dumbo/reachable nodes", (link, road), (reach, seen)).',
                tests=[{"name": "back", "input": "start(b). road(a,b).", "expect": {"all": ["seen(b)."]}}])
    assert "all 1 pass" in said and "all 1 examples pass" in said


# ------------------------------------------------------------------------------------------------- apply_template
def test_apply_template_writes_a_checked_call(tmp_path):
    n = reachability(tmp_path)
    call = caller(n)
    said = call("apply_template", name="@dumbo/reachable nodes", mapping='{"link": "road", "reach": "seen"}')
    assert said.startswith('Written: __apply_template__("@dumbo/reachable nodes", (link, road), (reach, seen)).\n')
    assert "all 1 examples pass" in said
    said = call("apply_template", name="@dumbo/reachable nodes", mapping=[["link", "road"], ["reach", "seen"]])
    assert "has __apply_template__" in said and "not written again" in said
    assert (n.path / "solution.lp").read_text().count("__apply_template__") == 1


def test_apply_template_refuses_a_wrong_call(tmp_path):
    n = reachability(tmp_path)
    call = caller(n)
    said = call("apply_template", name="@dumbo/reachable nodes", mapping="(start, begin), (link, road/3), (foo, x)")
    assert said.startswith('Not written: __apply_template__("@dumbo/reachable nodes", (start, begin)).')
    assert "link is link/2 in `@dumbo/reachable nodes`, and road/3 has another arity" in said
    assert "has no predicate foo: its predicates are link/2 (input), reach/1 (output), start/1 (input)" in said
    assert "reads start/1 from begin/1, which nothing defines" in said
    assert "reads link/2" not in said  # refused already for its arity
    said = call("apply_template", name="@dumbo/reachable nodes", mapping="link=road, reach=seen, start=road")
    assert "reads start/1 from road/1, which the program defines with arity 2 only" in said
    said = call("apply_template", name="@dumbo/reachable nodez")
    assert "there is no template '@dumbo/reachable nodez'" in said and "Close names: @dumbo/reachable nodes" in said
    assert "no pair" in call("apply_template", name="@dumbo/reachable nodes", mapping=["link"])
    assert not (n.path / "solution.lp").exists() or "__apply" not in (n.path / "solution.lp").read_text()


def test_an_optional_input_may_be_left_out_of_a_call(tmp_path):
    n = init(tmp_path / "hire", "Hire", ["cand/1"], ["hire/1"])
    (n.path / "examples" / "two.in.lp").write_text("cand(a). cand(b).\n")
    (n.path / "examples" / "two.expect.yaml").write_text(yaml.safe_dump({"optimum": [0]}))
    n.write_solution("{ hire(X) : cand(X) }.\n")
    call = caller(n)
    # @dumbo/minimize selected: weight and level optional (refused as unmapped inputs, and a wrong reminder after)
    said = call("apply_template", name="@dumbo/minimize selected", mapping={"selected": "hire"})
    assert said.startswith('Written: __apply_template__("@dumbo/minimize selected", (selected, hire)).\n'), said
    assert "weight" not in said and "level" not in said
    said = call("apply_template", name="@dumbo/minimize selected", mapping={"selected": "hire", "weight": "price"})
    assert "reads weight/2 from price/2, which nothing defines" in said  # mapped to nothing: still said
    own = ('__template__("t").\n    __input__(a, 1).\n    __input__(b, 1, "optional more of them").\n'
           '    __output__(c, 1).\n    c(X) :- a(X).\n    c(X) :- b(X).\n__end__.\n')
    assert mistakes.apply_call(n, own, "t", [("a", "cand")]) == ('__apply_template__("t", (a, cand)).', [])
    assert mistakes.empty_template_inputs(n, own + '__apply_template__("t", (a, cand), (c, hire)).\n') == []


def test_apply_template_of_the_program_and_inputs_given_by_another_call(tmp_path):
    n = reachability(tmp_path)
    call = caller(n)
    n.write_solution('__template__("forward").\n    __input__(link, 2).\n    __output__(next, 2).\n'
                     '    next(X,Y) :- link(X,Y).\n__end__.\n')
    said = call("apply_template", name="forward", mapping={"link": "road", "next": "step"})
    assert said.startswith('Written: __apply_template__("forward", (link, road), (next, step)).')
    said = call("apply_template", name="@dumbo/reachable nodes", mapping={"link": "step", "reach": "seen"})
    assert said.startswith("Written:") and "all 1 examples pass" in said  # step/2: the output of forward's call
    assert "reads link/2 from hop/2, which nothing defines" in call("apply_template", name="forward",
                                                                    mapping={"link": "hop"})


def test_a_step_of_constraints_needs_no_outputs(tmp_path):
    n = colouring(tmp_path)
    call = caller(n)
    call("step", **ADJACENT)
    call("step", **dict(GUESS, rules="{ color(X,C) : col(C) } = 1 :- node(X)."))
    said = call("step", name="no clash", inputs="adj/2, color/2", outputs=[],
                rules=":- adj(X,Y), color(X,C), color(Y,C).",
                tests=[{"name": "clash", "input": "adj(1,2). color(1,r). color(2,r).", "expect": {"models": 0}},
                       {"name": "fine", "input": "adj(1,2). color(1,r). color(2,g).", "expect": {"models": 1}}])
    assert "Step no clash written" in said and "all 2 pass" in said, said
    assert "tri: pass" in said or "all 1 examples pass" in said or "examples pass" in said, said
    refused = call("step", name="half", inputs="node/1", outputs="", rules="p(X) :- node(X).")
    assert "Not written" in refused and "outputs: none given" in refused


def test_a_template_of_the_program_declared_with_names_for_its_arguments(tmp_path):
    from tiger import templates
    n = colouring(tmp_path)
    own = ('__template__("pairs").\n    __input__(edge(From,To), "the edges").\n'
           '    __output__(adj(A,B), "both ways").\n    mine(X,Y) :- edge(X,Y).\n    adj(X,Y) :- mine(X,Y).\n'
           '    adj(Y,X) :- mine(X,Y).\n__end__.\n')
    assert templates.declared(own) == {"input": {("edge", 2)}, "output": {("adj", 2)}}
    assert "__mine(" in templates.localized(own) and " mine(" not in templates.localized(own)  # its own, not shared
    n.write_solution(own)
    said = caller(n)("apply_template", name="pairs", mapping={"edges": "edge"})
    assert said.startswith("Not written:") and "has no predicate edges" in said  # checked, not written unchecked
