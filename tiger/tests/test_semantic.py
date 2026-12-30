"""The semantic search of templates (tiger/semantic.py), with a fake embedding model: no server."""

import httpx
import pytest

from tiger import context, semantic
from tiger.node import init

TOPICS = ("grid", "line", "cycle", "reach", "group", "colo")


def fake(texts: list[str]) -> list[list[float]]:
    """A vector per text: how often it says each topic word (and 0.1, so none is zero)."""
    return [[text.lower().count(t) for t in TOPICS] + [0.1] for text in texts]


@pytest.fixture
def guess(tmp_path):
    return init(tmp_path / "g", "Guess", ["node/1", "edge/2"], ["color/2"])


@pytest.fixture
def embedding(monkeypatch, tmp_path):
    monkeypatch.setenv("TIGER_EMBED_MODEL", "fake-embed")
    monkeypatch.setenv("TIGER_CACHE", str(tmp_path / "cache"))
    monkeypatch.setattr(semantic, "_vectors", {})
    monkeypatch.setattr(semantic, "_failed", {})
    calls = []

    def embed(model, texts):
        calls.append(list(texts))
        return fake(texts)
    monkeypatch.setattr(semantic, "_embed", embed)
    return calls


def test_texts_are_ranked_by_meaning_and_embedded_once(embedding, tmp_path):
    texts = ["the rows and columns of a grid as lines", "a hamiltonian cycle", "nodes reached from a start"]
    scores = semantic.rank("every line of the grid", texts)
    assert scores[0] == max(scores) and len(embedding) == 1
    assert semantic.cache_file("fake-embed").exists() and semantic.cache_file("fake-embed").is_relative_to(tmp_path)
    semantic._vectors.clear()  # a new process: the cache on disk
    assert semantic.rank("a cycle through every node", texts)[1] == max(semantic.rank("a cycle", texts))
    assert all(t not in texts for call in embedding[1:] for t in call)  # only the queries were embedded again


def test_no_model_or_a_failing_server_is_no_semantic_search(embedding, monkeypatch):
    monkeypatch.setenv("TIGER_EMBED_MODEL", "off")
    assert semantic.rank("a cycle", ["a cycle"]) is None and not embedding

    def down(model, texts):
        embedding.append(texts)
        raise httpx.ConnectError("down")
    monkeypatch.setenv("TIGER_EMBED_MODEL", "fake-embed")
    monkeypatch.setattr(semantic, "_embed", down)
    assert semantic.rank("a cycle", ["a cycle"]) is None and len(embedding) == 1
    assert semantic.rank("a cycle", ["a cycle"]) is None and len(embedding) == 1  # not asked again for a while


def test_templates_are_matched_by_meaning_with_a_threshold_and_by_words_without(embedding, guess, monkeypatch):
    found = [name for name, _ in context.matching(guess, "every line of the grid", 3)]
    assert len(found) == 3 and all("grid" in n or "line" in n for n in found)
    close = [name for name, _ in context.matching(guess, "a colouring of the graph", 10, similar=0.9)]
    assert "@dumbo/graph coloring" in close and len(close) < 10  # the rest is less similar
    monkeypatch.setenv("TIGER_EMBED_MODEL", "off")  # by words: dumbo-asp's search
    assert context.matching(guess, "hamiltonian cycle", 3)[0][0] == "@dumbo/hamiltonian cycle"


def test_plain_words_are_embedded_with_their_template_and_never_shown(embedding, guess):
    from dumbo_asp.primitives.templates import Template
    names = {e.name for e in Template.catalogue_entries()}
    texts = {name: (summary, text) for name, summary, text in context._candidates(guess)}
    for name, plain in context.PLAIN_WORDS.items():
        assert f"@dumbo/{name}" in names  # a real template
        summary, text = texts[f"@dumbo/{name}"]
        assert plain in text and plain not in summary
        assert plain not in context.template_doc(guess, f"@dumbo/{name}")


@pytest.mark.parametrize("query, name", [
    ("every region is a filled rectangle", "rectangular regions of grid cells"),
    ("cells enclosed by barriers", "cells enclosed in grid"),
    ("chosen edges form a forest", "undirected forest"),
])
def test_a_step_a_generated_template_does_finds_it_only_when_they_are_visible(guess, monkeypatch, query, name):
    """In the round of 23 Dec find_templates seemed to rank these low: they were hidden, not candidates at all."""
    from tiger import generated
    monkeypatch.setenv(generated.ENV, "1")
    assert f"@dumbo/{name}:" in context.find_templates(guess, query)
    monkeypatch.delenv(generated.ENV)
    assert f"@dumbo/{name}:" not in context.find_templates(guess, query)


def test_searches_at_once_embed_the_catalogue_once(embedding, monkeypatch):
    import time
    from concurrent.futures import ThreadPoolExecutor
    slow = semantic._embed
    monkeypatch.setattr(semantic, "_embed", lambda model, texts: (time.sleep(0.2), slow(model, texts))[1])
    texts = ["the rows of a grid", "a hamiltonian cycle", "nodes reached from a start"]
    with ThreadPoolExecutor(4) as pool:
        scores = list(pool.map(lambda q: semantic.rank(q, texts), ["a cycle", "a grid", "a line", "a group"]))
    assert all(len(s) == 3 for s in scores)
    assert sum("a hamiltonian cycle" in call for call in embedding) == 1


def test_a_run_starts_with_the_catalogue_embedded(embedding, guess, monkeypatch, tmp_path):
    context.find_templates(guess, "a cycle")  # this process's cache: the catalogue, and a query
    context.seed_search(guess, tmp_path / "run")
    embedding.clear()
    monkeypatch.setenv("TIGER_CACHE", str(tmp_path / "run"))
    monkeypatch.setattr(semantic, "_vectors", {})  # the run's own process
    context.find_templates(guess, "nodes of one group")
    assert [len(call) for call in embedding] == [1]  # the query only
