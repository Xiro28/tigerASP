"""The programs in what agents read (claude/CLAUDE.md, prompts/skills/*.md): each ```asp block runs, and does what its
last line claims (`% => 4 answer sets`, `% => optimum 1, 3`, `% => has p(1) q(2)`: in every answer set that counts); the
tests inside its templates pass; every @dumbo template named in the texts exists and is not hidden."""

import re
from pathlib import Path

import pytest

from tiger import asp, bench, checks, mcp_server, templates, testblocks
from tiger.node import init

PACKAGE = Path(__file__).parent.parent
TEXTS = [PACKAGE / "claude" / "CLAUDE.md", *sorted((PACKAGE / "prompts").rglob("*.md"))]
PROGRAMS = [pytest.param(block, id=f"{f.stem}-{i}") for f in TEXTS
            for i, block in enumerate(re.findall(r"```asp\n(.*?)```", f.read_text(), re.S), 1)]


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
    for m in templates.OWN_TEMPLATE.finditer(program):
        outcomes = testblocks.run_template(node, program, m.group(2))
        assert outcomes and all(o.ok for o in outcomes)


def test_every_template_named_in_the_texts_exists(tmp_path):
    node = init(tmp_path / "n", "N", [], [])
    texts = [f.read_text() for f in TEXTS] + [mcp_server.INSTRUCTIONS, mcp_server.MAPPING, bench.KILO_PROMPT]
    named = {" ".join(n.split()) for t in texts for n in re.findall(r"@dumbo/[A-Za-z0-9][\w\s-]*?(?=[`\"])", t)}
    known = set(templates.all_names(node))
    assert len(named) > 30 and not {n for n in named if n not in known or templates.is_hidden(node, n)}
