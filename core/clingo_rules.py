"""The clingo reminder (clingo.md) as a small RAG for FIX: the reminder is split into its rules ("- Name: ..." with
its indented lines), and a clingo error gets the rules it breaks, put next to it. They are found in the lines the
error names, by the patterns of the usual mistakes (MISTAKES); when none matches, the embedder gives the closest
rules, if close enough (CLOSE)."""

import re
import threading

import httpx
import numpy as np

from core.llm import LLM, PROMPTS, env
from core.template_search import Embedder

TOP = 2  # rules given by the embedder
CLOSE = float(env("CLINGO_RULES_CLOSE", "0.65"))  # the least cosine of a rule given by the embedder
CLINGO_ERROR = re.compile(r"\berror:")  # an error of clingo (not of the wiring, of dumbo-asp or a missing code)
AGGREGATE = r"#(?:count|sum|min|max)\s*\{"
MISTAKES = [  # (the rule, where the mistake shows: in the lines the error names or in the error, its pattern or test)
    ("Code", "error", r"unexpected <IDENTIFIER>|unexpected <EOF>|lexer error, unexpected #|unexpected :-"),
    ("Code", "line", r"^\s*#show\s+\w+/\d+\s*,"),
    ("Names", "line", r"(?<![\w#])[A-Z]\w*\s*\(|^\s*[A-Z]\w*\s*(?::-|\.)|" + AGGREGATE + r"\s*[a-z]\w*\s*[,:;]|^\s*#const\s+[A-Z]"),
    ("Ranges", "line", r"(?<![\w#])[A-Z]\w*\s*\([^()]*\.\.|\bbetween\s*\(|\bin\s+\S+\.\."),
    ("Comparisons", "line", r"=<|\\=|==|=:=|\bis\b"),
    ("Arithmetic", "line", r"//|>>|<<|\bdiv\b|\bmod\b|(?<![#\w])(?:min|max|abs)\s*\("),
    ("Bodies", "line", lambda line: grouped(line) or re.search(r"\bor\b|!(?!=)|\\\+", line)),
    ("Choice", "line", r"\{[^}]*:\s*[A-Z]\w*\s*[,;}]"),
    ("Counting", "line", r"(?<![a-z])\{\s*[A-Z]\w*\s*[:}]|^\s*" + AGGREGATE + r"|^(?:(?!:-).)*=\s*" + AGGREGATE + r"[^}]*\}(?:[^.]*:-|\s*\.\s*$)"),
    ("Aggregates", "line", r"[-+*/\\]\s*" + AGGREGATE[:-5] + r"|" + AGGREGATE + r"[^}]*\}\s*[-+*/\\]|^[^{]*\}\s*[-+*/\\](?:\s*[\w(#]|\s*$)|"
                           + AGGREGATE + r"[^}]*:[^};]*;[^}:]*\}|^\s*:~.*\]\s*\.|^\s*:~[^.]*:-"),
    ("Safety", "error", r"unsafe"),
]
INSTRUCTION = ("Instruct: Given a clingo error and the rule of the program it names, retrieve the rule of clingo "
               "syntax or grounding that the program breaks\nQuery: ")
_vectors: dict[tuple, np.ndarray] = {}  # (url, model, rules) -> the embeddings of the rules
_lock = threading.Lock()


def rules() -> dict[str, str]:
    """The rules of clingo.md by name: each "- Name: ..." entry with its indented lines (read at every call)."""
    found, name = {}, None
    for line in (PROMPTS / "clingo.md").read_text(encoding="utf-8").splitlines():
        if m := re.match(r"- ([A-Z][\w ,-]*?): ", line):
            name = m.group(1)
            found[name] = line
        elif name and line.startswith("  "):
            found[name] += "\n" + line
        else:
            name = None
    return found


def text(names: list[str]) -> str:
    """The rules of clingo.md with these names, as written there."""
    known = rules()
    return "\n".join(known[name] for name in names if name in known)


def code_of(line: str) -> str:
    """A line without its comment, and its aggregates written without a space before the brace."""
    return re.sub(r"#(count|sum|min|max)\s+\{", r"#\1{", line.split("%", 1)[0])


def grouped(line: str) -> bool:
    """A group of literals in parentheses: a ( outside any atom, after :-, a comma, a semicolon, not or the start of the
    line, holding a comma, a semicolon, a comparison or not ((N+1)/2 and the tuples inside an atom are no group)."""
    depth, start, before = 0, None, ""
    for i, char in enumerate(line):
        if char == "(":
            if depth == 0 and re.search(r"(?:^|:-|[,;]|\bnot)\s*$", line[:i]):
                start = i
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0 and start is not None:
                inside = re.sub(r"\([^()]*\)", "", line[start + 1:i])  # without the atoms' arguments
                if re.search(r"[,;<>=]|\bnot\b", inside):
                    return True
                start = None
    return depth > 0 and start is not None  # a group cut by the end of the line


def matched(error: str, lines: list[str]) -> list[str]:
    """The rules whose mistake shows in the lines the error names, or in the error."""
    code = [code_of(line) for line in lines]
    found = [name for name, where, pattern in MISTAKES
             if any(pattern(text) if callable(pattern) else re.search(pattern, text) for text in (code if where == "line" else [error]))]
    return ["Code"] if "unexpected <IDENTIFIER>" in error else list(dict.fromkeys(found))


class Reminder(Embedder):
    """reminder(error, lines): the rules of clingo.md a clingo error breaks, as text ("" when none, or when the error
    is not clingo's). embedded: give the closest rules when no pattern matches."""
    instruction = INSTRUCTION

    def __init__(self, llm: LLM | None, embedded: bool = True):
        self.embedded = embedded and hasattr(llm, "base_url")  # an LLM on a server (not a test's fake)
        if self.embedded:
            super().__init__(llm)

    def __call__(self, error: str, lines: list[str]) -> str:
        return text(self.broken(error, lines))

    def broken(self, error: str, lines: list[str]) -> list[str]:
        """The names of the rules the error breaks: by pattern, else by the embedder."""
        if not CLINGO_ERROR.search(error):
            return []
        found = matched(error, lines)
        if found or not self.embedded:
            return found
        try:
            return self.closest(error, lines)
        except (httpx.HTTPError, KeyError, ValueError):  # no embedder: the patterns only
            return []

    def closest(self, error: str, lines: list[str]) -> list[str]:
        """The rules closest to the error and its lines, if close enough."""
        known = rules()
        names = list(known)
        key = (self.url, self.model, tuple(known.values()))
        with _lock:
            if key not in _vectors:
                _vectors[key] = self.embed([known[n] for n in names])
        query = self.prefixed(error.strip() + "\n" + "\n".join(lines), "search_query")
        scores = _vectors[key] @ self.embed([query])[0]
        return [names[i] for i in np.argsort(-scores)[:TOP] if scores[i] >= CLOSE]
