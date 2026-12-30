"""Semantic search of the templates: the texts ranked by meaning, not by the words they share with the query.

dumbo-asp's own search counts the words of a query found in a template's name, topic and description: "rows and
columns as lines" finds `line of sight in grid` before `lines of grid`, and "no two queens share a row" no template
of groups at all. Here every text is embedded by an embedding model of the server tiger talks to (Ollama's
/api/embed: TIGER_EMBED_MODEL, default qwen3-embedding:8b; TIGER_EMBED_URL for a server of its own), and a query is compared with them by cosine similarity.

The embeddings of the texts are cached on disk (TIGER_CACHE, default ~/.cache/tiger: embeddings/MODEL.json, keyed by
a hash of the model and the text), so the catalogue is embedded once (some 15 s), and a query costs one call. When
no model is set (TIGER_EMBED_MODEL=off), or the server fails, rank gives None and the caller searches by words; after
a failure the server is not asked again for RETRY seconds.
"""

import base64
import hashlib
import json
import math
import os
import threading
import time
from array import array
from pathlib import Path

import httpx

EMBED_MODEL = "qwen3-embedding:8b"  # TIGER_EMBED_MODEL (off: none, search by words)
# qwen3-embedding reads a query with an instruction (the texts it is compared with go as they are); other models
# take the query alone
INSTRUCTION = "Instruct: Given a step of an answer set program, retrieve the template that does it\nQuery: "
SIMILAR = 0.62  # a template this similar to a step may do it (qwen3-embedding: a fitting one is 0.65 and more, the
# rest of the catalogue below 0.6)
BATCH = 64  # texts embedded in one call
TIMEOUT = 120.0  # seconds for one call (the first loads the model)
RETRY = 300.0  # seconds after a failure before the server is asked again

_lock = threading.Lock()
_vectors: dict[str, dict[str, list[float]]] = {}  # model -> key -> unit vector (the disk cache, loaded)
_catalogue = threading.Lock()  # one embedding of many texts at a time
_failed: dict[str, float] = {}  # model -> when it last failed


OPENAI_EMBED_MODEL = "text-embedding-3-small"  # the default on OpenAI itself
EMBED_URL_ENV = "TIGER_EMBED_URL"  # the embedding server, when not the model's: Ollama (no /v1) or OpenAI-style (/v1)
EMBED_KEY_ENV = "TIGER_EMBED_KEY"  # its key, if it needs one (the model's key is never sent there)


def model_from_env() -> str:
    """The embedding model: TIGER_EMBED_MODEL, "" when it is off (0, off, no, none, false), else EMBED_MODEL (on
    OpenAI itself, OPENAI_EMBED_MODEL)."""
    value = os.environ.get("TIGER_EMBED_MODEL")
    if value is None and os.environ.get(EMBED_URL_ENV, "").strip():
        return EMBED_MODEL
    if value is None:
        from tiger.settings import OPENAI_HOST, Settings
        settings = Settings.from_env()
        return OPENAI_EMBED_MODEL if settings.provider == "openai" and OPENAI_HOST in settings.url else EMBED_MODEL
    value = value.strip()
    return "" if value.lower() in ("", "0", "off", "no", "none", "false") else value


def cache_file(model: str) -> Path:
    root = Path(os.environ.get("TIGER_CACHE") or Path.home() / ".cache" / "tiger")
    return root / "embeddings" / f"{''.join(c if c.isalnum() or c in '.-_' else '_' for c in model)}.json"


def _key(model: str, text: str) -> str:
    return hashlib.sha1(f"{model}\n{text}".encode()).hexdigest()


def _unit(vector: list[float]) -> list[float]:
    norm = math.sqrt(sum(x * x for x in vector)) or 1.0
    return [x / norm for x in vector]


def _pack(vector: list[float]) -> str:
    return base64.b64encode(array("f", vector).tobytes()).decode()


def _unpack(text: str) -> list[float]:
    found = array("f")
    found.frombytes(base64.b64decode(text))
    return list(found)


def _load(model: str) -> dict[str, list[float]]:
    if model not in _vectors:
        try:
            stored = json.loads(cache_file(model).read_text())
            _vectors[model] = {k: _unpack(v) for k, v in stored.items()}
        except (OSError, ValueError):
            _vectors[model] = {}
    return _vectors[model]


def _save(model: str) -> None:
    path = cache_file(model)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(f".{os.getpid()}.{threading.get_ident()}.tmp")
        tmp.write_text(json.dumps({k: _pack(v) for k, v in _vectors[model].items()}))
        tmp.replace(path)
    except OSError:
        pass  # no cache: the texts are embedded again next time


def _embed(model: str, texts: list[str]) -> list[list[float]]:
    """The embeddings of texts, from the server of tiger's model: Ollama's /api/embed, or /v1/embeddings of an
    OpenAI-compatible one (TIGER_PROVIDER=openai)."""
    from tiger.settings import Settings
    if own := os.environ.get(EMBED_URL_ENV, "").strip():  # a server of its own: Ollama, or OpenAI-style with /v1
        key, url, openai = os.environ.get(EMBED_KEY_ENV, "").strip(), own.rstrip("/"), own.rstrip("/").endswith("/v1")
    else:
        settings = Settings.from_env()
        key, url, openai = settings.key, settings.url.rstrip("/"), settings.provider == "openai"
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    found = []
    for i in range(0, len(texts), BATCH):
        if openai:
            reply = httpx.post(f"{url}/embeddings", headers=headers, timeout=TIMEOUT,
                               json={"model": model, "input": texts[i:i + BATCH]})
            reply.raise_for_status()
            found += [d["embedding"] for d in sorted(reply.json()["data"], key=lambda d: d["index"])]
            continue
        reply = httpx.post(f"{url.removesuffix('/v1')}/api/embed", headers=headers, timeout=TIMEOUT,
                           json={"model": model, "input": texts[i:i + BATCH]})
        reply.raise_for_status()
        found += reply.json()["embeddings"]
    if len(found) != len(texts):
        raise ValueError(f"{len(found)} embeddings for {len(texts)} texts")
    return found


def seed(folder: Path, texts: list[str], model: str | None = None) -> None:
    """The vectors of texts in the cache of folder (a run's TIGER_CACHE, empty at first), taken from this process's own
    cache, or embedded now: a run then embeds its queries only, not the whole catalogue (a minute, 30 Dec 2026)."""
    model = model_from_env() if model is None else model
    if (found := vectors(texts, model)) is None:
        return
    path = folder / "embeddings" / cache_file(model).name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({_key(model, t): _pack(v) for t, v in zip(texts, found)}))


def vectors(texts: list[str], model: str | None = None) -> list[list[float]] | None:
    """The unit vectors of texts (cached), or None (no model, or the server failed)."""
    model = model_from_env() if model is None else model
    if not model or time.monotonic() - _failed.get(model, -RETRY) < RETRY:
        return None
    keys = [_key(model, t) for t in texts]

    def unknown() -> list[str]:
        with _lock:
            known = _load(model)
            return list(dict.fromkeys(t for t, k in zip(texts, keys) if k not in known))
    missing = unknown()
    if len(missing) > 1:  # the catalogue: embedded by the first of the searches made at once, the others wait for it
        with _catalogue:
            missing = unknown()
            if len(missing) > 1 and not _add(model, missing):
                return None
        missing = unknown()
    if missing and not _add(model, missing):
        return None
    with _lock:
        known = _load(model)
        return [known[k] for k in keys]


def _add(model: str, missing: list[str]) -> bool:
    """The vectors of missing, from the server, kept; False when it failed."""
    if missing:
        try:
            embedded = _embed(model, missing)
        except (httpx.HTTPError, OSError, ValueError, KeyError, TypeError):
            _failed[model] = time.monotonic()
            return False
        with _lock:
            known = _load(model)
            for text, vector in zip(missing, embedded):
                known[_key(model, text)] = _unit(vector)
            _save(model)
    return True


def rank(query: str, texts: list[str], model: str | None = None, instruction: str = INSTRUCTION) -> list[float] | None:
    """The similarity of query to each of texts (cosine, -1 to 1), or None when there is no semantic search (the
    caller searches by words). instruction: what the query is for (qwen3-embedding reads it; others take the query
    alone)."""
    model = model_from_env() if model is None else model
    if not model or not texts:
        return None
    asked = (instruction if "qwen" in model.lower() else "") + " ".join(query.split())
    found = vectors([asked] + texts, model)
    if found is None:
        return None
    q, docs = found[0], found[1:]
    return [sum(a * b for a, b in zip(q, d)) for d in docs]
