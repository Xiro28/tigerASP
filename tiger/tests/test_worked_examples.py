"""The programs shown in the always-on prompts (system.md; CLAUDE.md, Kilo's AGENTS.md): they run as they are shown and
give the right answers, every template and predicate they name is real, and they are the same in both."""

import re
from pathlib import Path

import pytest
from dumbo_asp.primitives.templates import Template

from tiger import asp, claude_code, context, templates
from tiger.node import Node

START, END = "Three small programs", ":- cooks(D,P), cleans(D,P).\n"
FACTS = {
    "press": "horizon(6). job(a;b;c). lasts(a,2). lasts(b,1). lasts(c,2). on_press(a,p). on_press(b,p). "
             "on_press(c,q). needed_by(a,c). cleaning(p,0).",
    "stalls": "helper(ann;bo;cy). stall(tea;books). room_for(tea,2). room_for(books,2). dislikes(ann,tea). "
              "metres(ann,tea,1). metres(ann,books,9). metres(bo,tea,3). metres(bo,books,5). metres(cy,tea,2). "
              "metres(cy,books,7).",
    "rota": "day(1..3). most(2). can_cook(ann;bo). can_clean(ann;bo).",
}


def shown(text: str) -> str:
    return text[text.index(START):text.index(END) + len(END)]


def programs() -> dict[str, str]:
    text = shown(context.prompt_file("system").read_text())
    blocks = [b for b in re.split(r"\n(?=\S)", text) if "\n    " in b]
    found = ["\n".join(line[4:] for line in b.splitlines() if line.startswith("    ")) for b in blocks]
    return dict(zip(FACTS, found, strict=True))


@pytest.fixture
def node(tmp_path):
    (tmp_path / "problem.md").write_text("---\ninput: [p/1]\noutput: [q/1]\n---\n# A problem\n")
    return Node(tmp_path)


def answers(node, name: str) -> tuple[set[frozenset], list]:
    result = asp.solve(templates.expand(node, programs()[name]) + "\n" + FACTS[name], 0, 20)
    assert result.status == "SAT", result.error
    return result


def atoms(model, *names) -> set[str]:
    return {a for a in model.atoms if asp.predicate(a)[0] in names}


def test_both_prompts_show_the_same_programs(node):
    system = shown(context.prompt_file("system").read_text())
    assert shown(claude_code.GUIDE.read_text()) == system
    assert shown(claude_code.guide(node, "mcp")) == system


def test_the_print_shop_ends_as_early_as_it_can(node):
    best = answers(node, "press").models[-1]  # a and b on p from 1 (p cleaned at 0), c after a
    assert atoms(best, "last_end") == {"last_end(5)"}
    assert atoms(best, "begins") >= {"begins(a,1)", "begins(c,3)"}


def test_the_fair_puts_the_helpers_first_and_the_walking_second(node):
    result = answers(node, "stalls")
    assert atoms(result.models[-1], "helps_at") == {"helps_at(ann,books)", "helps_at(bo,tea)", "helps_at(cy,tea)"}
    assert list(result.models[-1].cost) == [0, 14]  # the other way round ann would go to tea, at 1 metre


def test_the_rota_is_applied_twice(node):
    models = answers(node, "rota").models
    assert len(models) == 2
    assert all(len(atoms(m, "cooks")) == len(atoms(m, "cleans")) == 3 for m in models)


def test_every_template_and_mapping_is_real_and_every_step_has_its_line():
    entries = {n: e for e in Template.catalogue_entries() for n in (e.name, *e.templates)}
    for code in programs().values():
        assert "% step: " in code and all(" -> " in line for line in code.splitlines() if line.startswith("% step"))
        for name, pairs in templates.calls(code):
            if name in entries:
                assert name not in templates.hidden_by_default()
                assert {old for old, _ in pairs} <= {p.name for p in entries[name].interface}, name
            else:
                assert f'__template__("{name}")' in code
        for named in re.findall(r"@dumbo/[a-z0-9 -]+[a-z]", code):
            assert named in entries


def test_the_levels_example_minimizes_the_higher_level_first():
    for text in (context.prompt_file("system").read_text(), claude_code.GUIDE.read_text(),
                 (context.PROMPTS / "skills" / "optimization.md").read_text()):
        assert "higher `@N` is the more important criterion" in text
        rules = "\n".join(re.findall(r"^\s+(:~ (?:cancelled|moved)\(L\)\. \[.*\])$", text, re.M))
        result = asp.solve("{ cancelled(x) ; moved(1..3) } . :- not cancelled(x), #count { L : moved(L) } < 3.\n"
                           + rules, 0, 20)
        assert atoms(result.models[-1], "cancelled", "moved") == {"moved(1)", "moved(2)", "moved(3)"}


def test_kilo_is_told_to_search_with_its_tool(node):
    said = claude_code.guide(node, "mcp")
    step = said[said.index("**Before the first draft**"):said.index("A template is a tested piece")]
    assert "`find_templates`" in step and "tiger templates" not in step
    assert "tiger templates . --search" in claude_code.guide(node)
