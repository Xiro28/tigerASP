"""The two corrections of the diagnosis: a message of clingo that is not UTF-8, and a model that reasons only without a schema."""
import json

import pytest

from core import llm as layer
from core.asp import ast


@pytest.mark.parametrize("bad", ["a :- b\u300d.", "a(18\u09f71..8).", "a :- \u201cb\u201d."])
def test_strange_characters_do_not_end_the_process(bad):
    said = []
    with pytest.raises(RuntimeError):
        ast.parse_string(bad, lambda s: None, logger=lambda code, m: said.append(m))
    assert said


class Streamed:
    status_code = 200

    def __init__(self, parts):
        self.parts = parts

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def iter_lines(self):
        return iter(json.dumps(p) for p in self.parts)


def served(monkeypatch, under, without):
    """A model that thinks (or not) under a schema and without it; the requests it got."""
    sent = []

    def stream(method, url, json, **_):
        sent.append(json)
        thought = (under if "format" in json else without) if json.get("think") else ""
        return Streamed(([{"message": {"thinking": thought}}] if thought else []) + [{"message": {"content": "{}"}, "done": True}])
    monkeypatch.setattr(layer.httpx, "stream", stream)
    return sent


ASK, SCHEMA = [{"role": "user", "content": "x"}], {"type": "object"}


@pytest.mark.parametrize("under, without, apart, asked", [("t", "t", False, [True]), ("", "t", True, [True, False]), ("", "", False, [True, False])])
def test_found_once_at_the_start(monkeypatch, under, without, apart, asked):
    sent, llm = served(monkeypatch, under, without), layer.LLM()
    llm.find_reasoning()
    assert llm.reasons_apart is apart and ["format" in s for s in sent] == asked and llm.calls == 0 and not llm.usage
    sent.clear()
    message = llm.chat(ASK, think="true", schema=SCHEMA)
    assert len(sent) == 1 and ("format" in sent[0]) is not apart  # a turn asks no question of its own
    assert (message["content"] == "") is apart and not llm.cut
    assert llm.chat(ASK, think="false", schema=SCHEMA)["content"] == "{}" and "format" in sent[-1]


@pytest.mark.parametrize("given, apart", [("0", False), ("1", True)])
def test_set_by_hand(monkeypatch, given, apart):
    sent, llm = served(monkeypatch, "", "t"), layer.LLM(think_apart=given)
    llm.find_reasoning()
    assert llm.reasons_apart is apart and not sent


def test_a_server_that_fails_changes_nothing(monkeypatch):
    def broken(*_, **__):
        raise layer.httpx.ConnectError("down")
    monkeypatch.setattr(layer.httpx, "stream", broken)
    llm = layer.LLM()
    llm.find_reasoning()
    assert llm.reasons_apart is False


def test_a_run_of_a_benchmark_keeps_what_was_found():
    from bench import with_seed
    assert with_seed(layer.LLM(reasons_apart=True), 1).reasons_apart
