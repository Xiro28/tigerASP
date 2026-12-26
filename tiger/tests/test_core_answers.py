"""The exact answers of the tools on small generic programs (graph colouring, a tiny rota), recorded before the
ASP logic moved out of tools.py into core modules (HANDOFF-refactoring.md, phase 2), and compared after: tiger's own
agent (Workbench), the MCP server and the Claude Code hook give the same answers as before. The answers are in
core_answers.json, beside this file.

    TIGER_RECORD_ANSWERS=1 poetry run pytest tiger/tests/test_core_answers.py   records them again (only for a
                                                                               reviewed change of the answers)
"""

import asyncio
import json
import os
import re
from pathlib import Path

import pytest
import yaml

from tiger import claude_code, mcp_server
from tiger.node import Node, init

ANSWERS = Path(__file__).with_name("core_answers.json")

COLOURING = """Colour each node with one of three colours (1, 2, 3) so that the two ends of an edge differ."""
TRIANGLE = "node(1..3). edge(1,2). edge(2,3). edge(1,3).\n"
PATH = "node(1..2). edge(1,2).\n"
GOOD = ("col(1..3).\n"
        "{ color(X,C) : col(C) } = 1 :- node(X).\n"
        ":- edge(X,Y), color(X,C), color(Y,C).\n")
REDUNDANT = GOOD + ":- color(X,C), color(X,D), C != D.\n"  # implied by the choice: no example tests it
LOOSE = "col(1..3).\n{ color(X,C) : col(C) } = 1 :- node(X).\n"
SYNTAX = "col(1..3)\n{ color(X,C) : col(C) } = 1 :- node(X).\n"
UNSAFE = "color(X,C) :- node(X).\n"
ENDLESS = GOOD + "dist(X,0) :- node(X).\ndist(Y,D+1) :- dist(X,D), edge(X,Y).\n"
WRONG_MAP = GOOD + ('__apply_template__("@dumbo/reachable nodes", (reach, seen), (link, edge), '
                    '(start, __start)).\n')


def colouring(tmp_path: Path) -> Node:
    n = init(tmp_path / "colouring", "Colouring", ["node/1", "edge/2"], ["color/2"], COLOURING)
    (n.path / "examples" / "triangle.in.lp").write_text(TRIANGLE)
    (n.path / "examples" / "triangle.expect.yaml").write_text(yaml.safe_dump({"models": 6}))
    (n.path / "examples" / "path.in.lp").write_text(PATH)
    (n.path / "examples" / "path.expect.yaml").write_text(yaml.safe_dump(
        {"contains": ["color(1,1). color(2,2)."], "rejects": ["color(1,1). color(2,1)."]}))
    return n


def normal(text: str, tmp_path: Path) -> str:
    """The text without what changes from run to run: the folder, times."""
    text = re.sub(r"\d+\.\d+ ?s\b", "<S>s", text.replace(str(tmp_path), "<TMP>"))
    lines, block = [], []  # the answer sets clingo lists, in any order
    for line in text.split("\n") + [""]:
        if re.match(r"answer set \d+", line):
            block.append(re.sub(r"^answer set \d+", "answer set", line))
            continue
        lines += sorted(block) + [line]
        block = []
    return "\n".join(lines[:-1])


def workbench_answers(tmp_path: Path) -> list:
    from tiger.tools import Workbench
    n = colouring(tmp_path)
    bench = Workbench(n)
    said = [("read empty", bench.read()), ("check empty", bench.check()),
            ("run empty", bench.run("triangle")),
            ("write syntax", bench.write(SYNTAX)), ("write unsafe", bench.write(UNSAFE)),
            ("write loose", bench.write(LOOSE)), ("read", bench.read()),
            ("edit missing", bench.edit("nothing like this", "x")),
            ("edit twice", bench.edit("col", "colour")),
            ("edit good", bench.edit(LOOSE, REDUNDANT)),
            ("check", bench.check()), ("read expanded", bench.read(expanded=True)),
            ("run example", bench.run("triangle", show="col")),
            ("run example list", bench.run("path", show=["col/1"])),
            ("run facts", bench.run("node(1..4). edge(1,2). edge(2,3). edge(3,4). edge(4,1).", show="edge")),
            ("run no example", bench.run("square")),
            ("run alone unsat", bench.run("node(1).", rules="a :- node(1).\n:- a.", draft=False)),
            ("run rejects", bench.run("triangle", rules=":- color(1,1).\n:- color(1,2).\n:- color(1,3).")),
            ("run alone", bench.run("p(1). p(2).", rules="q(X) :- p(X), X > 1.", draft=False)),
            ("run error", bench.run("triangle", rules="r(X) :- .", draft=False)),
            ("run unsafe", bench.run("triangle", rules="r(X) :- node(Y).", draft=False)),
            ("write endless", bench.write(ENDLESS)), ("write wrong map", bench.write(WRONG_MAP)),
            ("template", bench.template("@dumbo/reachable nodes")),
            ("template none", bench.template("@dumbo/no such template")),
            ("submit", bench.submit("as it is")),
            ("done", bench.done("passes"))]
    return said


def stepwise_answers(tmp_path: Path) -> list:
    from tiger.tools import Workbench
    n = colouring(tmp_path)
    bench = Workbench(n, plan_first=True)
    parts = [{"name": "colours", "does": "the colours there are", "defines": ["col/1"], "template": "none"},
             {"name": "adjacent", "does": "the nodes an edge joins, both ways", "defines": ["adj/2"],
              "template": "none"},
             {"name": "proper", "does": "one colour per node, the ends of an edge differ", "defines": ["color/2"],
              "template": "none"}]
    said = [("write before plan", bench.write(GOOD)),
            ("plan", bench.plan(parts, [], False, "colours, a guess, a check")),
            ("next_step empty", bench.next_step()),
            ("write step 1", bench.write("col(1..3).\n")),
            ("next_step 1", bench.next_step("the colours")),
            ("next_step 1 again", bench.next_step("as it is")),
            ("edit step 2", bench.edit("col(1..3).\n", "col(1..3).\nadj(X,Y) :- edge(X,Y).\nadj(Y,X) :- edge(X,Y).\n")),
            ("edit step 2 unsat", bench.edit("adj(Y,X) :- edge(X,Y).\n", "adj(Y,X) :- edge(X,Y).\n:- adj(1,2).\n")),
            ("next_step 2 unsat", bench.next_step("rejects")),
            ("edit step 2 back", bench.edit(":- adj(1,2).\n", "")),
            ("next_step 2", bench.next_step("the guess")),
            ("next_step 3", bench.next_step("as it is")),
            ("edit step 3", bench.edit("adj(Y,X) :- edge(X,Y).\n", "adj(Y,X) :- edge(X,Y).\n"
                                       "{ color(X,C) : col(C) } = 1 :- node(X).\n:- adj(X,Y), color(X,C), color(Y,C).\n"))]
    return said


def mcp_answers(tmp_path: Path) -> list:
    n = colouring(tmp_path)
    server = mcp_server.server(n.path)

    def call(tool: str, **arguments) -> str:
        result = asyncio.run(server.call_tool(tool, arguments))
        return "\n".join(c.text for c in result.content)
    return [("check empty", call("check")), ("run empty", call("run", input="triangle")),
            ("write syntax", call("write_solution", program=SYNTAX)),
            ("write unsafe", call("write_solution", program=UNSAFE)),
            ("write loose", call("write_solution", program=LOOSE)),
            ("edit missing", call("edit_solution", old_text="nothing like this", new_text="x")),
            ("edit twice", call("edit_solution", old_text="col", new_text="colour")),
            ("edit good", call("edit_solution", old_text=LOOSE, new_text=REDUNDANT)),
            ("check", call("check")),
            ("run example", call("run", input="triangle", show="col")),
            ("run facts", call("run", input="node(1..2). edge(1,2).", show="node, edge/2")),
            ("run no example", call("run", input="square")),
            ("run alone unsat", call("run", input="node(1).", rules="a :- node(1).\n:- a.", solution_too=False)),
            ("run rules", call("run", input="triangle", rules=":- color(1,1).\n:- color(1,2).\n:- color(1,3).")),
            ("run alone", call("run", input="p(1). p(2).", rules="q(X) :- p(X), X > 1.", solution_too=False)),
            ("write endless", call("write_solution", program=ENDLESS)),
            ("write wrong map", call("write_solution", program=WRONG_MAP)),
            ("find_templates", call("find_templates", query="nodes reachable from a start")),
            ("template", call("template", name="@dumbo/reachable nodes")),
            ("skill", call("skill", name="debugging"))]


def hook_answers(tmp_path: Path) -> list:
    n = colouring(tmp_path)
    said = []
    for label, program in (("syntax", SYNTAX), ("loose", LOOSE), ("redundant", REDUNDANT), ("wrong map", WRONG_MAP)):
        n.write_solution(program)
        said.append((label, claude_code.results(Node(n.path), set())))
    return said


def functions_answers(tmp_path: Path) -> list:
    from tiger.tools import empty_template_inputs, endless, run_errors, run_program, uncommented
    from tiger import checks
    n = colouring(tmp_path)
    said = [("run_program " + p[:20], run_program(n, p, "triangle", ["col"])) for p in (GOOD, LOOSE, SYNTAX, UNSAFE)]
    said += [("run_program judge", run_program(n, GOOD, "node(1). edge(1,1).", ["color"], judge=True))]
    said += [("run_errors " + p[:20], "\n".join(run_errors(n, p, checks.check_all(n, code=p))))
             for p in (SYNTAX, UNSAFE, GOOD)]
    said += [("empty_template_inputs", "\n".join(empty_template_inputs(n, WRONG_MAP))),
             ("endless", "\n".join(endless(ENDLESS))),
             ("uncommented", uncommented("a. % a fact\n%* a block *%\nb(\"%\").\n\n"))]
    return said


SCENARIOS = {"workbench": workbench_answers, "stepwise": stepwise_answers, "mcp": mcp_answers,
             "hook": hook_answers, "functions": functions_answers}


@pytest.mark.parametrize("scenario", sorted(SCENARIOS))
def test_the_answers_are_as_recorded(scenario, tmp_path):
    now = [[label, normal(text, tmp_path)] for label, text in SCENARIOS[scenario](tmp_path)]
    recorded = json.loads(ANSWERS.read_text()) if ANSWERS.exists() else {}
    if os.environ.get("TIGER_RECORD_ANSWERS") == "1":
        recorded[scenario] = now
        ANSWERS.write_text(json.dumps(recorded, indent=1, sort_keys=True, ensure_ascii=False) + "\n")
    assert [label for label, _ in now] == [label for label, _ in recorded[scenario]]
    for (label, text), (_, before) in zip(now, recorded[scenario]):
        assert text == before, label
