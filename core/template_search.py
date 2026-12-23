"""Template search: the tool search_templates (a small RAG). The keywords are embedded (EMBED_MODEL on EMBED_URL) and
compared (cosine) with every template's name, topic, description and the meaning of its predicates; the FOUND closest
come back, and the WORDS_TOO best by the words they share that meaning ranked lower. Without the embedder the search is
by words alone. The templates proposed for a problem or a plan are searched for each of its sentences, and are only
those at least SIMILAR to one."""

import re
import threading

import httpx
import numpy as np

from core.asp import forms
from core.llm import LLM, env

FOUND = 6  # templates returned by one search, by meaning
WORDS_TOO = 2  # and the best by words that the meaning ranked lower
PLAN_TOP = 6  # templates proposed for a plan, or for a problem, at most
PLAN_FOUND = 2  # and for each of its sentences, at most
SIMILAR = float(env("TEMPLATE_SIMILAR", "0.6"))  # the least cosine with a sentence of a template proposed for it
SHARED = 3  # without the embedder: the least score by words (by_words) of a template proposed for a sentence
COMMON = set("each every that this with from must have which when where there their they them than then more most only exactly "
             "least given other another same also into over cannot does number value values".split())  # words that say no part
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
_vectors: dict[tuple, np.ndarray] = {}  # (url, model, names) -> the embeddings of the templates, one row each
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
    """Predicates as the template's code writes them (a composite's: its rules expanded); dumbo-asp's with their meaning."""
    if meanings := {f"{p.name}/{p.arity}": p.description for p in getattr(template, "interface", ())}:
        return ", ".join(f"{s} [{meanings[s]}]" for s in signatures) or "nothing"
    found = forms(getattr(template, "rules", template.code))
    return ", ".join(found.get(s, s) for s in signatures) or "nothing"


def text_of(template) -> str:
    """The text of a template that is searched: its name, topic, description and the meaning of its predicates."""
    topic = f" ({template.topic})" if template.topic else ""
    return f"{template.name}{topic}: {template.description} " + "; ".join(f"{p.name}: {p.description}" for p in template.interface)


def words(text: str) -> set[str]:
    """The words of a text that say something, without the plural."""
    return {w.removesuffix("s") for w in re.findall(r"[a-z]{4,}", text.lower()) if w not in COMMON}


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
    """search(keywords): the templates closest to the keywords, as catalogue text; plain: shown by what they do in plain
    words (PLAN). failed: why the embedder did not answer the last search, which was by words ("" when it did)."""

    def __init__(self, templates: list, llm: LLM, plain: bool = False):
        super().__init__(llm)
        self.templates, self.plain, self.failed = templates, plain, ""
        self.shown = in_plain_words if plain else catalogue  # the templates as text

    def __call__(self, keywords: str) -> str:
        if not keywords.strip():
            return "give some keywords of the piece you need, comma separated"
        return self.shown(self.closest(keywords, PARTS_INSTRUCTION if self.plain else None))

    def closest(self, query: str, instruction: str | None = None) -> list:
        """The templates closest to the query (keywords), by meaning, then the best by words that are not among them."""
        rows, by_words = self.by_meaning([query], instruction), self.by_words(query)
        found = [] if rows is None else [int(i) for i in np.argsort(-rows[0])[:FOUND]]
        shared = [int(i) for i in np.argsort(-by_words, kind="stable") if by_words[i] > 0 and i not in found]
        return [self.templates[i] for i in found + shared[:FOUND + WORDS_TOO - len(found)]]

    def for_plan(self, plan: str, top: int = PLAN_TOP) -> list:
        """The templates for the parts of a plan (its sentences)."""
        return self.for_each(sentences(plan), PLAN_INSTRUCTION, top)

    def for_problem(self, problem: str, top: int = PLAN_TOP) -> list:
        """The templates for the parts of a problem (the sentences of its text)."""
        return self.for_each(problem_sentences(problem), PARTS_INSTRUCTION, top)

    def for_each(self, texts: list[str], instruction: str, top: int) -> list:
        """The PLAN_FOUND closest templates to each of the texts, only those close enough to it, each once: first the
        closest of every text, the best before, then the second ones. (A plan searched whole gives templates all alike:
        on a grid, those on grids.)"""
        if not texts or not self.templates:
            return []
        rows, least = self.by_meaning(texts, instruction), SIMILAR
        if rows is None:
            rows, least = np.array([self.by_words(t) for t in texts]), SHARED
        best: dict[int, tuple] = {}  # a template -> (its place for a text, minus its score there), the best over the texts
        for row in rows:
            for place, i in enumerate(np.argsort(-row, kind="stable")[:PLAN_FOUND]):
                if row[i] >= least:
                    best[int(i)] = min(best.get(int(i), (PLAN_FOUND, 0.0)), (place, -float(row[i])))
        return [self.templates[i] for i in sorted(best, key=best.get)[:top]]

    def by_meaning(self, texts: list[str], instruction: str | None = None) -> np.ndarray | None:
        """The cosine of each text with each template, one row for each text; None when the embedder does not answer."""
        self.failed = ""
        try:
            return self.embed([self.prefixed(t, "search_query", instruction) for t in texts]) @ self.vectors().T
        except httpx.HTTPError as e:
            self.failed = repr(e)
            return None

    def by_words(self, text: str) -> np.ndarray:
        """How many words of the text each template shares: those of its name count twice."""
        asked = words(text)
        return np.array([len(asked & words(t.name)) + len(asked & words(text_of(t))) for t in self.templates])

    def vectors(self) -> np.ndarray:
        """The embeddings of the templates (computed once per server, model and library)."""
        key = (self.url, self.model, tuple(t.call for t in self.templates))
        with _lock:
            if key not in _vectors:
                _vectors[key] = self.embed([self.prefixed(text_of(t), "search_document") for t in self.templates])
            return _vectors[key]
