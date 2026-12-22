"""Settings shared by the tests of tiger."""

import pytest


@pytest.fixture(autouse=True)
def one_program(monkeypatch):
    """Sessions write one program (TIGER_DECOMPOSE=never), as most tests script them: the tests of planning and
    decomposition set their mode themselves (Session(decompose=...), or this variable)."""
    monkeypatch.setenv("TIGER_DECOMPOSE", "never")


@pytest.fixture(autouse=True)
def one_subagent_at_a_time(monkeypatch):
    """Sibling subproblems one after the other (TIGER_SUBAGENTS=1): a scripted model plays its turns in order. The
    tests of subagents at once set it themselves."""
    monkeypatch.setenv("TIGER_SUBAGENTS", "1")


@pytest.fixture(autouse=True)
def no_template_check(monkeypatch):
    """No templates named at the first plan or decompose (TIGER_TEMPLATE_CHECK=0): scripted sessions plan once. The
    tests of the check set it themselves."""
    monkeypatch.setenv("TIGER_TEMPLATE_CHECK", "0")


@pytest.fixture(autouse=True)
def templates_by_words(monkeypatch):
    """Templates searched by words (TIGER_EMBED_MODEL=off): no server in the tests. The tests of the semantic search
    give it a model of their own."""
    monkeypatch.setenv("TIGER_EMBED_MODEL", "off")
    monkeypatch.delenv("TIGER_EMBED_URL", raising=False)  # the model's server, as the tests of embeddings expect
    monkeypatch.delenv("TIGER_EMBED_KEY", raising=False)


@pytest.fixture(autouse=True)
def no_comparison(monkeypatch):
    """done asks for no comparison with an independent encoding (TIGER_COMPARE=0): scripted sessions end at done. The
    tests of the comparison set it themselves."""
    monkeypatch.setenv("TIGER_COMPARE", "0")


@pytest.fixture(autouse=True)
def no_review(monkeypatch):
    """done at the root asks no reviewer (TIGER_REVIEW=0): scripted sessions have no turns for it. The tests of the
    review give a reviewer of their own."""
    monkeypatch.setenv("TIGER_REVIEW", "0")


@pytest.fixture(autouse=True)
def no_plan_first(monkeypatch):
    """A fresh node is written at once (TIGER_PLAN=0): most scripted sessions start with write. The tests of the plan
    set it themselves."""
    monkeypatch.setenv("TIGER_PLAN", "0")


@pytest.fixture(autouse=True)
def checks_forgotten():
    from tiger import checks
    checks.forget_checks()
    yield
    checks.forget_checks()


@pytest.fixture(autouse=True)
def meanings_optional(monkeypatch):
    """decompose and interface take subproblems without the meanings of their predicates (TIGER_MEANINGS=0), as
    most tests script them. The tests of the meanings set it themselves."""
    monkeypatch.setenv("TIGER_MEANINGS", "0")


@pytest.fixture(autouse=True)
def decompose_code_optional(monkeypatch):
    """decompose takes subproblems without this node's program (TIGER_DECOMPOSE_CODE=0), as most tests script them.
    The tests of the program required set it themselves."""
    monkeypatch.setenv("TIGER_DECOMPOSE_CODE", "0")
