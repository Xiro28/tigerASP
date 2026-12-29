"""The expectations of an example (tiger/checks.py), each one passing and failing."""

import pytest
import yaml

from tiger import asp, checks, templates
from tiger.node import Node, init

CHOICE = "{ a(1..3) }.\n"  # 8 answer sets on a/1
OPTIMIZE = "{ a(1..3) }.\n:- not a(1), not a(2).\n:~ a(X). [X@1,X]\n"  # optimum 1: {a(1)}


def node(tmp_path, solution: str, outputs=("a/1",), inputs=("p/1",)) -> Node:
    n = init(tmp_path / "n", "N", list(inputs), list(outputs))
    n.write_solution(solution)
    return n


def example(n: Node, name: str = "e", facts: str = "p(1).", **expect):
    folder = n.path / "examples"
    (folder / f"{name}.in.lp").write_text(facts + "\n")
    if expect:
        (folder / f"{name}.expect.yaml").write_text(yaml.safe_dump(expect))
    return next(e for e in n.examples if e.name == name)


def outcome(n: Node, name: str = "e") -> checks.Outcome:
    return checks.check(n, next(e for e in n.examples if e.name == name))


def test_sat_and_unsat(tmp_path):
    n = node(tmp_path, CHOICE + ":- p(2).\n")
    example(n, "yes", "p(1).", sat=True)
    example(n, "no", "p(2).", sat=False)
    example(n, "wrong", "p(2).", sat=True)
    assert outcome(n, "yes").ok and outcome(n, "no").ok
    assert outcome(n, "wrong").reason == "expected an answer set, found none"
    example(n, "wrong2", "p(1).", sat=False)
    assert outcome(n, "wrong2").reason.startswith("expected no answer set; an answer set has:")


def test_number_of_models_on_the_output(tmp_path):
    n = node(tmp_path, CHOICE + "{ aux }.\n")  # 16 answer sets, 8 distinct outputs
    example(n, "eight", models=8)
    example(n, "range", models={"min": 2, "max": 8})
    example(n, "at_least", models={"min": 3})
    example(n, "too_few", models=3)
    example(n, "too_many", models={"max": 20, "min": 9})
    assert outcome(n, "eight").ok and outcome(n, "range").ok and outcome(n, "at_least").ok
    assert outcome(n, "too_few").reason == "expected 3 answer sets, found 4 or more"
    assert outcome(n, "too_many").reason == "expected between 9 and 20 answer sets, found 8"


def test_models_without_output_predicates(tmp_path):
    n = node(tmp_path, ":- p(2).\n{ aux(1..3) }.\n", outputs=())
    example(n, "accepted", "p(1).", models=1)
    example(n, "refused", "p(2).", models=0)
    assert outcome(n, "accepted").ok and outcome(n, "refused").ok


def test_contains_and_rejects(tmp_path):
    n = node(tmp_path, CHOICE + ":- a(3).\n")
    example(n, "one", contains=["a(1). a(2)."], rejects=["a(3)."])
    example(n, "some", contains=["a(1).", "", "a(2)."], rejects=["a(1). a(3).", "a(2). a(3)."])
    example(n, "bad_contains", contains=["a(3)."])
    example(n, "bad_rejects", rejects=["a(1)."])
    assert outcome(n, "one").ok and outcome(n, "some").ok
    o = outcome(n, "bad_contains")
    assert o.status == checks.FAIL and o.reason.startswith("not an answer set: a(3).")
    assert outcome(n, "bad_rejects").reason == "an answer set, expected to be rejected: a(1)."


def test_all_answer_sets(tmp_path):
    n = node(tmp_path, "{ a(1..2) }.\n:- not a(1), not a(2).\n")
    example(n, "exact", all=["a(1).", "a(2).", "a(1). a(2)."])
    example(n, "lacking", all=["a(1).", "a(2)."])
    example(n, "extra", all=["a(1).", "a(2).", "a(1). a(2).", ""])
    assert outcome(n, "exact").ok
    assert outcome(n, "lacking").reason == ("too many answer sets: 3+, where 2 expected (a constraint is missing or "
                                            "too weak); one not expected: a(1). a(2).")
    assert outcome(n, "extra").reason == ("missing: an expected answer set the program does not have (it has 3): "
                                          "(empty)")
    many = node(tmp_path / "many", "{ a(1..3) }.\n")  # 8 answer sets: the expected one may not be among the 2 found
    example(many, "one", all=["a(1). a(2). a(3)."])
    found = outcome(many, "one")
    assert found.reason.startswith("too many answer sets: 2+, where 1 expected")
    assert not any(d.startswith("missing:") for d in [found.reason, *found.details])
    none = node(tmp_path / "none", "a. :- a.\n")
    example(none, "one", all=["a."])
    assert outcome(none, "one").reason == "the program has no answer set: 1 expected"


def test_optimization(tmp_path):
    n = node(tmp_path, OPTIMIZE)
    example(n, "optimum", optimum=1, contains=["a(1)."], rejects=["a(2)."])  # a(2) is an answer set, not an optimal one
    example(n, "levels", optimum=[1])
    example(n, "only_optimal", models=1, all=["a(1)."], cautious="a(1).", never="a(2). a(3).")
    example(n, "wrong_optimum", optimum=2)
    example(n, "not_optimal", contains=["a(2)."])
    assert outcome(n, "optimum").ok and outcome(n, "levels").ok and outcome(n, "only_optimal").ok
    assert outcome(n, "wrong_optimum").reason == "expected optimum [2], found [1]"
    assert outcome(n, "not_optimal").reason == "an answer set, but not optimal (cost [2], optimum [1]): a(2)."


def test_optimum_without_optimization(tmp_path):
    n = node(tmp_path, CHOICE)
    example(n, optimum=0)
    assert outcome(n).reason == "expected optimum [0], but the solution does not optimize"


def test_brave_cautious_never(tmp_path):
    n = node(tmp_path, "a(1).\n{ a(2) }.\n")
    example(n, "ok", brave="a(1). a(2).", cautious="a(1).", never="a(3).")
    example(n, "not_cautious", cautious="a(2).")
    example(n, "not_brave", brave="a(3).")
    example(n, "not_never", never="a(2).")
    assert outcome(n, "ok").ok
    assert outcome(n, "not_cautious").reason == "cautious: false in some answer set: a(2)."
    assert outcome(n, "not_brave").reason == "brave: false in every answer set: a(3)."
    assert outcome(n, "not_never").reason == "never: true in some answer set: a(2)."


def test_every_problem_is_reported(tmp_path):
    n = node(tmp_path, CHOICE)
    example(n, sat=False, models=2)
    o = outcome(n)
    assert o.status == checks.FAIL and len(o.details) == 1 and "answer sets" in o.details[0]


@pytest.mark.parametrize("files, error", [
    ({"expect": {"sometimes": True}}, "unknown expectations ['sometimes']"),
    ({"expect": {"models": -1}}, "models must be"),
    ({"expect": {"contains": ["a(X)."]}}, "not a set of facts"),
    ({"expect": {"rejects": "{ a(1) }."}}, "not a set of facts"),
    ({"expect": {"sat": "yes"}}, "sat must be true or false"),
    ({"expect": {"optimum": "low"}}, "optimum must be"),
])
def test_bad_examples_are_errors(tmp_path, files, error):
    n = node(tmp_path, CHOICE)
    example(n, **files.get("expect", {}))
    o = outcome(n)
    assert o.status == checks.ERROR and error in o.reason


def test_skips(tmp_path):
    n = node(tmp_path, CHOICE)
    example(n)
    assert outcome(n).status == checks.SKIP
    assert checks.status(n) == "untested"


def test_errors_and_timeouts(tmp_path):
    n = node(tmp_path, "a(X) :- p(X)\n")
    example(n, sat=True)
    o = outcome(n)
    assert o.status == checks.ERROR and "syntax error" in o.reason
    n.write_solution("a(X) :- X = 1..100000000.\n")
    example(n, sat=True, timeout=0.5)
    assert outcome(n).status == checks.TIMEOUT


def test_costs_of_two_templates_add_up(tmp_path):
    root = init(tmp_path / "r", "R", ["p/1"], ["a/1"])
    for name in ("x", "y"):  # both penalize the tuple (1)
        sub = init(root.path / "sub" / name, name, ["a/1"], [])
        sub.write_solution(":~ a(X). [1@1,X]\n")
    root.write_solution('a(1).\n__apply_template__("@tiger/x").\n__apply_template__("@tiger/y").\n')
    example(root, optimum=2)
    assert outcome(root).ok, outcome(root).text()


def test_helpers_are_renamed_by_arity(tmp_path):
    root = init(tmp_path / "r", "R", [], [])
    sub = init(root.path / "sub" / "s", "S", ["p/1"], ["q/1"])
    sub.write_solution("p(X,X) :- p(X).\nq(X) :- p(X,_).\n")  # p/2 is a helper, p/1 the input
    text = templates.template_of(sub)
    assert "__p(X,X) :- p(X)." in text and "q(X) :- __p(X,_)." in text


def test_errors_name_the_subproblem(tmp_path):
    root = init(tmp_path / "r", "R", [], ["a/1"])
    init(root.path / "sub" / "broken", "B", [], ["a/1"]).write_solution("a(1) :-\n")
    root.write_solution('__apply_template__("@tiger/broken").\n')
    example(root, sat=True)
    o = outcome(root)
    assert o.status == checks.ERROR and "@tiger/broken" in o.reason
    root.write_solution('__apply_template__("@tiger/missing").\n')  # the broken one is not applied: not looked at
    o = outcome(root)
    assert o.status == checks.ERROR and "expanding the templates of @tiger" in o.reason
    init(root.path / "sub" / "todo", "T", [], ["a/1"])
    root.write_solution('__apply_template__("@tiger/todo").\n')
    assert "@tiger/todo is applied, but it has no solution.lp yet" in outcome(root).reason


def test_costs_of_each_application_add_up(tmp_path):
    root = init(tmp_path / "r", "R", ["p/1"], ["a/1"])
    init(root.path / "sub" / "x", "x", ["a/1"], []).write_solution(":~ a(X). [1@1,X]\n")
    pair = init(root.path / "sub" / "pair", "pair", ["a/1"], [])  # applies x twice
    pair.write_solution('__apply_template__("@tiger/x").\n__apply_template__("@tiger/x").\n')
    root.write_solution('a(1).\n:~ a(X). [1@1,X]\n'  # its own, same tuple: once more
                        '__apply_template__("@tiger/x").\n__apply_template__("@tiger/pair").\n')
    example(root, optimum=4)
    assert outcome(root).ok, outcome(root).text()


@pytest.mark.parametrize("expect, contradiction", [
    ({"sat": False, "contains": ["a(1)."]}, "sat: false"),
    ({"all": ["a(1).", "a(2)."], "models": 3}, "all lists 2 answer sets, but models says 3"),
    ({"all": ["a(1)."], "contains": ["a(2)."]}, "contains a(2)., which is not in all"),
    ({"all": ["a(1)."], "never": "a(1)."}, "never a(1)"),
    ({"contains": ["a(1).", "a(2)."], "cautious": "a(1)."}, "cautious a(1)"),
    ({"contains": ["a(1)."], "rejects": ["a(1)."]}, "contains and rejects the same output"),
])
def test_contradictions(expect, contradiction):
    found = checks.contradictions(checks.spec_of_data(expect))
    assert len(found) == 1 and contradiction in found[0]


def test_no_contradictions():
    expect = {"all": ["a(1). b.", "a(2). b."], "models": 2, "contains": ["a(1). b."], "rejects": [""],
              "cautious": "b.", "never": "a(3).", "brave": "a(2)."}
    assert checks.contradictions(checks.spec_of_data(expect)) == []


def test_pools_are_renamed_in_templates(tmp_path):
    root = init(tmp_path / "r", "R", [], [])
    sub = init(root.path / "sub" / "s", "S", ["p/1"], ["q/2"])
    sub.write_solution("dir(u;d).\nq(X,D) :- p(X), dir(D).\n")
    text = templates.template_of(sub)
    assert "__dir(u;d)." in text or "__dir((u;d))." in text, text


def test_optimum_zero_when_no_weak_constraint_applies(tmp_path):
    n = init(tmp_path / "n", "N", ["at/2", "shares/2"], [])
    n.write_solution(":~ shares(A,B), at(A,S), at(B,S+1). [1@1,A,B]\n")
    (n.path / "examples" / "apart.in.lp").write_text("at(a,1). at(b,3). shares(a,b).\n")
    (n.path / "examples" / "apart.expect.yaml").write_text("optimum: 0\n")
    (n.path / "examples" / "wrong.in.lp").write_text("at(a,1). at(b,3). shares(a,b).\n")
    (n.path / "examples" / "wrong.expect.yaml").write_text("optimum: 1\n")
    outcomes = {o.example: o for o in checks.check_all(n)}
    assert outcomes["apart"].ok and "found 0" in outcomes["wrong"].reason


@pytest.mark.parametrize("data, error", [
    ([1], "expected a mapping of expectations"),
    ({"contains": [1]}, "expected a text of facts, got 1"),
    ({"rejects": 5}, "expected a list of texts of facts"),
])
def test_malformed_expectations(data, error):
    with pytest.raises(ValueError, match=error):
        checks.spec_of_data(data)


def test_sat_with_no_models_is_a_contradiction():
    assert "sat: true, but models: 0" in checks.contradictions(checks.spec_of_data({"sat": True, "models": 0}))


def test_expectations_on_an_instance_with_no_answer_set(tmp_path):
    n = node(tmp_path, CHOICE + ":- p(1).\n")
    example(n, "contains", contains="a(1).")
    example(n, "optimum", optimum=1)
    assert outcome(n, "contains").reason == "not an answer set: a(1).  [there is no answer set at all]"
    assert outcome(n, "optimum").reason == "expected optimum [1], but there is no answer set"


def test_all_reports_the_unexpected_ones(tmp_path):
    n = node(tmp_path, "{ a(1..2) } = 1.\n")
    example(n, all=["a(1)."])
    assert outcome(n).reason == ("too many answer sets: 2+, where 1 expected (a constraint is missing or too weak); "
                                 "one not expected: a(2).")


def test_no_solution_is_a_skip(tmp_path):
    n = init(tmp_path / "n", "N", ["p/1"], ["a/1"])
    example(n, sat=True)
    assert outcome(n).status == checks.SKIP and checks.check_all(n)[0].reason == "no solution.lp"


def test_consequences_with_no_answer_set(tmp_path):
    n = node(tmp_path, CHOICE + ":- p(1).\n")
    example(n, cautious="a(1).")
    assert outcome(n).reason == "cautious: there is no answer set"


def test_a_missing_answer_set_says_why(tmp_path):
    rejecting = node(tmp_path / "r", "{ a(X) : p(X) }.\n:- a(X).\n")
    example(rejecting, "one", all=["a(1)."])
    found = outcome(rejecting, "one")
    assert found.details[-2:] == ["why: the expected answer set is rejected only by this constraint (without it, it is "
                             "an answer set):", "  #false :- a(X)."]
    forcing_more = node(tmp_path / "f", "a(X) :- p(X).\na(2).\n:- a(3).\n")
    example(forcing_more, "one", all=["a(1)."])
    assert outcome(forcing_more, "one").details[-1] == "  with all of its atoms, the rules also derive: a(2)."
    never = node(tmp_path / "n", "a(X) :- p(X), X > 5.\n:- a(9).\n")
    example(never, "one", contains=["a(1)."])
    assert outcome(never, "one").details[-2] == "  never derived by any rule: a(1)."
    assert "the constraints are not the cause" in outcome(never, "one").details[-1]
    none = node(tmp_path / "s", "{ a(X) : p(X) } = 1.\n:- a(X), p(X).\n:- a(1), a(2).\n")
    example(none, "one", sat=True)
    assert outcome(none, "one").details == ["why: an answer set is rejected only by this constraint (without it, "
                                           "there is one):", "  #false :- a(X); p(X)."]
    contradictory = node(tmp_path / "c", "a(1) :- not a(1).\n:- a(2).\n")
    example(contradictory, "one", sat=True)
    assert "the other rules (choices, definitions) are contradictory" in outcome(contradictory, "one").details[0]




def test_the_fix_prompt_quotes_the_line_and_gives_a_hint(tmp_path):
    from tiger.tools import run_errors
    code = CHOICE + "a(X) :- p(X), not (p(Y), Y > X).\n"
    n = node(tmp_path, code)
    example(n, "one", sat=True)
    found = run_errors(n, code, checks.check_all(n))
    text = "\n".join(found)
    assert f"line {len(code.splitlines())}: a(X) :- p(X), not (p(Y), Y > X).\n  error: syntax error" in text
    assert any(f.startswith("hint: `not` applies to one atom") for f in found)
    assert not any(f.startswith("<string>:") for f in found)  # clingo's message once, explained


def test_hints_for_the_usual_mistakes():
    def advice(*lines, messages=""):
        return [h.removeprefix("hint: ").split(" ")[0] for h in checks.hints(messages, list(lines))]
    assert advice("line 3: q(X) :- p(X), not (r(X), s(X)).") == ["`not`"]
    assert advice("line 3: t(S) :- S = #sum { 1,X : p(X) } + #sum { 1,X : q(X) }.") == ["an"]
    assert advice("line 3: q(X,Y) :- p(X), p(Y), (X < Y ; X > Y).") == ["a"]
    assert advice("line 3: q(X) :- p(X).") == []
    assert advice(messages="error: unsafe variables in:") == ["safety:"]


def test_a_template_call_without_its_period_is_pointed_at():
    code = ('% two calls\n__apply_template__("@dumbo/x", (a, b))\n__apply_template__("@dumbo/y",\n    (c, d)).\n'
            'p :- q.\n')
    assert checks.unended_calls(code) == [2]
    assert any("ends with a period" in h and "line 2" in h for h in checks.hints("", [], code))


def test_hints_for_a_reversed_comparison_and_an_aggregate_with_no_head():
    assert any("`<=`" in h for h in checks.hints("syntax error", ["line 3: :- d(X,D), D =< 4."]))
    unsafe = checks.hints("unsafe variables", ["line 6: N = #count { X : item(X) }."])
    assert any("defines nothing" in h for h in unsafe)
    assert not any("defines nothing" in h for h in checks.hints("", ["line 2: n(N) :- N = #count { X : item(X) }."]))


def test_clingo_errors_are_explained_line_by_line():
    # in ball_sort, a blob of clingo messages, notes and infos was sent back 10 times, and the model never fixed it
    code = ("step(1..2). box(1..2).\n"
            "in(B,T) :- box(B), step(T), not move(T,B,F).\n"
            "next(B,P) :- box(B), size(B,S), P = size(B)+1.\n"
            "top(B) = #max { P : in(B,P,_) }.\n"
            ":- box(B), in(B,P), #count { P : in(B,P) } = 4.\n")
    from tiger import asp
    said = "\n".join(checks.explain(asp.solve(code).error, code, code))
    assert "line 2: in(B,T) :- box(B), step(T), not move(T,B,F).\n  error: unsafe variable F" in said
    assert "F only under `not`: when any value will do, write `_` there" in said
    assert "`top(B) = #...` defines nothing" in said
    assert "`size(...)` is an atom, never a value" in said
    assert "P is in the tuple of an aggregate element and also outside the aggregate" in said


def test_an_aggregate_element_with_no_condition_and_a_backwards_mapping_are_explained(tmp_path):
    # in slant, `#count { P,Q : e(P,R,Q) ; e(P,Q,R) }`; in slant and strawberry_vanilla, (edge, link) backwards
    from tiger import asp
    from tiger.node import init
    from tiger.tools import empty_template_inputs
    code = "island(1,1,2). e(1,1,2).\n:- island(R,C,B), #count { P,Q : e(P,R,Q) ; e(P,Q,R) } != B.\n"
    said = "\n".join(checks.explain(asp.solve(code).error, code, code))
    assert "`e(P,Q,R)` is a tuple with no condition" in said and "is in the tuple of an aggregate" not in said
    n = init(tmp_path / "p", "p", ["e/2"], ["ok/0"], "x")
    backwards, _unmapped = empty_template_inputs(n, '__apply_template__("@dumbo/acyclic graph", (e, link)).\nok.\n')
    assert backwards.endswith("write (link, e), not (e, link).")
    assert checks.hints("", ["line 3: :~ wall(R,C) [1@1]."])[0].startswith("hint: a weak constraint is")


def test_what_the_judge_says_is_kept_short_and_whole():
    said = checks.judge_said("inside: 4\n" + "POI attacked in (1, 2)\n" * 40 + "WRONG!\n")
    assert said == "inside: 4 | POI attacked in (1, 2) (x40) | WRONG!"
    long = checks.judge_said("\n".join(f"line number {i}" for i in range(200)))
    assert long.startswith("line number 0") and long.endswith("line number 199") and " ... " in long


def test_items_sent_as_json_text_are_read():
    from pydantic import BaseModel
    from tiger.arguments import validate

    class Item(BaseModel):
        name: str
    assert validate(Item, '[{"name": "a"}, {"name": "b"}]')[0] == [{"name": "a"}, {"name": "b"}]
    assert validate(Item, ['{"name": "a"}'])[0] == [{"name": "a"}]
    assert validate(Item, "not json")[1] == ["items: a list of objects is expected, not text"]


PIGEONS = "1 { in(P,H) : hole(H) } 1 :- pigeon(P).\n"
FOURTEEN = "pigeon(1..14). hole(1..13).\n"  # no answer set if two pigeons never share a hole: long to prove
SHARED = " ".join(f"in({i},{i})." for i in range(1, 14)) + " in(14,1)."  # pigeons 1 and 14 share hole 1


def _timing_out(tmp_path, rules: str, expect: str):
    n = init(tmp_path / "n", "N", ["pigeon/1", "hole/1"], ["in/2"])
    (n.path / "examples" / "e.in.lp").write_text(FOURTEEN)
    (n.path / "examples" / "e.expect.yaml").write_text(expect)
    n.write_solution(rules)
    [o] = checks.check_all(n, timeout=2)
    assert o.status == checks.TIMEOUT
    return o.details


def test_a_timeout_says_when_the_expected_answer_set_is_rejected_and_by_what(tmp_path):
    details = _timing_out(tmp_path, PIGEONS + ":- in(P,H), in(Q,H), P < Q.\n", f"contains: {SHARED}\n")
    assert details[0].startswith("with its output fixed to the answer set the example expects (contains), the "
                                 "program has no answer set")
    assert "  #false :- in(P,H); in(Q,H); P < Q." in details


def test_a_timeout_says_when_the_expected_answer_set_is_one_and_only_finding_it_is_slow(tmp_path):
    # the optimum (one shared hole) is long to prove; the expected answer set is one of the program
    details = _timing_out(tmp_path, PIGEONS + ":~ in(P,H), in(Q,H), P < Q. [1,P,Q,H]\n", f"contains: {SHARED}\n")
    assert details[0].startswith("with its output fixed to the answer set the example expects (contains), the "
                                 "program has it as an answer set")


def test_the_answer_the_judge_accepted_is_kept_and_used_after_a_timeout(tmp_path):
    n = init(tmp_path / "n", "N", ["pigeon/1", "hole/1"], ["in/2"])
    (n.path / "judge.py").write_text("import sys\nsys.exit(0)\n")
    (n.path / "examples" / "e.in.lp").write_text("pigeon(1..2). hole(1..2).\n")
    (n.path / "examples" / "e.expect.yaml").write_text("judge: judge.py\n")
    n.write_solution(PIGEONS + ":- in(P,H), in(Q,H), P < Q.\n")
    assert [o.status for o in checks.check_all(n)] == ["pass"]
    kept = (n.path / checks.ACCEPTED / "e.lp").read_text()
    assert kept in ("in(1,1).\nin(2,2).\n", "in(1,2).\nin(2,1).\n")
    example = n.examples[0]
    spec = checks.spec_of(example)
    assert checks.expected_output(n, example, spec)[1] == "an answer set the judge accepted for this example before"


def test_an_output_shown_as_a_term_is_read(tmp_path):
    n = node(tmp_path, "{ b(X) : p(X) } = 1.\n#show a(Y) : b(X),\n  Y = X+1.\n")
    example(n, "right", "p(1).", all=["a(2)."])
    example(n, "wrong", "p(1).", contains=["a(1)."])
    assert outcome(n, "right").ok and not outcome(n, "wrong").ok
    assert templates.expand(n).count("\n") == templates.expand(n, "b(1).\n\n\n").count("\n")  # lines keep their numbers


@pytest.mark.parametrize("code", [
    "a(1). #show a(X+1) : a(X).",  # an atom too: which of the two is the output is the program's
    "{ a(1..2) }. #show a(3).",
    "#show X : X = 1..2.",
    "#show other(X) : X = 1.",
    '__apply_template__("@dumbo/x", (b, a)). #show a(1).',
    "#show a(1) : ",  # a syntax error: said elsewhere
])
def test_a_term_shown_left_as_it_is(code):
    assert asp.shown_as_rules(code, ["a/1"]) == code
