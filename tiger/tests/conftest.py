"""Settings shared by the tests of tiger."""

import pytest


@pytest.fixture(autouse=True)
def templates_by_words(monkeypatch):
    """Templates searched by words (TIGER_EMBED_MODEL=off): no server in the tests. The tests of the semantic search
    give it a model of their own."""
    monkeypatch.setenv("TIGER_EMBED_MODEL", "off")
    monkeypatch.delenv("TIGER_EMBED_URL", raising=False)  # the model's server, as the tests of embeddings expect
    monkeypatch.delenv("TIGER_EMBED_KEY", raising=False)


@pytest.fixture(autouse=True)
def checks_forgotten():
    from tiger import checks
    checks.forget_checks()
    yield
    checks.forget_checks()


@pytest.fixture(autouse=True)
def defaults(monkeypatch):
    """The arms of the experiment as they are by default."""
    for name in ("TIGER_TEMPLATES", "TIGER_SUBMIT", "TIGER_SUBMIT_URL", "TIGER_ISOLATED"):
        monkeypatch.delenv(name, raising=False)
