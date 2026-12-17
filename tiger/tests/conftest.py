"""Settings shared by the tests of tiger."""

import pytest


@pytest.fixture(autouse=True)
def one_program(monkeypatch):
    """Sessions write one program (TIGER_DECOMPOSE=never), as most tests script them: the tests of planning and
    decomposition set their mode themselves (Session(decompose=...), or this variable)."""
    monkeypatch.setenv("TIGER_DECOMPOSE", "never")
