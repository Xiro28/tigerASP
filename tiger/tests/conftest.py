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
