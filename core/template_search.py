"""Template search: the decomposer finds the templates of the library with a tool, instead of their whole catalogue in
its system prompt (a small RAG).

The decomposer calls search_templates with keywords of the piece it needs ("graph, reachability, acyclic"); the
keywords are embedded by the embedding model of the Ollama server (EMBED_MODEL, default qwen3-embedding:8b, the best
in a study of 2026-11-30 on the library; EMBED_URL, default the LLM's server) and compared (cosine) with the embedding of every template
(its name, description and predicates, computed once per process); the tool answers with the TOP (8) closest
templates, in the format of the catalogue, closest first. The decomposer then names one or more of them in a
subtask ("templates": [...]).
"""

import threading

import httpx
import numpy as np

from core.asp import forms
from core.llm import LLM, env

TOP = 8  # templates returned by one search
EMBED_MODEL = "qwen3-embedding:8b"  # the default embedder (it found the right template best, 2026-11-30)
EMBED_CTX = 2048  # tokens of context of the embedder: a template is at most ~150 (Ollama's default, 40960, takes 11 GB)
INSTRUCTION = ("Instruct: Given keywords of a piece of a combinatorial problem, retrieve the Answer Set Programming "
               "template that implements it\nQuery: ")  # what qwen3-embedding puts before a query (none before a document)
DESCRIPTION = ("Search the library of tested ASP templates: give keywords of the piece you need, comma separated "
               "(e.g. \"graph, reachability, acyclic\" or \"latin square, all different\"); it returns the closest "
               "templates, with their name, description and predicates.")
_vectors: dict[tuple, np.ndarray] = {}  # (url, model, names) -> the embeddings of the templates, one row each
_lock = threading.Lock()


def catalogue(templates: list) -> str:
    """The templates as the decomposer sees them: name, description, and the predicates read and defined in the form
    of the template's code (assign((Row,Col),Value): 2 arguments, the first a pair)."""
    return "\n".join(f'- "{t.name}": {t.description} Reads {written(t, t.inputs)}; defines {written(t, t.outputs)}.' for t in templates)


def written(template, signatures: list[str]) -> str:
    """Predicates as the template's code writes them."""
    found = forms(template.code)
    return ", ".join(found.get(s, s) for s in signatures) or "nothing"


class Search:
    """search(keywords): the templates closest to the keywords, as catalogue text."""

    def __init__(self, templates: list, llm: LLM):
        self.templates = templates
        self.url = env("EMBED_URL", llm.base_url).rstrip("/").removesuffix("/v1")  # the Ollama server of the embedder (default: the LLM's)
        self.headers = llm._headers() if self.url == llm.base_url.rstrip("/").removesuffix("/v1") else {}
        self.model = env("EMBED_MODEL", EMBED_MODEL)  # the embedder of the template search

    def __call__(self, keywords: str) -> str:
        if not keywords.strip():
            return "give some keywords of the piece you need, comma separated"
        scores = self.vectors() @ self.embed([self.prefixed(keywords, "search_query")])[0]
        best = np.argsort(-scores)[:TOP]
        return catalogue([self.templates[i] for i in best])

    def vectors(self) -> np.ndarray:
        """The embeddings of the templates (computed once per server, model and library)."""
        key = (self.url, self.model, tuple(t.name for t in self.templates))
        with _lock:
            if key not in _vectors:
                _vectors[key] = self.embed([self.prefixed(catalogue([t]), "search_document") for t in self.templates])
            return _vectors[key]

    def embed(self, texts: list[str]) -> np.ndarray:
        """The embeddings of the texts, normalized (their dot product is the cosine)."""
        response = httpx.post(f"{self.url}/api/embed", json={"model": self.model, "input": texts, "options": {"num_ctx": EMBED_CTX}},
                              headers=self.headers, timeout=120)
        response.raise_for_status()
        found = np.array(response.json()["embeddings"], dtype=float)
        return found / np.linalg.norm(found, axis=1, keepdims=True)

    def prefixed(self, text: str, task: str) -> str:
        """What the model wants before the text: nomic-embed-text the task (search_query: / search_document:),
        qwen3-embedding the instruction before a query."""
        if self.model.startswith("nomic"):
            return f"{task}: {text}"
        return INSTRUCTION + text if self.model.startswith("qwen3-embedding") and task == "search_query" else text
