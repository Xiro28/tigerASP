"""The programs in what agents read (tiger/prompts), with the templates and without: each ```asp block runs, and does what its
last line claims (`% => 4 answer sets`, `% => optimum 1, 3`, `% => has p(1) q(2)`: in every answer set that counts); the
tests inside its templates pass; every @dumbo template named in the texts exists and is not hidden."""

import re
from pathlib import Path

import pytest
from dumbo_asp.primitives.programs import SymbolicProgram
from dumbo_asp.primitives.templates import Template

from tiger import asp, bench, checks, mcp_server, results, skills, templates, testblocks, texts
from tiger.node import init

PACKAGE = Path(__file__).parent.parent
TEXTS = sorted((PACKAGE / "prompts").rglob("*.md"))
PROGRAMS = [pytest.param(block, id=f"{f.stem}-{'with' if on else 'without'}-{i}") for f in TEXTS for on in (True, False)
            if on or f.stem != "templates"
            for i, block in enumerate(re.findall(r"```asp\n(.*?)```", texts.shown(f.read_text(), on), re.S), 1)]


@pytest.mark.parametrize("program", PROGRAMS)
def test_a_program_in_the_text_does_what_it_says(program, tmp_path):
    node = init(tmp_path / "n", "N", [], [])
    [claim] = re.findall(r"^% => (.*)$", program, re.M)
    expanded = templates.expand(node, testblocks.strip(program))
    options = checks.OPTN if claim.startswith("optimum") else ()
    result = asp.solve(expanded, 0, 30, options=options)
    assert result.status == "SAT", result.error
    if m := re.fullmatch(r"(\d+) answer sets?", claim):
        assert len(result.optimal) == int(m[1])
    elif claim.startswith("optimum "):
        assert result.optimal[0].cost == [int(n) for n in claim.removeprefix("optimum ").split(",")]
    else:
        atoms = set(claim.removeprefix("has ").split())
        assert claim.startswith("has ") and all(atoms <= set(m.atoms) for m in result.models)
    own = {m.group(2) for m in templates.OWN_TEMPLATE.finditer(program)}
    tested = list(Template.test_program(SymbolicProgram.parse(program), lint=False)) if own else []
    assert own <= {o.template for o in tested} and all(o.passed for o in tested), [str(o) for o in tested]


def test_every_template_named_in_the_texts_exists(tmp_path):
    node = init(tmp_path / "n", "N", [], [])
    read = [f.read_text() for f in TEXTS] + [mcp_server.INSTRUCTIONS, bench.KILO_PROMPT]
    named = {" ".join(n.split()) for t in read for n in re.findall(r"@dumbo/[A-Za-z0-9][\w\s-]*?(?=[`\"])", t)}
    known = set(templates.all_names())
    assert len(named) > 30 and not {n for n in named if n not in known or templates.is_hidden(node, n)}


def test_without_templates_nothing_names_them(tmp_path, monkeypatch):
    import asyncio
    monkeypatch.setenv("TIGER_TEMPLATES", "off")
    server = mcp_server.server(init(tmp_path / "n", "N", [], []).path)
    tools = asyncio.run(server.list_tools())
    read = [results.guide(), texts.shown(bench.KILO_PROMPT), server.instructions, *(s.text + s.description for s in
            skills.available().values()), *(t.name + t.description + str(t.input_schema) for t in tools)]
    for text in read:
        assert "template" not in text.lower() and "@dumbo" not in text and "<!--" not in text
    monkeypatch.delenv("TIGER_TEMPLATES")
    assert "find_templates" in results.guide() and "<!--" not in results.guide()
