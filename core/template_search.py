"""Template search: the tool search_templates (a small RAG). The keywords are embedded (EMBED_MODEL on
EMBED_URL) and compared (cosine) with every template's name, description and predicates; the TOP closest come back
in the format of the catalogue."""

import re
import threading

import httpx
import numpy as np

from core.asp import forms
from core.llm import LLM, env

TOP = 8  # templates returned by one search
PLAN_TOP = 6  # templates found for a plan
PLAN_PARTS = ("Choices", "Derived", "Conditions")  # the sections of a plan whose sentences are searched
SHORTEST = 25  # characters: a shorter line of a plan says no part of the problem ("It is wrong when:")
EMBED_MODEL = "qwen3-embedding:8b"  # the default embedder
EMBED_CTX = 2048  # tokens of context of the embedder: a template is at most ~150 (Ollama's default, 40960, takes 11 GB)
INSTRUCTION = ("Instruct: Given keywords of a piece of a combinatorial problem, retrieve the Answer Set Programming "
               "template that implements it\nQuery: ")  # what qwen3-embedding puts before a query (none before a document)
PLAN_INSTRUCTION = ("Instruct: Given a sentence that explains a part of a combinatorial problem, retrieve the Answer Set "
                    "Programming template that implements it\nQuery: ")
DESCRIPTION = ("Search the library of tested ASP templates: give keywords of the piece you need, comma separated "
               "(e.g. \"graph, reachability, acyclic\" or \"assignment, all different\"); it returns the closest "
               "templates, with their name, description and predicates.")
PARTS = ("Search the parts already solved, common to many problems: give keywords of the part of the problem, comma "
         "separated; it returns the closest ones, each with its name and what it does.")  # the same search, as PLAN sees it
PARTS_INSTRUCTION = "Instruct: Given a sentence of a problem, retrieve the known part that solves what it says\nQuery: "
_vectors: dict[tuple, np.ndarray] = {}  # (url, model, plain, names) -> the embeddings of the templates, one row each
_lock = threading.Lock()


def catalogue(templates: list) -> str:
    """The templates as search_templates shows them and as they come under the plan: name, description, and the predicates read and defined in the form
    of the template's code (assign((Row,Col),Value): 2 arguments, the first a pair)."""
    return "\n".join(f'- "{getattr(t, "call", t.name)}": {t.description} Reads {written(t, t.inputs)}; defines {written(t, t.outputs)}.'
                     + made_of(t) for t in templates)


def in_plain_words(templates: list) -> str:
    """The templates as PLAN shows them: name and what each does, in plain words."""
    return "\n".join(f'- "{t.call}": {t.plain}' for t in templates)


def problem_sentences(problem: str) -> list[str]:
    """The sentences of the text of a problem."""
    texts = (re.sub(r"^[\s\-*#\d.)]+", "", s).replace("**", "").strip()
             for line in problem.splitlines() for s in re.split(r"(?<=[.;])\s+", line))
    return list(dict.fromkeys(t for t in texts if len(t) >= SHORTEST))


def sentences(plan: str) -> list[str]:
    """The lines of a plan that explain a part of the problem: those of PLAN_PARTS (of all of it, without such sections)."""
    found, section = {True: [], False: []}, ""
    for line in plan.splitlines():
        if line.startswith("#"):
            section = line.strip("# ").rstrip(":")
        elif len(text := re.sub(r"^[\s\-*\d.)]+", "", line).strip()) >= SHORTEST:
            found[section in PLAN_PARTS].append(text)
    return found[True] or found[False]


def made_of(template) -> str:
    """What a composite template applies: its modules, each a template that can be applied alone ("" for a module)."""
    parts = getattr(template, "parts", [])
    return f' Made of: {", ".join(parts)} (each can be applied alone).' if parts else ""


def written(template, signatures: list[str]) -> str:
    """Predicates as the template's code writes them (a composite's: its rules expanded)."""
    found = forms(getattr(template, "rules", template.code))
    return ", ".join(found.get(s, s) for s in signatures) or "nothing"


class Embedder:
    """The embedder (EMBED_MODEL on EMBED_URL, by default the LLM's server): texts to normalized vectors. instruction:
    what qwen3-embedding puts before a query."""
    instruction = INSTRUCTION

    def __init__(self, llm: LLM):
        self.url = env("EMBED_URL", llm.base_url).rstrip("/").removesuffix("/v1")  # the Ollama server of the embedder (default: the LLM's)
        self.headers = llm._headers() if self.url == llm.base_url.rstrip("/").removesuffix("/v1") else {}
        self.model = env("EMBED_MODEL", EMBED_MODEL)  # the embedder

    def embed(self, texts: list[str]) -> np.ndarray:
        """The embeddings of the texts, normalized (their dot product is the cosine)."""
        response = httpx.post(f"{self.url}/api/embed", json={"model": self.model, "input": texts, "options": {"num_ctx": EMBED_CTX}},
                              headers=self.headers, timeout=120)
        response.raise_for_status()
        found = np.array(response.json()["embeddings"], dtype=float)
        return found / np.linalg.norm(found, axis=1, keepdims=True)

    def prefixed(self, text: str, task: str, instruction: str | None = None) -> str:
        """What the model wants before the text: nomic-embed-text the task (search_query: / search_document:),
        qwen3-embedding the instruction before a query (instruction: another one than the embedder's)."""
        if self.model.startswith("nomic"):
            return f"{task}: {text}"
        return (instruction or self.instruction) + text if self.model.startswith("qwen3-embedding") and task == "search_query" else text


class Search(Embedder):
    """search(keywords): the templates closest to the keywords, as catalogue text; plain: searched and shown by what they do
    in plain words (PLAN)."""

    def __init__(self, templates: list, llm: LLM, plain: bool = False):
        super().__init__(llm)
        self.templates, self.plain = templates, plain
        self.shown = in_plain_words if plain else catalogue  # the templates as text

    def __call__(self, keywords: str) -> str:
        if not keywords.strip():
            return "give some keywords of the piece you need, comma separated"
        return self.shown(self.closest(keywords, instruction=PARTS_INSTRUCTION if self.plain else None))

    def closest(self, query: str, top: int = TOP, instruction: str | None = None) -> list:
        """The top templates closest to the query (keywords; instruction: another one than INSTRUCTION)."""
        scores = self.vectors() @ self.embed([self.prefixed(query, "search_query", instruction)])[0]
        return [self.templates[i] for i in np.argsort(-scores)[:top]]

    def for_plan(self, plan: str, top: int = PLAN_TOP) -> list:
        """The templates for the parts of a plan (its sentences)."""
        return self.for_each(sentences(plan), PLAN_INSTRUCTION, top)

    def for_problem(self, problem: str, top: int = PLAN_TOP) -> list:
        """The templates for the parts of a problem (the sentences of its text)."""
        return self.for_each(problem_sentences(problem), PARTS_INSTRUCTION, top)

    def for_each(self, texts: list[str], instruction: str, top: int) -> list:
        """The closest template to each of the texts, each once, the best first. (A plan searched whole gives templates
        all alike: on a grid, those on grids.)"""
        if not texts or not self.templates:
            return []
        scores = self.embed([self.prefixed(t, "search_query", instruction) for t in texts]) @ self.vectors().T
        best = {}
        for row in scores:
            i = int(np.argmax(row))
            best[i] = max(best.get(i, -1.0), float(row[i]))
        return [self.templates[i] for i in sorted(best, key=best.get, reverse=True)[:top]]

    def vectors(self) -> np.ndarray:
        """The embeddings of the templates (computed once per server, model and library)."""
        key = (self.url, self.model, self.plain, tuple(t.name for t in self.templates))
        with _lock:
            if key not in _vectors:
                _vectors[key] = self.embed([self.prefixed(self.shown([t]), "search_document") for t in self.templates])
            return _vectors[key]
