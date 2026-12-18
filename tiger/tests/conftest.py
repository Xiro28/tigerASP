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
