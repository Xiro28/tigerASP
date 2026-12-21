from tiger.lint import ERROR, WARNING, lint
from tiger.node import init


def issues(node):
    return {(i.level, i.where, i.text) for i in lint(node)}


def texts(node, level):
    return " | ".join(i.text for i in lint(node) if i.level == level)


def test_interface(tmp_path):
    n = init(tmp_path / "n", "N", ["p/1", "Bad/1", "q"], ["p/1"])
    found = texts(n, ERROR)
    assert "'Bad/1'" in found and "'q'" in found and "p/1 is both an input and an output" in found


def test_examples(tmp_path):
    n = init(tmp_path / "n", "N", ["p/1"], ["a/1"])
    assert "no examples" in texts(n, WARNING)
    ex = n.path / "examples"
    (ex / "e.in.lp").write_text("p(1). r(2).\n")
    (ex / "e.expect.yaml").write_text('contains: ["a(1). b(1)."]\n')
    (ex / "lost.expect.yaml").write_text("sat: true\n")
    (ex / "old.out.lp").write_text("a(1).\n")
    (ex / "f.in.lp").write_text("p(1).\n")
    errors, warnings = texts(n, ERROR), texts(n, WARNING)
    assert "atoms of r/1, which is not an input" in errors and "atoms of b/1, which is not an output" in errors
    assert "not part of an example" in warnings and "no expectations" in warnings and "not read" in warnings
    assert "no example can reject" in warnings
    (ex / "f.expect.yaml").write_text("models: 1\n")
    assert "no example can reject" not in texts(n, WARNING)


def test_solution(tmp_path):
    n = init(tmp_path / "n", "N", ["p/1"], ["a/1", "b/1"])
    n.write_solution("p(2).\na(X) :- p(X), q(X).\n")
    errors, warnings = texts(n, ERROR), texts(n, WARNING)
    assert "defines p/1, an input" in errors
    assert "q/1 is used but never defined" in warnings and "the output b/1 is never defined" in warnings
    init(n.path / "sub" / "s", "S", ["p/1"], ["a/1"])
    assert "the subproblem @tiger/s is not applied" in texts(n, WARNING)
    n.write_solution("a(X) :- p(X)\n")
    assert "syntax error" in texts(n, ERROR)


def test_choice_conditions_are_not_definitions(tmp_path):
    n = init(tmp_path / "n", "N", ["p/1"], ["a/1"])
    n.write_solution("{ a(X) : p(X), r(X) }.\nr(1).\n")
    assert texts(n, ERROR) == "" and "used but never defined" not in texts(n, WARNING)


def test_unmapped_output_of_an_applied_template(tmp_path):
    root = init(tmp_path / "r", "R", ["node/1", "cycle/2"], [])
    root.write_solution('__apply_template__("@tiger/c").\n')
    c = init(root.path / "sub" / "c", "C", ["node/1", "cycle/2"], [])
    c.write_solution('first(X) :- X = #min { Y : node(Y) }.\n'
                     '__apply_template__("@dumbo/reachable nodes", (start, first), (link, cycle)).\n'
                     ':- node(X), not reach(X).\n')  # reach/1: not mapped
    assert "reach/1 is read as local but defined by an applied template" in texts(c, ERROR)
    c.write_solution(c.solution.replace("(link, cycle))", "(link, cycle), (reach, reached))").replace("not reach", "not reached"))
    assert texts(c, ERROR) == ""


def test_pools_define_their_predicate(tmp_path):
    n = init(tmp_path / "n", "N", ["p/1"], ["a/2"])
    n.write_solution("dir(u;d).\na(X,D) :- p(X), dir(D).\n")
    assert "dir/1" not in texts(n, WARNING)


def test_every_kind_of_head_defines(tmp_path):
    n = init(tmp_path / "n", "N", ["p/1"], ["a/1"])
    n.write_solution("b(X) ; c(X) :- p(X).\n#count { X : d(X) : p(X) } = 1.\nok :- b(1).\n"
                     "a(X) :- b(X), c(X), d(X), ok.\n")
    assert "never defined" not in texts(n, WARNING) and texts(n, ERROR) == ""


def test_an_interface_that_is_not_a_list(tmp_path):
    n = init(tmp_path / "n", "N", ["p/1"], ["a/1"])
    (n.path / "problem.md").write_text("---\ninput: p/1\noutput: [a/1]\n---\n# N\n")
    assert issues(n) == {(ERROR, "problem.md", "input: expected a list of predicates, e.g. [node/1, edge/2]")}


def test_a_predicate_never_defined_breaks_the_template(tmp_path):
    root = init(tmp_path / "r", "R", ["p/1"], ["a/1"])
    n = init(root.path / "sub" / "n", "N", ["p/1"], ["a/1"])  # only a subproblem is a template
    n.write_solution("a(X) :- p(X), h(X).\n")
    assert "h/1 is used but never defined" in texts(n, WARNING)
    assert "as a template, h/1 is never defined" in texts(n, ERROR)


def test_size_and_long_programs(tmp_path):
    from tiger import lint as linting
    code = '% a comment\n__apply_template__("@tiger/x", (a, b)).\nb(X) :- p(X).\n:- b(1).\n:~ b(X). [1,X]\n#show b/1.\n'
    assert linting.size(code) == (3, 1, 2)  # b, p; not the comment, #show, nor the call
    n = init(tmp_path / "n", "N", ["p/1"], ["a/1"])
    n.write_solution("".join(f"a({i}) :- p({i}).\n" for i in range(linting.LONG + 1)))
    assert f"{linting.LONG + 1} rules: long to read at once" in texts(n, WARNING)
    n.write_solution("a(X) :- p(X).\n")
    assert "long to read" not in texts(n, WARNING)



def test_rules_commented_out_are_found_and_those_left_out_for_now_told_apart():
    code = """% R3: each run matches its clue
:- clue(L,N,K), run(L,N,S,E), E-S+1 != K.
% Every clue should correspond to a run - TEMPORARILY REMOVED TO DEBUG
% :- clue(L, N, _), not run_num(L, N, _, _).

% an old way
% p(X) :-
%     q(X).
% A run starts where a filled cell follows an empty one.
% Write the guess as {filled(R,C)} :- row(R), col(C). in the parent
"""
    from tiger.lint import commented_rules
    assert commented_rules(code) == [(":- clue(L, N, _), not run_num(L, N, _, _).", True), ("p(X) :- q(X).", False)]


def test_a_subproblem_whose_outputs_the_program_never_reads_is_an_error(tmp_path):
    # in nono, a check of runs output line_ok/1 and the root never read it: every grid was an answer
    from tiger import lint
    from tiger.node import Node, init
    root = init(tmp_path / "p", "p", ["item/1"], ["pick/1"], "Pick the good items.")
    child = init(root.path / "sub" / "check", "check", ["thing/1"], ["ok/1"], "The good things.")
    child.write_solution("ok(X) :- thing(X), X > 1.\n")
    root.write_solution('{ pick(X) } :- item(X).\n__apply_template__("@tiger/check", (thing, pick), (ok, good)).\n')
    said = [i for i in lint.lint(Node(root.path)) if "never reads" in i.text]
    assert len(said) == 1 and said[0].level == lint.ERROR and "@tiger/check computes ok/1 (here good/1)" in said[0].text
    root.write_solution('{ pick(X) } :- item(X).\n__apply_template__("@tiger/check", (thing, pick), (ok, good)).\n'
                        ':- pick(X), not good(X).\n')
    assert not [i for i in lint.lint(Node(root.path)) if "never reads" in i.text]


def test_a_rule_that_only_copies_a_predicate_is_found():
    from tiger import lint
    code = ("a_on(R,C) :- on(R,C).\n"            # a copy: found
            "b_on(C,R) :- on(R,C).\n"            # the arguments swapped: a real rule
            "c(X) :- d(X), e(X).\n"              # two literals
            "f(X) :- g(X).\nf(X) :- h(X).\n"     # f has two rules: a union, not a copy
            "k(X,X) :- m(X,X).\n")               # a repeated variable
    assert [(p, q) for _, p, q in lint.copies(code)] == [(("a_on", 2), ("on", 2))]


def test_an_incremental_programs_steps_are_no_endless_recursion():
    from tiger import lint
    steps = ("at(P,0) :- start(P).\n#program step(t).\n{ move(t) }.\nat(P+1,t) :- at(P,t-1), move(t).\n"
             "#program check(t).\n#external query(t).\n:- query(t), goal(G), not at(G,t).\n")
    assert lint.unbounded_recursion(steps) == []
    assert lint.unbounded_recursion("at(P+1) :- at(P), move.\n#program step(t).\n{ move(t) }.\n")  # base: still
