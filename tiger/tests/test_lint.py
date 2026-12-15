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
    assert "the subproblem tiger/s is not applied" in texts(n, WARNING)
    n.write_solution("a(X) :- p(X)\n")
    assert "syntax error" in texts(n, ERROR)


def test_choice_conditions_are_not_definitions(tmp_path):
    n = init(tmp_path / "n", "N", ["p/1"], ["a/1"])
    n.write_solution("{ a(X) : p(X), r(X) }.\nr(1).\n")
    assert texts(n, ERROR) == "" and "used but never defined" not in texts(n, WARNING)


def test_unmapped_output_of_an_applied_template(tmp_path):
    root = init(tmp_path / "r", "R", ["node/1", "cycle/2"], [])
    root.write_solution('__apply_template__("tiger/c").\n')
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
