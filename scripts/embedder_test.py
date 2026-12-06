"""How well the embedder of search_templates finds the right template of the library (report: studies/embedder.md).

    python scripts/embedder_test.py [OLLAMA_URL]

Two query sets:
- synthetic: 2 keyword queries per template, written in the decomposer's style, mostly without the words of its name;
- real: the queries the decomposer sent in the benchmarks, labelled by hand: the templates that fit, or none.
Models: the embedders of the Ollama server, and BM25 (lexical, no model) as the floor.
Metrics: recall@1/3/8 (8 = what the tool returns), MRR; on real queries also how well the best score separates
queries that have a fitting template from those that have none (AUC).
"""

import json
import math
import re
import sys
from pathlib import Path

import httpx
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from core.library import load_library  # noqa: E402
from core.template_search import catalogue  # noqa: E402

URL = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:11431"
HERE = Path(__file__).resolve().parent.parent / "studies"  # the queries in, the report out
TEMPLATES = load_library(Path(__file__).resolve().parent.parent / "core/library/templates.yaml")
NAMES = [t.name for t in TEMPLATES]
DOCS = [catalogue([t]) for t in TEMPLATES]

SYNTHETIC = {
    "reflexive closure": ["relation, add self loops, every element related to itself", "identity pairs, x related to x"],
    "symmetric closure": ["relation, add the reverse pairs, make it undirected", "if a is related to b then b is related to a"],
    "transitive closure": ["relation, indirect connections, chains of pairs", "graph, all pairs joined by a path, ancestor"],
    "antisymmetric closure": ["relation, remove the pairs present in both directions", "drop mutual pairs, keep one direction"],
    "equivalence closure": ["relation, equivalence classes, reflexive symmetric transitive", "group linked elements into the same class"],
    "inverse relation": ["relation, swap the arguments, reverse every pair", "converse relation, flip the direction of edges"],
    "relation composition": ["relation joined with itself, two steps", "pairs connected through an intermediate element"],
    "reachable nodes": ["graph, nodes visited from a source, traversal", "start node, follow edges, everything accessible"],
    "connected graph": ["graph, every node reaches every other, one piece", "check that the network is a single component"],
    "spanning tree of undirected graph": ["undirected graph, choose edges forming a tree that covers all nodes",
                                          "guess a tree, n-1 edges, no cycle, connected"],
    "all simple directed paths and their length": ["graph, paths without repeated nodes, with their number of edges",
                                                   "enumerate simple paths and count their steps"],
    "all simple directed paths": ["graph, enumerate paths, no repeated vertex, bounded length", "list every simple path of a directed graph"],
    "all simple directed paths of given length": ["graph, paths with exactly k edges, no repeated nodes", "simple path of fixed length"],
    "cycle detection": ["graph, nodes on a loop, find cycles", "detect circular dependency, directed cycle"],
    "strongly connected components": ["graph, mutually reachable nodes, components", "directed graph, groups where every node reaches the others"],
    "condensation graph": ["graph, collapse components into single nodes, DAG of components", "contract strongly connected parts, quotient graph"],
    "generate grid": ["board of rows and columns, cells from the dimensions", "make the cells of an R by C board"],
    "guess grid values": ["board, assign one value to each cell, choice", "fill every cell with a number"],
    "enforce clues in assign": ["given values in cells must be respected, hints", "prefilled cells, fixed assignments"],
    "Latin Square": ["n by n board, each value once per row and column", "every row and every column is a permutation"],
    "Sudoku": ["9x9 puzzle, rows columns and boxes all different", "number puzzle with blocks, subgrid constraint"],
    "Diagonal Latin Square": ["square, values once per row, column and both diagonals", "latin, main diagonal and anti-diagonal distinct"],
    "Graeco-Latin squares": ["two orthogonal squares, all pairs distinct", "superimpose two latin squares, every pair of symbols once"],
    "Diagonal Graeco-Latin squares": ["two orthogonal squares, also distinct on the diagonals", "orthogonal pair of squares with diagonal constraint"],
    "subsets": ["sets, inclusion, one set contained in another", "collections of elements, containment relation"],
    "supersets": ["sets, one set contains all the elements of another", "set containing another, inclusion reversed"],
    "strict subsets": ["sets, proper inclusion, contained but not equal", "proper subset relation between sets"],
    "strict supersets": ["sets, proper containment, contains more elements", "set strictly containing another"],
    "equal sets": ["sets with exactly the same members", "compare sets, same elements, identical"],
    "discard duplicate sets": ["remove repeated sets, keep one representative", "deduplicate collections with the same elements"],
}
assert set(SYNTHETIC) == set(NAMES), set(NAMES) ^ set(SYNTHETIC)

PATHS = {"all simple directed paths", "all simple directed paths of given length", "all simple directed paths and their length"}
COMPONENTS = {"strongly connected components", "reachable nodes", "transitive closure", "equivalence closure", "condensation graph"}
RULES = [  # (pattern on the real query, the templates that fit it); first match wins; None: unsure, left out
    (r"graeco|orthogonal", {"Graeco-Latin squares", "Diagonal Graeco-Latin squares"}),
    (r"sudoku|subgrid", {"Sudoku"}),
    (r"diagonal latin|diagonal, latin", {"Diagonal Latin Square"}),
    (r"latin square", {"Latin Square"}),
    (r"spanning tree", {"spanning tree of undirected graph"}),
    (r"hamiltonian|simple path|longest path|longest simple", PATHS),
    (r"centroid|center|central|articulation|bridge|biconnected", set()),
    (r"connected component|strongly connected|scc|label propagation", COMPONENTS),
    (r"^(graph, )?(connected graph|connectivity)|single component|all connected", {"connected graph", "reachable nodes", "strongly connected components"}),
    (r"acyclic|no cycle|cycle", {"cycle detection"}),
    (r"flood fill|reachability", {"reachable nodes", "transitive closure"}),
    (r"grid, generate, cells|generate, cells, rows", {"generate grid"}),
    (r"grid, (guess|assign|choice|generate, guess)|one value per cell", {"guess grid values"}),
    (r"complement|set difference", set()),
    (r"planning|state|stack|pour|transition|action|goal|bottle", set()),
    (r"sum|aggregate|total|cumulative|argmax|maximum|minimiz|optimiz", set()),
    (r"rectangle|bounding box|crossing|segment|line|degree|rook|same row|digit|carry|permutation|sequence|rotation", set()),
]


def label(query: str):
    for pattern, fit in RULES:
        if re.search(pattern, query.lower()):
            return fit
    return None


def embedder(model: str, query_prefix: str = "", doc_prefix: str = ""):
    def embed(texts: list[str], kind: str) -> np.ndarray:
        prefix = query_prefix if kind == "query" else doc_prefix
        out = []
        for i in range(0, len(texts), 32):
            r = httpx.post(f"{URL}/api/embed", json={"model": model, "input": [prefix + t for t in texts[i:i + 32]]}, timeout=600)
            r.raise_for_status()
            out += r.json()["embeddings"]
        found = np.array(out, dtype=float)
        return found / np.linalg.norm(found, axis=1, keepdims=True)
    docs = embed(DOCS, "doc")
    return lambda queries: embed(queries, "query") @ docs.T


def bm25():
    words = lambda t: re.findall(r"[a-z0-9]+", t.lower())
    docs = [words(d) for d in DOCS]
    n, avg = len(docs), sum(map(len, docs)) / len(docs)
    df = {w: sum(w in d for d in docs) for d in docs for w in d}
    idf = {w: math.log(1 + (n - k + 0.5) / (k + 0.5)) for w, k in df.items()}

    def score(q, d, k1=1.2, b=0.75):
        return sum(idf.get(w, 0) * d.count(w) * (k1 + 1) / (d.count(w) + k1 * (1 - b + b * len(d) / avg)) for w in set(words(q)))
    return lambda queries: np.array([[score(q, d) for d in docs] for q in queries])


MODELS = {
    "nomic-embed-text-v2-moe (in uso)": lambda: embedder("nomic-embed-text-v2-moe:latest", "search_query: ", "search_document: "),
    "nomic-embed-text v1.5": lambda: embedder("nomic-embed-text:v1.5", "search_query: ", "search_document: "),
    "qwen3-embedding 8b": lambda: embedder("qwen3-embedding:8b", "Instruct: Given keywords of a piece of a combinatorial problem, "
                                           "retrieve the Answer Set Programming template that implements it\nQuery: "),
    "BM25 (nessun modello)": bm25,
}


def ranks(scores: np.ndarray, fits: list[set]) -> list[int]:
    """Rank (1-based) of the best fitting template of each query."""
    order = np.argsort(-scores, axis=1)
    return [min(list(order[i]).index(NAMES.index(f)) + 1 for f in fit) for i, fit in enumerate(fits)]


def auc(pos: list[float], neg: list[float]) -> float:
    return float(np.mean([(p > q) + 0.5 * (p == q) for p in pos for q in neg])) if pos and neg else float("nan")


def main():
    synth = [(q, {name}) for name, qs in SYNTHETIC.items() for q in qs]
    real = [q.strip() for q in (HERE / "real_queries.txt").read_text().splitlines() if q.strip()]
    labelled = [(q, label(q)) for q in real]
    fit = [(q, f) for q, f in labelled if f]
    none = [q for q, f in labelled if f == set()]
    report = {"counts": {"synthetic": len(synth), "real": len(real), "real_with_template": len(fit), "real_without": len(none),
                         "real_unsure": sum(f is None for _, f in labelled)}, "models": {}, "labels": [[q, sorted(f) if f is not None else None] for q, f in labelled]}
    for name, make in MODELS.items():
        score = make()
        out = {}
        for set_name, items in (("synthetic", synth), ("real", fit)):
            s = score([q for q, _ in items])
            r = ranks(s, [f for _, f in items])
            out[set_name] = {"r@1": np.mean([k <= 1 for k in r]), "r@3": np.mean([k <= 3 for k in r]), "r@8": np.mean([k <= 8 for k in r]),
                             "mrr": np.mean([1 / k for k in r]),
                             "missed@8": [(q, sorted(f), int(k), NAMES[int(np.argmax(s[i]))]) for i, ((q, f), k) in enumerate(zip(items, r)) if k > 8]}
            if set_name == "synthetic":
                out["synthetic"]["wrong@1"] = [(q, sorted(f)[0], NAMES[int(np.argmax(s[i]))]) for i, ((q, f), k) in enumerate(zip(items, r)) if k > 1]
        pos = score([q for q, _ in fit]).max(axis=1)
        neg = score(none).max(axis=1)
        out["separation"] = {"auc": auc(list(pos), list(neg)), "best_score_with_template": float(np.median(pos)),
                             "best_score_without": float(np.median(neg))}
        report["models"][name] = out
        print(f"{name}: synthetic r@1 {out['synthetic']['r@1']:.2f} r@3 {out['synthetic']['r@3']:.2f} r@8 {out['synthetic']['r@8']:.2f} "
              f"mrr {out['synthetic']['mrr']:.2f} | real r@1 {out['real']['r@1']:.2f} r@3 {out['real']['r@3']:.2f} r@8 {out['real']['r@8']:.2f} "
              f"mrr {out['real']['mrr']:.2f} | AUC {out['separation']['auc']:.2f}", flush=True)
    (HERE / "embedder_report.json").write_text(json.dumps(report, indent=1, default=float))


if __name__ == "__main__":
    main()
