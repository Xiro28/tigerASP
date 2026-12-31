"""The settings file (run.py): tigerASP's .env, else the one of agentic-asp-solver, which does not give the temperature."""

import os

import pytest

import run
from core.llm import LLM


@pytest.fixture
def files(tmp_path, monkeypatch):
    """The two .env files' places, and an environment that is put back."""
    monkeypatch.setattr(run, "ROOT", tmp_path / "tiger")
    monkeypatch.setattr(os, "environ", {k: v for k, v in os.environ.items() if k not in ("MODEL_NAME", "TEMPERATURE", "TOP_P", "TOP_K")})
    for name in ("tiger", "agentic-asp-solver"):
        (tmp_path / name).mkdir()
    (tmp_path / "agentic-asp-solver" / ".env").write_text("MODEL_NAME=other:1b\nTEMPERATURE=0.0\nTOP_K=7\n")
    return tmp_path


def test_the_model_and_the_temperature_of_the_other_project_are_not_read(files):
    run.load_settings()
    llm = LLM.from_env()
    assert llm.model == "qwen3.8:27b" and llm.sampling == {"temperature": 0.6, "top_p": 0.95, "top_k": 7}


def test_a_temperature_of_tiger_is_kept(files):
    (files / "tiger" / ".env").write_text("TEMPERATURE=0.3\n")
    run.load_settings()
    assert LLM.from_env().temperature == 0.3


def test_the_environment_and_a_file_asked_for_are_kept(files):
    run.load_settings(files / "agentic-asp-solver" / ".env")
    assert LLM.from_env().temperature == 0.0
    os.environ["TEMPERATURE"] = "0.9"
    run.load_settings()
    assert LLM.from_env().temperature == 0.9
