"""tiger's generated templates (tiger/generated.py): registered in dumbo-asp's core, hidden unless
TIGER_GENERATED_TEMPLATES=1, and passing their own tests."""

from tiger import asp, context, generated, templates
from tiger.node import init

CENTROIDS = ('town(a;b;c). road(a,b). road(b,c).\n'
             '__apply_template__("@dumbo/tree centroids", (node, town), (link, road), (centroid, hub)).\n')


def guess(tmp_path):
    return init(tmp_path / "g", "Guess", ["node/1", "edge/2"], ["color/2"])


def test_the_generated_templates_are_hidden_by_default(tmp_path, monkeypatch):
    monkeypatch.delenv(generated.ENV, raising=False)
    node = guess(tmp_path)
    assert len(generated.names()) == 6 and "@dumbo/tree centroids" in generated.names()
    assert not {i.name for i in templates.catalogue(node)} & set(generated.names())
    assert "tree centroids" not in context.find_templates(node, "tree centroids")
    try:
        templates.expand(node, CENTROIDS)
        assert False, "a hidden template was expanded"
    except ValueError as e:
        assert "hidden" in str(e)


def test_visible_they_are_listed_and_applied(tmp_path, monkeypatch):
    monkeypatch.setenv(generated.ENV, "1")
    node = guess(tmp_path)
    assert set(generated.names()) <= {i.name for i in templates.catalogue(node)}
    assert "@dumbo/tree centroids" in context.find_templates(node, "tree centroids")
    result = asp.solve(templates.expand(node, CENTROIDS), 1, 20)
    assert result.status == "SAT" and [a for a in result.models[0].atoms if a.startswith("hub(")] == ["hub(b)"]


def test_the_generated_templates_pass_their_tests():
    from dumbo_asp.primitives.programs import SymbolicProgram
    text = generated.FILE.read_text()
    for name in generated.names():  # defined again under other names: the core ones are registered already
        text = text.replace(f'"{name}"', f'"{name.replace("@dumbo/", "x/")}"')
    outcomes = templates.Template.test_program(SymbolicProgram.parse(text))
    assert len(outcomes) == 22 and all("PASS" in str(o) for o in outcomes), [str(o) for o in outcomes]
