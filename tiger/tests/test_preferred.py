"""A program that declares `__preferred__.`: its answer sets are the preferred ones of its #heuristic directives
(dumbo-asp 0.18's tests, clingo's --heuristic=Domain --enum-mode=domRec), in every check, run and holdout."""

from tiger import asp, checks, lint
from tiger.tests.test_checks import example, node, outcome

# a(1), a(2) or both cover the requirement; subset-minimal: a(1) alone, a(2) alone
COVER = "{ a(1); a(2) }.\n:- not a(1), not a(2).\n"
MINIMAL = COVER + "#heuristic a(X). [1,false]\n__preferred__.\n"


def test_a_preferred_program_has_its_preferred_answer_sets_only():
    assert asp.preferred(MINIMAL) and not asp.preferred(COVER + "% __preferred__.\n")
    assert len(asp.solve(COVER, 0).models) == 3
    found = asp.solve(MINIMAL, 0)
    assert sorted(sorted(a for a in m.atoms if a.startswith("a(")) for m in found.models) == [["a(1)"], ["a(2)"]]


def test_the_consequences_of_a_preferred_program_are_those_of_its_preferred_answer_sets():
    brave = asp.solve(MINIMAL, 0, options=("--enum-mode=brave",))
    cautious = asp.solve(MINIMAL, 0, options=("--enum-mode=cautious",))
    assert {"a(1)", "a(2)"} <= set(brave.models[-1].atoms)
    assert not {"a(1)", "a(2)"} & set(cautious.models[-1].atoms)  # neither is in both


def test_the_examples_check_the_preferred_answer_sets(tmp_path):
    n = node(tmp_path, MINIMAL)
    example(n, "two", models=2)
    example(n, "never_both", all=["a(1).", "a(2)."], brave="a(1). a(2).")
    assert outcome(n, "two").ok, outcome(n, "two").reason
    assert outcome(n, "never_both").ok, outcome(n, "never_both").reason
    plain = node(tmp_path / "p", COVER)
    example(plain, "two", models=2)
    assert not outcome(plain, "two").ok  # without __preferred__: the three answer sets


def test_lint_says_what_a_preferred_program_cannot_have():
    assert lint.preferred_errors(MINIMAL) == []
    assert "there is none" in lint.preferred_errors(COVER + "__preferred__.\n")[0]
    assert "weak constraints" in " ".join(lint.preferred_errors(MINIMAL + ":~ a(X). [1@1,X]\n"))
    assert "incremental" in " ".join(lint.preferred_errors(MINIMAL + "#program step(t).\n"))


def test_a_template_with_the_subset_minimal_family_and_preferred_tests_expands(tmp_path):
    from tiger import templates
    program = COVER + '__apply_template__("@dumbo/subset-minimal (arity 1)", (predicate, a)).\n__preferred__.\n'
    expanded = templates.expand(node(tmp_path, COVER), program)
    assert "#heuristic a(" in expanded and len(asp.solve(expanded, 0).models) == 2
