"""The clingo reminder as a RAG for FIX: its rules, the patterns of the usual mistakes, the embedder's fallback."""
import pytest

from core import clingo_rules
from core.clingo_rules import MISTAKES, Reminder, grouped, matched, rules


def test_the_reminder_is_split_into_named_rules_and_every_pattern_names_one():
    found = rules()
    assert {"Names", "Code", "Ranges", "Comparisons", "Arithmetic", "Bodies", "Choice", "Counting", "Aggregates", "Safety",
            "Recursion", "Totals"} <= set(found)
    assert {name for name, _, _ in MISTAKES} <= set(found)
    assert found["Names"].startswith("- Names: ") and "never Ns(N)" in found["Names"]  # with its indented lines
    assert "Grounding size" not in found["Safety"]  # a section's title ends the rule before it


@pytest.mark.parametrize("error, line, rule", [
    ("syntax error, unexpected (", "Ns(N) :- N = #count{ V : node(V) }.", "Names"),
    ("syntax error, unexpected (", "row(R) :- rows(M), R(1..M).", "Ranges"),
    ("syntax error, unexpected <", "k(K) :- n(N), K =< N.", "Comparisons"),
    ("syntax error, unexpected /", "horizon(H) :- size(S), H = S*S//2.", "Arithmetic"),
    ("syntax error, unexpected =, expecting )", "on(I,J) :- cut(I,J), I >= min(I1,I2).", "Arithmetic"),
    ("syntax error, unexpected =, expecting )", "b(I,J) :- on(I,J), not (I = 1, J = 2).", "Bodies"),
    ("syntax error, unexpected =, expecting )", "v(A,B) :- a(A), b(B), (A = 0 ; B = 0).", "Bodies"),
    ("syntax error, unexpected \",\"", "{ length(N) : N, max_len(M) } 1.", "Choice"),
    ("syntax error, unexpected :", "opens(-1) :- not { X : central(X) }.", "Counting"),
    ("syntax error, unexpected \",\", expecting } or ;", "#count{ S : st(S), state(R,C,S) } = 1 :- cell(R,C).", "Counting"),
    ("syntax error, unexpected #sum", "s(V,S) :- node(V), S = 1 + #sum{ X,U : sub(U,X) }.", "Aggregates"),
    ("syntax error, unexpected +", "s(V,S) :- node(V), S = #count{ U : anc(V,U) } + 1.", "Aggregates"),
    ("syntax error, unexpected <, expecting } or ;", "t(T) :- T = #sum { L,A,B : w(A,B,L); A < B }.", "Aggregates"),
    ("syntax error, unexpected .", ":~ wall(R,C). [1@0,R,C].", "Aggregates"),
    ("lexer error, unexpected #hide", "#hide.", "Code"),
    ("syntax error, unexpected <IDENTIFIER>", "let me read the file first", "Code"),
    ("unsafe variables in: node(X)", "node(X) :- chips(N), X < N.", "Safety"),
])
def test_a_usual_mistake_finds_its_rule(error, line, rule):
    assert rule in matched(f"line 1: error: {error}", [line])


def test_prose_in_the_code_gives_only_the_code_rule():
    assert matched("line 1: error: syntax error, unexpected <IDENTIFIER>", ["I need to read encoding_12.lp: 'unexpected <' (A or B)"]) == ["Code"]


@pytest.mark.parametrize("line", [
    "edge((A,B),(C,D)) :- e(A,B,C,D).",
    "assign((R,C),X) :- cell(R,C), num(X).",
    "p(S) :- n(N), S = (N+1)/2.",
    "p(X) :- q(X), S > (N+1)/2, s(S).",
    "t(T) :- T = #sum{ W,I : a(I,W) ; -W,I : b(I,W) }.",
    ":~ pick(I,W). [W@1,I]",
    "1 { assign(R,C,V) : num(V) } 1 :- num(R), num(C).",
    "colour(X) :- node(X). % X is a node, or not",
])
def test_right_clingo_matches_no_pattern(line):
    assert matched("line 1: error: syntax error", [line]) == []


def test_a_group_of_literals_is_told_from_a_tuple_and_from_arithmetic():
    assert grouped("p(X) :- q(X), (a(X) ; b(X)).") and grouped("(I1 != I2 ; J1 != J2),")
    assert not grouped("edge((A,B),(C,D)) :- e(A,B,C,D).") and not grouped("p(S) :- n(N), S = (N+1)/2.")


def test_an_error_that_is_not_clingos_gets_no_rule():
    reminder = Reminder(None)
    assert reminder("your answer has no code", []) == ""
    assert reminder("your rules define jump/3, defined by the adapters of S3 in the wiring", ["Ns(N) :- p(N)."]) == ""


def test_without_a_pattern_the_embedder_gives_the_closest_rules_above_the_threshold(monkeypatch):
    class Server:
        base_url = "http://embedder"
        def _headers(self): return {}
    reminder = Reminder(Server())
    names = list(rules())
    def embed(texts):  # the rules: one axis each; the query: near Counting, far from the rest
        import numpy as np
        if len(texts) == len(names):
            return np.eye(len(names))
        query = np.zeros(len(names)); query[names.index("Counting")] = 0.9; query[names.index("Totals")] = 0.3
        return np.array([query])
    monkeypatch.setattr(reminder, "embed", embed)
    monkeypatch.setattr(clingo_rules, "_vectors", {})
    error = "line 1: error: syntax error, unexpected }"
    assert reminder.broken(error, ["a(X) :- b(X), #count{ C : n(C), P } != 1."]) == ["Counting"]  # Totals: under CLOSE
    assert reminder(error, ["a(X) :- b(X)."]).startswith("- Counting: ")


def test_without_the_embedder_a_server_error_gives_no_rule(monkeypatch):
    import httpx
    class Server:
        base_url = "http://embedder"
        def _headers(self): return {}
    reminder = Reminder(Server())
    def down(texts): raise httpx.ConnectError("down")
    monkeypatch.setattr(reminder, "embed", down)
    monkeypatch.setattr(clingo_rules, "_vectors", {})
    assert reminder.broken("line 1: error: syntax error, unexpected }", ["a(X) :- b(X)."]) == []
