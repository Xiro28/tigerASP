"""Make the modules of tigerASP importable from the tests (they are plain files, not a package)."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


@pytest.fixture(autouse=True)
def no_template_designer(request, monkeypatch):
    """The fake LLMs of the tests answer the writers in order: the template designer writes no tests (no LLM call),
    except in the tests about it (template_designer in their name)."""
    if "template_designer" not in request.node.name:
        from core import template_designer
        monkeypatch.setattr(template_designer, "design", lambda ask, subtask, llm=None: [])
