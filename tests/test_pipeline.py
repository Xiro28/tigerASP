import re
from dataclasses import replace
from core.agent import apply_template
from bench import load_problems, score
from core.composer import LAST_CHECK, assemble, compose, program_of
from core.decomposer import Subtask, parse, render
from core.pipeline import ROOT, agent_text, solve
from core.library import Template, load_library
from core.validate import check_program, check_subtask
from core.asp import run
from core.templater import make

PROBLEM = "problem\n\nExample: size(4). clue(1,1,1,4). clue(1,3,2,3). clue(3,1,3,2). clue(4,4,3,3)."  # the example is copied from it

DECOMPOSITION = """<output>cell/4</output>
<example>
size(4). clue(1,1,1,4). clue(1,3,2,3). clue(3,1,3,2). clue(4,4,3,3).
</example>
<expected>
cell(1,1,1,4) cell(1,2,3,1) cell(1,3,2,3) cell(1,4,4,2) cell(2,1,4,3) cell(2,2,2,2) cell(2,3,3,4) cell(2,4,1,1)
cell(3,1,3,2) cell(3,2,1,3) cell(3,3,4,1) cell(3,4,2,4) cell(4,1,2,1) cell(4,2,4,4) cell(4,3,1,2) cell(4,4,3,3)
</expected>
<subtask>
{"goal": "assign a pair to every cell", "description": "every cell (R,C) with R,C in 1..N gets exactly one pair (A,B) with A,B in 1..N", "in": "n/1", "visible": "square/4", "rename": {"n": "size", "square": "cell"}}
</subtask>
<subtask>
{"goal": "the first components form a Latin square", "description": "in every row and column each first component A appears once", "in": "square/4", "visible": "", "rename": {"square": "cell"}}
</subtask>
<subtask>
{"goal": "the second components form a Latin square", "description": "in every row and column each second component B appears once", "in": "square/4", "visible": "", "rename": {"square": "cell"}}
</subtask>
<subtask>
{"goal": "all pairs are different", "description": "no pair (A,B) is in two cells", "in": "square/4", "visible": "", "rename": {"square": "cell"}}
</subtask>
<subtask>
{"goal": "respect the clues", "description": "every given(R,C,A,B) must be in square", "in": "given/4, square/4", "visible": "", "rename": {"given": "clue", "square": "cell"}}
</subtask>"""

CODES = [  # neutral subtasks: n/1, square/4, given/4 (renamed onto size/1, cell/4, clue/4)
    "```asp\n1 { square(R,C,A,B) : num(A), num(B) } 1 :- num(R), num(C).\n```",  # S1, num/1 not defined
    "```asp\nnum(1..N) :- n(N).\n1 { square(R,C,A,B) : num(A), num(B) } 1 :- num(R), num(C).\n```",
    "```asp\n:- square(R,C1,A,_), square(R,C2,A,_), C1 < C2.\n:- square(R1,C,A,_), square(R2,C,A,_), R1 < R2.\n```",
    "```asp\n:- square(R,C1,_,B), square(R,C2,_,B), C1 < C2.\n:- square(R1,C,_,B), square(R2,C,_,B), R1 < R2.\n```",
    "```asp\n:- square(R1,C1,A,B), square(R2,C2,A,B), (R1,C1) != (R2,C2).\n```",
    "```asp\n:- given(R,C,A,B), not square(R,C,A,B).\n```",
]


class FakeLLM:
    """Answers the decomposer with DECOMPOSITION and the agents with CODES in order, recording the messages."""

    def __init__(self, codes):
        self.codes, self.messages = list(codes), []

    def __call__(self, system, user):
        self.messages.append(user)
        if system.startswith(("You review", "You validate", "You check")) or "Now check the whole" in user:
            return "OK"
        return DECOMPOSITION if system.startswith("You split") else self.codes.pop(0)


def test_parse_decomposition():
    d = parse(DECOMPOSITION)
    assert [s.id for s in d.subtasks] == ["S1", "S2", "S3", "S4", "S5"]
    assert (d.output, d.inputs(), d.subtasks[4].inputs, d.subtasks[1].outputs) == (["cell/4"], ["size/1", "clue/4"], ["given/4", "square/4"], [])
    assert d.subtasks[0].rename == {"n": "size", "square": "cell"}
    assert d.facts.startswith("size(4).") and "cell(4,4,3,3)" in d.expected


def test_a_subtask_with_fields_written_as_lists_is_read_as_their_lines():
    answer = ('<output>reach/1</output><subtask>{"goal": ["reach", "from start"], "in": ["edge/2", "start/1"], "visible": ["reach/1"], '
              '"rename": {"edge": "edge", "start": "start", "reach": "reach"}}</subtask>')
    s = parse(answer).subtasks[0]
    assert (s.goal, s.inputs, s.outputs, s.tests) == ("reach\nfrom start", ["edge/2", "start/1"], ["reach/1"], [])


def test_a_renaming_onto_an_atom_instead_of_a_name_is_sent_back():
    from core.decomposer import problems
    answer = ('<output>reach/1</output><subtask>{"goal": "reach", "in": "edge/2, start/1", "visible": "reach/1", '
              '"rename": {"edge": "road(A,B,_)", "start": "start", "reach": "reach"}}</subtask>')
    issues = problems(parse(answer))
    assert any('maps edge onto "road(A,B,_)", which is not a predicate name' in i for i in issues)
    assert not any("not a predicate name" in i for i in problems(parse(answer.replace("road(A,B,_)", "link"))))


def checker_llm(decompositions, wholes, singles=None):
    """An LLM for decompose(): the decomposer's answers, the checker's verdicts on each subtask alone (OK unless given)
    and on the whole; records (system, user) of every call."""
    sent = []
    def ask(system, user):
        sent.append((system, user))
        if system.startswith("You check"):
            return singles.pop(0) if singles else "OK"
        return wholes.pop(0) if "Now check the whole" in user else decompositions.pop(0)
    return ask, sent


def test_the_checker_sees_each_subtask_alone_then_the_whole_with_its_history():
    from core.decomposer import decompose
    missing = DECOMPOSITION[:DECOMPOSITION.rindex("<subtask>")]  # without "respect the clues"
    ask, sent = checker_llm([missing], [DECOMPOSITION, "OK"], ["- S1 does not say the range of the pairs"])
    d = decompose(ask, "the problem", reviews=3)
    assert len(d.subtasks) == 5 and d.reviews == ["corrected", "OK"]
    singles = [u for s, u in sent if s.startswith("You check")]
    assert len(singles) == 4 + 5  # each subtask alone in each round: 4 of the first decomposition, 5 of the corrected
    assert "S1 goal: assign a pair" in singles[0] and "S2 goal" not in singles[0] and "Problem:\n\nthe problem" in singles[0]
    whole = [u for s, u in sent if "Now check the whole" in u][0]
    assert "- S1 does not say the range of the pairs" in whole and "Subtask S4, checked alone" in whole and "Your evaluation:" in whole
    assert whole.index("Subtask S1, checked alone") < whole.index("Above are your evaluations")  # at the head of the message
    assert [s for s, u in sent if "Now check the whole" in u][0].startswith("You split")  # the decomposer's format
    assert [e["result"][0] for e in d.exchanges][:2] == ["ok", "check S1: issues"] and d.exchanges[5]["result"] == ["corrected"]


def test_a_correction_that_cannot_be_read_keeps_the_decomposition():
    from core.decomposer import decompose
    ask, _ = checker_llm([DECOMPOSITION], ["the subtasks are fine but S2 could be split"])
    d = decompose(ask, "problem", reviews=2)
    assert len(d.subtasks) == 5 and d.reviews[0].startswith("the correction cannot be used")
    assert decompose(lambda system, user: DECOMPOSITION, "problem", reviews=0).reviews == []


def test_scratch_run_with_composer_feedback_is_correct_on_the_hidden_instances():
    llm = FakeLLM(CODES)
    result = solve(PROBLEM, llm)
    s1 = result["decomposition"]["subtasks"][0]
    assert (s1["attempts"], s1["errors"]) == (2, [])
    assert "num/1 is not in 'in' and not defined here" in llm.messages[8] and "How:" not in llm.messages[7]  # 0 decomposer, 1-5 checks, 6 whole
    assert "The subtask to check" in llm.messages[1] and result["decomposition"]["reviews"] == ["OK"]
    # S1's writer got the errors of its first attempt in its conversation; the composer's LLM reviews the composed program
    assert result["outcome"] == "VERIFIED" and [e["result"] for e in result["composer_exchanges"]] == [["composer: OK"]]
    problem = load_problems()["graeco_latin"]
    assert all(s["correct"] for s in score(result["program"], problem).values())


def test_composer_checks_the_assembled_program():
    s = Subtask("S1", "g", inputs=["size/1"], outputs=["cell/4"], code="cell(1,1,1,1).\nsize(3).")
    assert check_subtask(s) == ["do not define size/1: it is an input of this subtask (its facts are given at solve time)"]
    s.code = "num(1..N) :- size(N).\ndelta(1).\ncell(R,C,A,B) :- num(R), num(C), num(A), delta(d), B = A + d."
    assert any("operation undefined" in e for e in check_subtask(s))
    d = pieces_of(GOOD)
    shown, program = program_of(d), assemble(d)
    assert '__template__("tiger/S1")' in shown and "#defined size/1." in shown and "#defined clue/4." in shown
    assert '__apply_template__("tiger/S1", (n, size), (square, cell)).' in shown and shown.endswith("#show cell/4.\n")
    assert "1 <= { cell(R,C,A,B)" in program and "square(" not in program and ":- clue(R,C,A,B); not cell(R,C,A,B)." in program
    errors, report = check_program(program, d.facts, d.expected, d.output)
    assert errors == [] and report["match"] is True
    errors, report = check_program(program, d.facts, "cell(1,1,2,2)", d.output)
    assert errors[0].startswith("on the example the expected output is not an answer set") and report["match"] is False


def test_template_expanded_by_dumbo_asp():
    template = Template("symmetric closure", "symmetric closure", "closure(X,Y) :- relation(X,Y).\nclosure(X,Y) :- relation(Y,X).")
    code, errors = apply_template('__apply_template__("@dumbo/symmetric closure", (relation, road), (closure, link)).', [template])
    assert not errors and "link(X,Y) :- road(X,Y)." in code and "link(X,Y) :- road(Y,X)." in code
    assert not apply_template('__apply_template__("symmetric closure", (relation, road), (closure, link)).', [template])[1]
    assert apply_template("link(X,Y) :- road(X,Y).", [template])[1][0].startswith("no __apply_template__")
    assert apply_template("link(X :- road(X,Y).", [template])[1][0].startswith("the code does not parse")
    assert "not predicates of the template" in apply_template('__apply_template__("symmetric closure", (foo, bar)).', [template])[1][0]
    # adapters over helpers with plain names: from road/3 (with a weight) to the template's relation/2
    code, errors = apply_template('road2(X,Y) :- road(X,Y,W).\n__apply_template__("symmetric closure", (relation, road2), (closure, link)).',
                                  [template])
    assert not errors and "road2(X,Y) :- road(X,Y,W)." in code and "link(X,Y) :- road2(X,Y)." in code
    # directives (here #minimize) stay out of what dumbo-asp parses, after the expansion
    code, errors = apply_template('__apply_template__("symmetric closure", (relation, road), (closure, link)).\n'
                                  "#minimize { 1,X,Y : link(X,Y) }.", [template])
    assert not errors and "link(X,Y) :- road(Y,X)." in code and ":~ link(X,Y). [1@0,X,Y]" in code
    # a template with local predicates: dumbo-asp gives them a UUID and its debug rules are dropped
    sudoku = Template("Sudoku", "Sudoku", "")
    code, errors = apply_template('__clue((R,C),V) :- clue(R,C,V).\n__apply_template__("@dumbo/Sudoku", (clue, __clue), (assign, __assign)).\n'
                                  "assign(R,C,V) :- __assign((R,C),V).", [sudoku])
    assert not errors and "__debug__" not in code and re.search(r"__square_[0-9a-f_]{36}", code)
    library = {t.name: t for t in load_library(ROOT / "core" / "library" / "templates.yaml")}
    assert "relation/2" in library["symmetric closure"].inputs and "closure/2" in library["symmetric closure"].outputs


def pieces_of(codes):
    """The decomposition of DECOMPOSITION with the code of its five subtasks."""
    d = parse(DECOMPOSITION)
    for subtask, code in zip(d.subtasks, codes):
        subtask.code = subtask.applied = code
        subtask.source = "agent"
        assert make(subtask) == []
    return d


GOOD = [c.split("\n", 1)[1].rsplit("```", 1)[0].strip() for c in CODES[1:]]


def test_the_composer_fixes_the_wiring_itself_and_checks_the_program_again():
    d = pieces_of(GOOD)
    d.subtasks[4].rename, d.subtasks[4].adapters = {"given": "flipped", "square": "cell"}, "flipped(R,C,B,A) :- clue(R,C,A,B)."  # UNSAT
    fix = '<wiring id="S5">\n__apply_template__("tiger/S5", (given, clue), (square, cell)).\n</wiring>'
    verdicts, asked = iter([fix, "OK"]), []
    result = compose(lambda s, u: asked.append(s) or next(verdicts), d, "problem", 2)
    assert result["errors"] == [] and result["report"]["match"] and (d.subtasks[4].rename, d.subtasks[4].adapters) == ({"given": "clue", "square": "cell"}, "")
    assert [e["result"][0] for e in result["exchanges"]] == ["composer: wirings written", "S5: wiring changed", "composer: OK"]
    assert all(s.startswith("You validate") for s in asked) and len(asked) == 2  # one role: no fixer


def test_wiring_changes_that_fail_are_rejected_or_undone():
    d = pieces_of(GOOD)  # a correct program; the composer objects anyway
    verdicts = iter(['- S2 wiring looks wrong\n<wiring id="S2">\n__apply_template__("tiger/S2", (square, size)).\n</wiring>',  # size/4 next to size/1: rejected
                     '<wiring id="S2">\n__apply_template__("tiger/S2", (square, ones)).\nones(R,C,1,B) :- cell(R,C,A,B).\n</wiring>',  # UNSAT: undone
                     "OK"])
    result = compose(lambda s, u: next(verdicts), d, "problem", 2)
    assert result["exchanges"][1]["result"][0].startswith("S2: rejected, kept as before: size is used with different arities")
    assert any("undone" in r for r in result["exchanges"][3]["result"]) and result["errors"] == []
    assert d.subtasks[1].rename == {"square": "cell"} and d.subtasks[1].adapters == ""


def test_the_program_is_made_of_templates_and_a_library_template_stays_a_call():
    template = Template("symmetric closure", "symmetric closure", "")
    sub = Subtask("S1", "symmetric links", inputs=["relation/2"], outputs=["link/2"], source="template", templates=["symmetric closure"],
                  rename={"relation": "road2", "link": "sym"}, adapters="road2(X,Y) :- road(X,Y,W).")
    sub.applied = '__apply_template__("@dumbo/symmetric closure", (closure, link)).'
    sub.code = apply_template(sub.applied, [template])[0]
    assert make(sub) == [] and "@dumbo/symmetric closure" in sub.made
    d = parse("<output>sym/2</output><example>road(1,2,5).</example><expected>sym(1,2) sym(2,1)</expected>")
    d.subtasks = [sub]
    shown = program_of(d)
    assert '__apply_template__("@dumbo/symmetric closure", (closure, link)).' in shown and "#defined road/3." in shown
    assert '__apply_template__("tiger/S1", (link, sym), (relation, road2)).\nroad2(X,Y) :- road(X,Y,W).' in shown
    errors, report = check_program(assemble(d), d.facts, d.expected, d.output)
    assert errors == [] and report["match"] is True


def test_the_writer_keeps_its_history_and_gets_the_checks():
    from core import agent
    sub = Subtask("S1", "rows", "each value once per row", inputs=["assign/3"],
                  tests=[{"case": "", "facts": "assign(1,1,5). assign(1,2,5).", "unsat": True}])
    codes = ["```asp\n:- assign(R,C,V), assign(R,C,V), C != C.\n```", "```asp\n:- assign(R,C1,V), assign(R,C2,V), C1 < C2.\n```"]
    sent = []
    ask = lambda system, user: sent.append(user) or codes.pop(0)
    agent.solve(sub, [], ask, 3)
    assert sub.ok and sub.attempts == 2 and sub.test_result == "passed" and "C1 < C2" in sub.code
    assert "The test fails" in sent[1] and "C != C" in sent[1] and "Subtask: rows" in sent[1]


def test_a_failing_template_is_fixed_in_the_adapters_without_falling_back():
    from core import agent
    template = Template("symmetric closure", "symmetric closure", "closure(X,Y) :- relation(X,Y).\nclosure(X,Y) :- relation(Y,X).")
    sub = Subtask("S1", "symmetric links", inputs=["road/3"], outputs=["link/2"])
    codes = ['```asp\n__apply_template__("@dumbo/symmetric closure", (relation, road), (closure, link)).\n```',  # road/3 read as road/2: fails
             '```asp\n__road(X,Y) :- road(X,Y,W).\n__apply_template__("@dumbo/symmetric closure", (relation, __road), (closure, link)).\n```']
    sent = []
    agent.solve(sub, [template], lambda s, u: sent.append(u) or codes.pop(0), 3)
    assert sub.source == "template" and sub.ok and sub.attempts == 2
    assert "The checks failed" in sent[1] and "__apply_template__" in sub.applied


def test_interface_predicates_are_never_local():
    d = parse('<output>cell/4</output><subtask>{"goal": "g", "in": "size/1", "visible": "__a/3"}</subtask>'
              '<subtask>{"goal": "h", "in": "__a/3", "visible": "cell/4"}</subtask>')
    assert d.subtasks[0].outputs == ["a/3"] and d.subtasks[1].inputs == ["a/3"]


def test_templates_named_by_the_decomposer_only_with_templates_and_unknown_names_dropped():
    from core.pipeline import named_templates
    d = parse(DECOMPOSITION)
    d.subtasks[0].templates, d.subtasks[1].templates = ["Latin Square", "no such template"], ["no such template"]
    templates = named_templates(d, {"templates": True})
    assert list(templates) == ["S1"] and [t.name for t in templates["S1"]] == ["Latin Square"]
    assert (d.subtasks[0].templates, d.subtasks[1].templates) == (["Latin Square"], [])
    templates = named_templates(d, {"templates": False})
    assert templates == {} and d.subtasks[0].templates == []


def test_expand_template_tool_of_a_writer_that_applies_a_template():
    from core import agent
    template = Template("symmetric closure", "symmetric closure", "closure(X,Y) :- relation(X,Y).\nclosure(X,Y) :- relation(Y,X).")
    _, expand = agent.expander([template])["expand_template"]
    assert "link(X,Y) :- road(Y,X)." in expand('__apply_template__("@dumbo/symmetric closure", (relation, road), (closure, link)).')
    assert expand("link(X,Y) :- road(X,Y).").startswith("errors:")


def test_every_subtask_becomes_a_stateless_template():
    from core.templater import make
    sub = Subtask("S1", "one value per cell", inputs=["size/1"], outputs=["assign/3"], source="agent")
    sub.code = sub.applied = "num(1..N) :- size(N).\n1 { assign(R,C,V) : num(V) } 1 :- num(R), num(C)."
    assert make(sub) == []
    assert sub.made.startswith('__template__("tiger/S1").') and "__num(" in sub.made and "__static_" not in sub.made
    assert "assign(" in sub.code and "num(" not in sub.code.replace("__num_", "")  # the helper got a UUID
    assert run(sub.code + "\nsize(2).", models=0)["status"] == "SAT"


def test_the_writer_runs_the_tests_of_its_subtask():
    from core import agent
    sub = Subtask("S1", "g", inputs=["p/1"], tests=[{"case": "", "facts": "p(1). p(2).", "unsat": True}, {"case": "", "facts": "p(1)."}])
    codes = ["```asp\n:- p(X), X > 5.\n```", "```asp\n:- p(X), p(Y), X < Y.\n```"]
    seen = []
    agent.solve(sub, None, lambda s, u: seen.append(u) or codes.pop(0), 3)
    assert "The test fails" in seen[1] and sub.ok and sub.attempts == 2 and sub.test_result == "passed"


def test_directives_stay_out_of_the_template_and_unparsable_code_is_kept():
    from core.templater import make
    sub = Subtask("S1", "cheapest", inputs=["w/2"], outputs=["pick/1"], source="agent")
    sub.code = "#const k=1.\n{ pick(X) : w(X,_) } = k.\n#minimize{ W,X : pick(X), w(X,W) }."
    assert make(sub) == [] and ",s1]" in sub.made and ":~" in sub.code and "#const" in sub.code  # #minimize is printed as :~, its tuple tagged
    assert run(sub.code + "\nw(1,5). w(2,3).\n#show pick/1.", models=0)["answers"][-1] == ["pick(2)"]
    # a directive over a helper: it gets the name dumbo-asp gave the helper in the rules
    helper = Subtask("S3", "cheapest", inputs=["w/2"], outputs=["pick/1"], source="agent")
    helper.code = "{ chosen(X) : w(X,_) } = 1.\npick(X) :- chosen(X).\n#minimize{ W,X : chosen(X), w(X,W) }."
    assert make(helper) == [] and len(set(re.findall(r"__chosen\w*", helper.code))) == 1
    assert run(helper.code + "\nw(1,5). w(2,3).\n#show pick/1.", models=0)["answers"][-1] == ["pick(2)"]
    pool = Subtask("S2", "values", inputs=[], outputs=["v/1"], source="agent", code="v(1;2;3).")
    assert make(pool) == [] and pool.code == "v(1;2;3)." and pool.made.startswith('__template__("tiger/S2")')  # pools go through dumbo-asp too


FORMS = {  # every kind of statement the templater lets through dumbo-asp (core/dumbo.py): code -> facts of its in
    "choice with bounds and a comparison": ("1 { pick(X) : item(X), X > 1 } 2.", "item(1..3)."),
    "pool": ("val(1;2;3).\nout(X) :- val(X), item(X).", "item(2..4)."),
    "classical negation": ("-ok(X) :- item(X), not good(X).\ngood(X) :- item(X), X < 2.\nout(X) :- -ok(X).", "item(1..3)."),
    "disjunction": ("left(X) ; right(X) :- item(X).\nout(X) :- left(X).", "item(1..2)."),
    "conditional literal and aggregates": ("all :- item(X) : item(X), X > 0.\nout(N) :- all, N = #count { X : item(X) }.\n"
                                           "out(S) :- S = #sum { X,X : item(X) }.", "item(1..3)."),
    "#const": ("#const k = 2.\nout(X) :- item(X), X <= k.", "item(1..3)."),
    "weak constraint and #minimize": ("{ pick(X) : item(X) } = 1.\n:~ pick(X). [X@1,X]\n#minimize { 1,X : pick(X), X > 1 }.\nout(X) :- pick(X).", "item(1..3)."),
    "#show of a helper": ("helper(X) :- item(X).\nout(X) :- helper(X).\n#show helper/1.", "item(1..2)."),
}


def test_every_form_the_templater_accepts_keeps_its_answer_sets():
    """A6: the template expanded by dumbo-asp has the same answer sets as the writer's code (the optimal ones when it
    optimizes), on the in/visible predicates, for every kind of statement the templater lets through."""
    from core.asp import run
    from core.templater import make
    for name, (code, facts) in FORMS.items():
        outputs = sorted({f"{p}/1" for p in ("out", "pick") if f"{p}(" in code})
        sub = Subtask("S1", name, inputs=["item/1"], outputs=outputs, source="agent", code=code, applied=code)
        assert make(sub) == [], name
        shown = "".join(f"\n#show {o}." for o in outputs)
        def answer_sets(program):
            found = run(program + "\n" + facts + shown, models=0)
            optimal = found["answers"][-1:] if ":~" in program or "#minimize" in program else found["answers"]
            return sorted(sorted(a for a in answer if not a.startswith("helper")) for answer in optimal)
        assert answer_sets(sub.code) == answer_sets(code), name


def test_the_costs_of_two_subtasks_add_up_even_when_their_tuples_are_equal():
    """A5: each subtask's cost tuples carry its id, so equal tuples of two subtasks are not counted once."""
    from core.asp import run
    from core.templater import make
    pieces = [Subtask(f"S{k}", "penalty", inputs=["item/1"], source="agent", code=":~ item(X). [1@1,X]") for k in (1, 2)]
    assert all(make(s) == [] for s in pieces)
    alone, both = run(pieces[0].code + "\nitem(a).", models=0), run(pieces[0].code + "\n" + pieces[1].code + "\nitem(a).", models=0)
    assert alone["costs"][-1] == [1] and both["costs"][-1] == [2]  # untagged, both would cost 1


def test_a_goal_on_two_lines_keeps_the_template():
    from core.decomposer import Subtask
    from core.templater import make
    sub = Subtask(id="S1", goal="first line\nsecond line", inputs=["size/1"], outputs=["num/1"], source="agent")
    sub.code = sub.applied = "n(1..N) :- size(N).\nnum(X) :- n(X)."
    make(sub)
    assert "no template" not in sub.made and "first line second line" in sub.made and "__n_" in sub.code


def test_the_writer_runs_its_code_with_run_code_before_answering():
    from core import conversation as mcp_solver
    from core.agent import solve as write_subtask
    bad, good = CODES[0].strip("`asp\n"), CODES[1]

    class ToolLLM:  # first runs a wrong code, then answers with the right one
        def __init__(self):
            self.sent = []

        def chat(self, messages, tools):
            self.sent.append(messages)
            if messages[-1]["role"] == "user":
                return {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "run_code", "arguments": {"code": bad}}}]}
            return {"role": "assistant", "content": good}

        def tool_calls(self, message):
            return [("", c["function"]["name"], c["function"]["arguments"]) for c in message.get("tool_calls") or []]

        def tool_reply(self, call_id, name, text):
            return {"role": "tool", "content": text, "tool_name": name}

    llm = ToolLLM()
    subtask = parse(DECOMPOSITION).subtasks[0]
    tools = lambda system, text, local, history=None: mcp_solver.talk(llm, system, text, [], local, history, mcp=False)
    write_subtask(subtask, None, None, 3, tools=tools)
    messages = llm.sent[-1]
    reply = [m for m in messages if m["role"] == "tool"][0]
    assert "run_code" in messages[0]["content"]
    assert "num/1 is not in 'in' and not defined here" in reply["content"]
    assert (subtask.attempts, subtask.errors, subtask.ok) == (1, [], True)  # fixed while writing: accepted at the first answer


def test_a_wrong_program_is_not_fixed_and_fails():
    d = pieces_of(GOOD)
    asked = []
    result = compose(lambda s, u: asked.append(s) or "WRONG: S2 encodes another rule", d, "problem", 2)
    assert len(asked) == 1 and result["errors"][-1] == "the program is wrong, not fixable by small changes: S2 encodes another rule"


def test_a_rewrite_of_a_wiring_is_rejected():
    d = pieces_of(GOOD)
    rewrite = '__apply_template__("tiger/S2", (square, cell)).\n' + "\n".join(f"r{k}(X) :- cell(X,_,_,_)." for k in range(8))
    verdicts = iter([f'- S2 wiring wrong\n<wiring id="S2">\n{rewrite}\n</wiring>', "OK"])
    result = compose(lambda s, u: next(verdicts), d, "problem", 1)
    assert any("do not rewrite" in r for e in result["exchanges"] for r in e["result"]) and "r0(" not in d.subtasks[1].adapters


def test_problems_placed_in_a_subtask_go_back_to_its_writer():
    d = pieces_of(GOOD)
    verdicts, asked = iter(["WRONG:\n- **S2**: encodes another rule\n- something general", "OK"]), []
    result = compose(lambda s, u: next(verdicts), d, "problem", 2, lambda s, problems: asked.append((s.id, problems)) or f"{s.id}: fixed")
    assert asked == [("S2", ["S2: encodes another rule"])] and result["errors"] == []
    assert result["exchanges"][1]["result"][0] == "S2: fixed"


def test_the_writer_fixes_in_its_own_conversation():
    from core.agent import fix
    d = pieces_of(GOOD)
    s1, sent = d.subtasks[0], []
    history = [{"role": "user", "content": "the subtask"}, {"role": "assistant", "content": "my first code"}]
    answer = "```asp\n" + GOOD[0] + "\n```"
    result = fix(s1, ["S1: too slow"], lambda system, user: sent.append(user) or answer, 2, None, None, False, history)
    assert "my first code" in sent[0] and "S1: too slow" in sent[0] and result.startswith("S1: fixed by its writer")
    assert len(history) == 4 and s1.ok


def test_the_decomposer_must_rename_every_in_and_visible_and_connect_them():
    from core.decomposer import problems
    d = parse(DECOMPOSITION)
    assert problems(d) == []
    d.subtasks[0].rename = {"n": "size"}  # square/4 not renamed: cell/4 is defined by no subtask
    assert "S1: rename its square onto a predicate of the problem" in problems(d)
    assert "no subtask defines the output cell/4: rename the visible of the subtask that gives it onto cell" in problems(d)
    d.subtasks[0].rename = {"n": "size", "square": "cell"}
    d.subtasks[1].outputs, d.subtasks[1].rename = ["dup/4"], {"square": "cell", "dup": "cell"}
    assert "S2 and S1 both define cell/4: rename one of them onto another predicate" in problems(d)


REUSE = DECOMPOSITION.replace(  # S3 (the second components) is the Latin square of S2 applied to the swapped pairs
    '{"goal": "the second components form a Latin square", "description": "in every row and column each second component B appears once", "in": "square/4", "visible": "", "rename": {"square": "cell"}}',
    '{"reuse": "S2", "rename": {"square": "swapped"}, "adapters": "swapped(R,C,B,A) :- cell(R,C,A,B)."}')


def reuse_pieces():
    """The decomposition REUSE with the code of S1, S2, S4, S5 (S3 has no code of its own)."""
    from core.decomposer import share
    d = parse(REUSE)
    for subtask, code in zip([s for s in d.subtasks if not s.reuse], [GOOD[0], GOOD[1], GOOD[3], GOOD[4]]):
        subtask.code = subtask.applied = code
        subtask.source = "agent"
        assert make(subtask) == []
    share(d)
    return d


def test_a_reuse_applies_the_template_of_another_subtask_with_its_own_renaming():
    from core.decomposer import problems
    d = parse(REUSE)
    s3 = d.subtasks[2]
    assert (s3.reuse, s3.goal, s3.inputs, s3.code) == ("S2", d.subtasks[1].goal, ["square/4"], "")
    assert problems(d) == [] and "swapped/4" not in d.inputs()
    d = reuse_pieces()
    program = program_of(d)
    assert program.count('__template__("tiger/S2")') == 1 and '__apply_template__("tiger/S2", (square, swapped)).' in program
    assert "tiger/S3" not in program and d.subtasks[2].ok
    result = compose(lambda s, u: "OK", d, "problem", 1)
    assert result["errors"] == [] and result["report"]["match"]


def test_a_problem_in_the_code_of_a_reuse_goes_to_the_writer_of_the_subtask_it_reuses():
    d = reuse_pieces()
    verdicts, asked = iter(["- S3: too slow", "OK"]), []
    compose(lambda s, u: next(verdicts), d, "problem", 2, lambda s, problems: asked.append((s.id, problems)) or f"{s.id}: fixed")
    assert asked == [("S2", ["(in S3, your template applied again with another renaming) S3: too slow"])]


def test_a_reuse_of_no_written_subtask_and_unsafe_adapters_are_issues():
    from core.decomposer import problems
    d = parse(REUSE.replace('"reuse": "S2"', '"reuse": "S9"'))
    assert any(i.startswith("S3: it reuses S9, which is not a subtask written") for i in problems(d))
    d = parse(DECOMPOSITION)
    d.subtasks[0].rename, d.subtasks[0].adapters = {"n": "size2", "square": "cell"}, "size2(I) :- size(N), I < N."
    assert any(i.startswith("S1: its adapters do not run in clingo") and "unsafe" in i for i in problems(d))


def test_the_wiring_written_with_a_wrong_is_applied_and_checked_again():
    d = pieces_of(GOOD)
    d.subtasks[4].rename, d.subtasks[4].adapters = {"given": "flipped", "square": "cell"}, "flipped(R,C,B,A) :- clue(R,C,A,B)."  # UNSAT
    fix = '<wiring id="S5">\n__apply_template__("tiger/S5", (given, clue), (square, cell)).\n</wiring>'
    verdicts = iter([f"WRONG:\n- S5 wiring: the pair of the clue is swapped\n{fix}", "OK"])
    result = compose(lambda s, u: next(verdicts), d, "problem", 2)
    assert result["errors"] == [] and result["report"]["match"]


def test_an_empty_decomposition_is_asked_again_without_reasoning():
    asked = []
    def ask(system, user, think=None):
        asked.append((user, think))
        return "" if len(asked) == 1 else DECOMPOSITION
    from core.decomposer import decompose
    assert decompose(ask, "problem", reviews=0).subtasks
    assert asked[0][1] is None and asked[1][1] == "false" and "missing subtasks" in asked[1][0]


def test_a_grounding_too_long_is_counted_by_predicate_and_sent_to_the_writer_that_defines_it():
    from core.asp import ground_counts
    from core.composer import too_big
    counts = ground_counts("n(1..300). __p(X,Y,Z) :- n(X), n(Y), n(Z).", 2)
    assert counts["__p"] > 100000 and counts["n"] == 300
    assert ground_counts("n(1..3). { __q(X) } :- n(X). :- n(Y), __q(X), X < Y.", 2)[":-__q"] == 2
    d = reuse_pieces()
    local = re.search(r"\b(__\w+_[0-9a-f]{8}_\w+)\(", assemble(d)).group(1)
    lines = too_big(d, {local: 900000, "cell": 1000})
    assert list(lines) == ["S1"] and f"{local.split('_')[2]}: 900000" in lines["S1"]
    from core.composer import grounded_by, summary
    shown = summary(["on the example the grounding takes more than 30 s"], {"status": "UNKNOWN", "answers": [], "match": None},
                    grounded_by(d, {local: 900000, "cell": 1000}))
    assert f"- S1: {local.split('_')[2]}: 900000" in shown  # the composer sees what clingo counted, by subtask


def test_the_composer_keeps_its_conversation_across_the_rounds():
    d = pieces_of(GOOD)
    d.subtasks[4].rename, d.subtasks[4].adapters = {"given": "flipped", "square": "cell"}, "flipped(R,C,B,A) :- clue(R,C,A,B)."
    fix = '<wiring id="S5">\n__apply_template__("tiger/S5", (given, clue), (square, cell)).\n</wiring>'
    verdicts, seen = iter([f"- S5 wiring: the pair of the clue is swapped\n{fix}", "OK"]), []
    compose(lambda s, u: (seen.append(u), next(verdicts))[1], d, "problem", 2)
    assert seen[0].startswith("Problem:") and "Your earlier attempts" not in seen[0]
    assert "S5 wiring: the pair of the clue is swapped" in seen[1] and "What was done for your last answer:\n- S5: wiring changed" in seen[1]


def test_the_expected_output_is_compared_only_on_the_predicates_it_lists():
    from core.validate import expected_constraints
    code = "{ position(1,1); position(1,2) } = 1.\ntotal(5).\n"
    errors, report = check_program(code, "item(1).", "position(1,2).", ["position/2", "total/1"])
    assert errors == [] and report["match"] is True
    assert ":- total(" not in expected_constraints(["position/2", "total/1"], "position(1,2).")


class ChatLLM:
    """An LLM that chats (its answers in order, as messages): roles keep their conversation with it as messages."""
    model, temperature, seed, tokens = "fake", 0.0, 0, 0

    def __init__(self, answers):
        self.answers, self.sent = list(answers), []

    def chat(self, messages, tools, think=None):
        self.sent.append(([dict(m) for m in messages], tools))
        answer = self.answers.pop(0)
        return answer if isinstance(answer, dict) else {"role": "assistant", "content": answer}

    def tool_calls(self, message):
        return [("", name, {"code": code}) for name, code in message.get("calls", [])]

    def tool_reply(self, call_id, name, text):
        return {"role": "tool", "content": text}


def test_the_composer_checks_its_hypotheses_with_clingo_before_it_reports_them():
    d = pieces_of(GOOD)
    calls = [("run_clingo", "p(1..3). q(X) :- p(X), X > 1."), ("run_program", d.facts), ("run_clingo", "n(1..2000). r(X,Y,Z) :- n(X), n(Y), n(Z).")]
    llm = ChatLLM([{"role": "assistant", "content": "", "calls": calls}, "OK"])
    result = compose(lambda s, u: "OK", d, "problem", 2, llm=llm)
    messages, tools = llm.sent[1]
    assert "run_clingo runs any code alone" in messages[0]["content"] and {t["function"]["name"] for t in tools} == {"run_clingo", "run_program", "rewire"}
    clingo, program, slow = [m["content"] for m in messages if m["role"] == "tool"]
    assert result["errors"] == [] and clingo.startswith("status: SAT") and "q(2) q(3)" in clingo
    assert program.startswith("status: SAT") and "cell(" in program
    assert "grounding over" in slow and "ground rules in" in slow and "r: " in slow


def test_the_composer_rewires_with_its_tool_and_sees_the_new_run():
    d = pieces_of(GOOD)
    d.subtasks[4].rename, d.subtasks[4].adapters = {"given": "flipped", "square": "cell"}, "flipped(R,C,B,A) :- clue(R,C,A,B)."  # UNSAT
    fix = '<wiring id="S5">\n__apply_template__("tiger/S5", (given, clue), (square, cell)).\n</wiring>'
    llm = ChatLLM([{"role": "assistant", "content": "", "calls": [("rewire", fix)]}, "OK"])
    result = compose(lambda s, u: "OK", d, "problem", 2, llm=llm)
    reply = next(m["content"] for m in llm.sent[1][0] if m["role"] == "tool")
    assert "S5: wiring changed" in reply and "expected output matched: True" in reply
    assert result["errors"] == [] and len(llm.sent) == 2  # it saw the new run in its turn: OK, no round more


def test_with_writer_think_plan_a_writer_reasons_only_before_a_tool_result(monkeypatch):
    from core.conversation import talk

    class Thinking(ChatLLM):
        def chat(self, messages, tools, think=None):
            self.thinks.append(think)
            return super().chat(messages, tools, think)
    for mode, latest, expected in (("plan", True, [None, "false"]), ("all", True, [None, None]), ("plan", False, [None, None])):
        monkeypatch.setenv("WRITER_THINK", mode)
        llm = Thinking([{"role": "assistant", "content": "", "calls": [("run_code", "a.")]}, "<how>a fact</how>\n```asp\na.\n```"])
        llm.thinks = []
        talk(llm, "system", "the subtask", [], {"run_code": ("run it", lambda code: "passed")}, [], mcp=False, latest=latest)
        assert llm.thinks == expected, mode


def test_the_composer_gives_its_verdict_when_it_ran_out_of_tool_calls():
    d = pieces_of(GOOD)
    llm = ChatLLM(["Let me trace why:", "OK"])  # no verdict: asked for it in the same conversation
    result = compose(lambda s, u: "OK", d, "problem", 2, llm=llm)
    last = llm.sent[1][0]
    assert result["errors"] == [] and last[-1]["content"] == LAST_CHECK and last[-2]["content"] == "Let me trace why:"
    exchange = next(e for e in result["exchanges"] if e["system"].startswith("You validate"))
    assert "verdict asked again" in exchange["answer"] and exchange["result"] == ["composer: OK"]


def test_a_failed_composition_asks_the_decomposer_again_with_its_errors(monkeypatch):
    import core.pipeline as pipeline
    outcomes = [["on the example the program is UNKNOWN"], []]  # round 1 fails, round 2 passes
    def composer_step(problem, decomposition, attempts, opts):
        errors = outcomes.pop(0)
        opts["outputs"]["composer.txt"] = "x"
        return {"errors": errors, "left_out": [], "exchanges": [], "program": "", "folded": "",
                "report": {"status": "SAT", "match": not errors, "answers": []}}
    monkeypatch.setattr(pipeline, "writers_step", lambda d, t, opts: [setattr(s, "code", "x") for s in d.subtasks])  # every subtask passes
    monkeypatch.setattr(pipeline, "composer_step", composer_step)
    llm = FakeLLM([])
    result = solve(PROBLEM, llm, decomposer_reviews=0)
    again = [m for m in llm.messages if "Your decomposition was implemented" in m]
    assert result["rounds"] == 2 and result["outcome"] == "VERIFIED" and len(again) == 1
    # the same conversation: its earlier turns (the problem, its decomposition) come before the errors, not a summary
    assert "on the example the program is UNKNOWN" in again[0] and again[0].index("assign a pair to every cell") < again[0].index("Your decomposition was implemented")
    assert "A decomposition of it was written" not in again[0]
    assert result["failed_rounds"] == [["on the example the program is UNKNOWN"]] and "round1/composer.txt" in result["outputs"]


def test_only_the_failing_subtask_is_decomposed_again_as_a_problem_of_its_own(monkeypatch):
    import core.pipeline as pipeline
    split = """<output>square/4</output>
<subtask>{"goal": "the numbers", "description": "num(1..N)", "in": "k/1", "visible": "c/1", "rename": {"k": "n", "c": "clue"}}</subtask>
<subtask>{"goal": "one pair per cell", "description": "a pair of numbers in every cell", "in": "c/1", "visible": "sq/4", "rename": {"c": "clue", "sq": "square"}}</subtask>"""
    answers, sent, written = [DECOMPOSITION, split], [], []
    def ask(system, user, **_):
        sent.append(user)
        return answers.pop(0)
    def writers_step(decomposition, templates, opts):
        mine = [s for s in decomposition.subtasks if not s.reuse and s.id not in opts["kept"]]
        written.append([s.id for s in mine])
        for s in mine:
            s.code = f"code of {s.id}"
    outcomes = [{"S1": ["S1: on the largest instance it grounds too much"]}, {}]  # round 1: S1 fails; round 2 passes
    def composer_step(problem, decomposition, attempts, opts):
        by_subtask = outcomes.pop(0)
        opts["outputs"]["composer.txt"] = "x"
        return {"errors": [line for lines in by_subtask.values() for line in lines], "left_out": [], "exchanges": [], "program": "",
                "folded": "", "by_subtask": by_subtask, "report": {"status": "SAT", "match": not by_subtask, "answers": []}}
    monkeypatch.setattr(pipeline, "designer_step", lambda d, t, opts: None)
    monkeypatch.setattr(pipeline, "writers_step", writers_step)
    monkeypatch.setattr(pipeline, "composer_step", composer_step)
    result = solve(PROBLEM, ask, decomposer_reviews=0)
    assert result["rounds"] == 2 and result["outcome"] == "VERIFIED"
    # S1 alone, as a problem of its own: its goal, its in as facts, its visible as output, why it failed; not the whole problem
    assert "assign a pair to every cell" in sent[1] and "Input, given as facts: n/1." in sent[1] and "Output, the predicates to define: square/4." in sent[1]
    assert "it grounds too much" in sent[1] and "respect the clues" not in sent[1] and "Your decomposition was implemented" not in sent[1]
    subtasks = result["decomposition"]["subtasks"]
    assert [s["id"] for s in subtasks] == ["S6", "S7", "S2", "S3", "S4", "S5"]
    # its new subtasks on its interface (n -> size, square -> cell); clue, used by the rest, becomes clue_s1 between them
    assert subtasks[0]["rename"] == {"k": "size", "c": "clue_s1"} and subtasks[1]["rename"] == {"c": "clue_s1", "sq": "cell"}
    assert written == [["S1", "S2", "S3", "S4", "S5"], ["S6", "S7"]]  # the others kept with their code, not written again
    assert subtasks[2]["code"] == "code of S2"


def test_a_writer_learns_when_its_code_grounds_too_much_on_the_largest_instance():
    from core.agent import take
    from core.decomposer import Decomposition
    from core.pipeline import size_check
    sub = Subtask("S1", "triples", inputs=["n/1"], outputs=["t/3"], rename={"n": "num"})
    d = Decomposition([sub], ["t/3"], examples=[("num(1..3).", ""), ("num(1..3000).", "")])
    take(sub, "t(X,Y,Z) :- n(X), n(Y), n(Z).", None)
    said = size_check(d)(sub)
    assert "more than 30 s" in said and "t: " in said
    take(sub, "t(X,X,X) :- n(X).", None)
    assert size_check(d)(sub) == ""


def test_a_run_whose_solving_is_stopped_gets_the_statistics_of_clingo(monkeypatch):
    from core.validate import check_program
    monkeypatch.setattr("core.validate.SOLVE_EXAMPLE", 3)
    pigeons = "1 { in(P,H) : hole(H) } 1 :- pigeon(P). :- in(P,H), in(Q,H), P < Q."  # 14 pigeons, 13 holes: hard to prove UNSAT
    errors, report = check_program(pigeons, "pigeon(1..14). hole(1..13).", "", ["in/2"])
    assert report["status"] == "UNKNOWN" and errors[-1].startswith("on the example the solving takes more than 3 s") and "conflicts" in errors[-1]
    assert "conflicts" in report["slow"]
    from core.asp import run
    result = run("{p(1..5)}. :- not p(1).", 1)
    assert result["stats"].startswith("ground program: ") and "conflicts" in result["stats"]


def test_a_subtask_that_grounds_too_much_is_written_again_for_the_problem_only():
    """The size check says the neutral code grounds too much: the template is set aside, the subtask goes on the
    problem's predicates and its writer, in a new conversation, writes code for this problem only."""
    from core import agent
    subtask = Subtask(id="S1", goal="reach from edges", inputs=["edge/2"], outputs=["reach/1"], rename={"edge": "link", "reach": "visited"},
                      tests=[{"case": "", "facts": "edge(1,2).", "contains": ["reach(1)"]}])
    sent = []

    def ask(system, text):
        sent.append(text)
        return "```asp\nvisited(X) :- link(X,_).\n```" if "for this problem only" in text else "```asp\nreach(X) :- edge(X,_).\n```"

    big = "on the largest instance of the problem, the program ... grounds for more than 30 s and is stopped: in 10 s clingo made reach: 900000"
    size = lambda s: "" if s.specific else big
    agent.solve(subtask, None, ask, 3, size=size, specific=lambda s, why: agent.made_specific(s, "PROBLEM TEXT", why))
    assert subtask.ok and subtask.specific and subtask.source == "specific"
    assert subtask.inputs == ["link/2"] and subtask.outputs == ["visited/1"] and subtask.rename == {}
    assert subtask.tests == [{"case": "", "facts": "link(1,2).", "contains": ["visited(1)"]}]
    assert "visited(X) :- link(X,_)." in subtask.code and len(sent) == 2
    assert "PROBLEM TEXT" in sent[1] and "reach(X) :- edge(X,_)." not in sent[1] and "visited(X) :- link(X,_)." in sent[1]


def test_a_fix_for_grounding_on_an_example_makes_the_subtask_specific_and_gives_it_back_when_it_fails():
    from core import agent
    subtask = Subtask(id="S2", goal="g", inputs=["edge/2"], outputs=["reach/1"], rename={"reach": "visited"}, code="reach(X) :- edge(X,_).",
                      applied="reach(X) :- edge(X,_).", tests=[{"case": "", "facts": "edge(1,2).", "contains": ["reach(1)"]}])
    problems = ["on an example of the problem the grounding takes more than 30 s and is stopped (the instances are large): ..."]
    broken = lambda system, text: "```asp\nvisited(X) :- edge(X,_)\n```"  # no period: it fails the checks
    result = agent.fix(subtask, problems, broken, 2, None, None, False, [], None, lambda s, why: agent.made_specific(s, "P", why))
    assert "failed the checks" in result
    assert subtask.rename == {"reach": "visited"} and subtask.outputs == ["reach/1"] and not subtask.specific  # given back


def test_a_search_too_slow_on_an_example_goes_to_the_writer_that_guesses_with_one_more_round():
    """The run on an example is stopped in the solving: the line goes to the subtask with the choice rule, even at
    the last round of the composer (one more round), and its writer gets the marker that makes it specific."""
    from core import agent
    from core.composer import guesses, too_slow
    assert guesses("{ p(X) } :- q(X).") and guesses("a ; b.") and not guesses("p(X) :- q(X). :- p(1).")
    d = pieces_of(GOOD)
    choosers = [s.id for s in d.subtasks if guesses(s.made or s.code)]
    lines = too_slow(d, "ground program: 9 rules; search: 3312690 choices", {})
    assert choosers and list(lines) == choosers and agent.grounds_too_much(lines[choosers[0]])
    assert too_slow(d, "", {}) == {}
    import core.composer as composer
    real = composer.check
    composer.check = lambda dec, program: (["on the example the solving takes more than 120 s and is stopped"],
                                           real(dec, program)[1] | {"slow": "ground program: 9 rules"})
    try:
        asked = []
        result = compose(lambda s, u: "WRONG: the program times out", d, "problem", 0, lambda s, problems: asked.append((s.id, problems)) or f"{s.id}: fixed")
    finally:
        composer.check = real
    assert [i for i, _ in asked] == choosers and "the solving takes more than" in asked[0][1][-1]
    assert result["errors"]  # still slow after the extra round: the run fails


def test_an_empty_final_answer_of_a_writer_is_asked_again_without_reasoning():
    import asyncio
    from core.conversation import EMPTY, turns

    class Quiet:
        tokens, seen = 0, []

        def chat(self, messages, tools, think=None):
            self.seen.append(think)
            return {"role": "assistant", "content": "```asp\np.\n```" if think == "false" else "", "thinking": "p."}

        def tool_calls(self, message):
            return []

    llm, messages = Quiet(), [{"role": "user", "content": "write"}]
    assert asyncio.run(turns(llm, None, messages, [])) == "```asp\np.\n```"
    assert llm.seen == [None, "false"] and messages[-2]["content"] == EMPTY


def test_the_reasoning_of_earlier_turns_is_not_sent_again():
    from core.llm import without_old_reasoning
    messages = [{"role": "user", "content": "write"}, {"role": "assistant", "content": "", "thinking": "long 1", "tool_calls": [1]},
                {"role": "tool", "content": "ok"}, {"role": "assistant", "content": "", "thinking": "long 2", "tool_calls": [2]},
                {"role": "tool", "content": "ok"}]
    sent = without_old_reasoning(messages)
    assert "thinking" not in sent[1] and sent[3]["thinking"] == "long 2" and sent[1]["tool_calls"] == [1]
    assert messages[1]["thinking"] == "long 1"  # the conversation itself is unchanged


def test_a_long_writer_conversation_starts_again_with_the_task_and_the_code():
    from core import agent
    subtask = Subtask(id="S1", goal="g", inputs=[], outputs=["p/0"], code="p.", applied="p.")
    history = [{"role": "user", "content": "THE TASK"}, {"role": "assistant", "content": "x" * (agent.HISTORY + 1)}]
    text = agent.shortened(subtask, history, "fix it")
    assert history == [] and text.startswith("THE TASK") and "p." in text and text.endswith("fix it")
    assert agent.shortened(subtask, [{"role": "user", "content": "short"}], "fix it") == "fix it"


# ---------------------------------------------------------------- tests of the subtasks (VERSION 41)


def test_the_decomposer_writes_no_tests():
    from core.decomposer import system_prompt
    from core.pipeline import library
    for text in (system_prompt(), system_prompt(library("templates"))):
        assert '"test"' not in text and "Write no tests" in text


def test_the_dumbo_asp_tests_of_the_library_pass_on_their_templates():
    from core.pipeline import library
    from core.validate import run_test
    tested = [t for t in library("templates") if t.tests]
    assert len(tested) == 30 and all(test["template"] == t.name for t in tested for test in t.tests)
    assert sum(len(t.tests) for t in tested) == 46
    for t in tested:
        sub = Subtask("S1", t.name, inputs=t.inputs, outputs=t.outputs, code=t.code, applied=f'__apply_template__("@dumbo/{t.name}").', tests=t.tests)
        assert run_test(sub) == "", t.name


def test_a_dumbo_asp_test_is_read_on_the_predicates_of_its_template():
    from core.pipeline import library
    closure = next(t for t in library("templates") if t.name == "transitive closure")
    # dumbo-asp: link(a,b). link(b,a). (relation, link), (closure, link): the model is link(a,b) link(b,a) link(a,a) link(b,b)
    assert closure.tests[0]["facts"] == "relation(a,b). relation(b,a)."
    assert sorted(closure.tests[0]["exactly"]) == ["closure(a,a)", "closure(a,b)", "closure(b,a)", "closure(b,b)"]
    tree = next(t for t in library("templates") if t.name == "spanning tree of undirected graph")
    assert "node(3)." in tree.tests[0]["facts"] and "link(3,2)." in tree.tests[0]["facts"]  # collect arguments, symmetric closure applied


def test_a_template_test_runs_renamed_as_the_writer_applied_the_template():
    from core.pipeline import library
    from core.validate import run_test, runnable_tests
    closure = next(t for t in library("templates") if t.name == "transitive closure")
    sub = Subtask("S1", "reach", inputs=["link/2"], outputs=["path/2"], tests=closure.tests,
                  applied='__apply_template__("@dumbo/transitive closure", (relation, link), (closure, path)).',
                  code="path(X,Y) :- link(X,Y).\npath(X,Z) :- path(X,Y), link(Y,Z).")
    tests, notes = runnable_tests(sub)
    assert tests[0]["facts"].split() == ["link(a,b).", "link(b,a)."] and "path(a,a)" in tests[0]["exactly"] and not notes
    assert run_test(sub) == ""
    sub.code = "path(X,Y) :- link(X,Y)."
    assert "the test fails" in run_test(sub)
    sub.applied = '__link(X,Y) :- road(X,Y,_).\n__apply_template__("@dumbo/transitive closure", (relation, __link), (closure, path)).'
    tests, notes = runnable_tests(sub)
    assert tests == [] and "an adapter connects it" in notes[0] and run_test(sub) == ""


def test_the_kinds_of_test():
    from core.validate import read_test, run_test
    guess = Subtask("S1", "choose one item, the cheapest", inputs=["item/2"], outputs=["chosen/1"],
                    code="1 { chosen(I) : item(I,_) } 1.\n#minimize { C,I : chosen(I), item(I,C) }.")
    check = lambda **t: run_test(replace(guess, tests=[read_test({"facts": "item(a,3). item(b,1). item(c,1).", **t})]))
    assert check(answers=["chosen(b)", "chosen(c)"]) == ""  # every optimal answer set, enumerated
    assert "unexpected 1 answer set: {chosen(c)}" in check(answers=["chosen(b)"])
    assert "lacks 1 answer set: {chosen(a)}" in check(answers=["chosen(a)", "chosen(b)", "chosen(c)"])
    assert "it has an answer set" not in check(answers=[]) and "unexpected 2 answer sets" in check(answers=[])
    assert check(count={"chosen": 1}) == "" and "lacks chosen(b)" in check(contains="chosen(b)")
    assert "it has an answer set" in check(unsat=True) and check() == ""
    assert "an answer set has" in check(exactly="chosen(a)")


def test_the_template_designer_writes_tests_and_is_asked_again_for_the_wrong_ones():
    from core import template_designer
    from core.validate import run_test
    sub = Subtask("S1", "reach from start", inputs=["edge/2", "start/1"], outputs=["reach/1"])
    answers = ['<tests>[{"case": "a chain", "facts": "edge(1,2). start(1).", "contains": "reach(2)"},'
               ' {"facts": "road(1,2).", "answers": ["reach(1)"]}]</tests>',
               '<tests>[{"case": "a chain", "facts": "edge(1,2). start(1).", "answers": ["reach(1) reach(2)"]},'
               ' {"case": "no start", "facts": "edge(1,2).", "answers": [""]}]</tests>']
    sent = []
    tests = template_designer.design(lambda s, u: sent.append(u) or answers.pop(0), sub)
    assert "road/2, which is not an In" in sent[1] and "ALL its answer sets" in sent[1]
    assert len(tests) == 2 and tests[0]["answers"] == [["reach(1)", "reach(2)"]] and tests[1]["answers"] == [[]]
    reach = replace(sub, code="reach(X) :- start(X).\nreach(Y) :- reach(X), edge(X,Y).", tests=tests)
    assert run_test(reach) == "" and "unexpected 1 answer set: {reach(1)}" in run_test(replace(reach, code="reach(X) :- edge(X,_)."))
    assert len(sub.exchanges) == 2 and sub.exchanges[-1]["result"] == ["template designer: 2 tests"]


def test_a_test_whose_facts_repeat_an_atom_is_refused():
    # val(3). val(3). is one fact: a total of 6 can never be reached (a writer reasoned 90k tokens on it)
    from core.template_designer import read_answer
    sub = Subtask("S1", "sum the values", inputs=["val/1"], outputs=["total/1"])
    tests, issues = read_answer('<tests>[{"case": "same value twice", "facts": "val(3). val(3).", "answers": ["total(6)"]},'
                                ' {"case": "a range", "facts": "val(1..3).", "answers": ["total(6)"]}]</tests>', sub)
    assert [t["case"] for t in tests] == ["a range"]
    assert len(issues) == 1 and "val(3) more than once" in issues[0]


def test_one_template_gives_its_tests_the_template_designer_tests_the_others():
    from core.pipeline import designer_step, library
    d = parse(DECOMPOSITION)
    latin = next(t for t in library("templates") if t.name == "Latin Square")
    designed = '<tests>[{"facts": "", "answers": []}]</tests>'
    opts = {"ask": lambda s, u: designed, "outputs": {}, "notify": lambda *args: None}
    closure = next(t for t in library("templates") if t.name == "transitive closure")
    designer_step(d, {"S1": [latin], "S2": [latin, closure]}, opts)  # S2 combines two; S3-S5 written from nothing
    assert d.subtasks[0].tests == latin.tests
    assert all(s.tests == [{"case": "", "facts": "", "answers": []}] for s in d.subtasks[1:])
    assert "dumbo-asp tests of the template" in opts["outputs"]["template_designer.txt"]


def test_a_run_going_on_writes_its_decomposition_in_live_json_and_save_removes_it(tmp_path):
    import json
    from core.pipeline import save, snapshot
    d = parse(DECOMPOSITION)
    snapshot({"live": tmp_path, "decomposition": d})
    live = json.loads((tmp_path / "live.json").read_text())
    assert live["outcome"] == "RUNNING" and [s["id"] for s in live["decomposition"]["subtasks"]] == ["S1", "S2", "S3", "S4", "S5"]
    save({"outputs": {}, "outcome": "FAILED"}, tmp_path)
    assert not (tmp_path / "live.json").exists() and (tmp_path / "result.json").exists()


def test_the_tests_of_a_template_made_by_tigerasp_are_kept_with_it():
    import yaml
    from core.pipeline import tests_yaml
    from core.validate import read_test
    sub = Subtask("S2", "g", inputs=["edge/2"], outputs=["reach/1"], code="reach(X) :- edge(X,_).",
                  tests=[read_test({"case": "c", "facts": "edge(1,2). edge(2,3).", "answers": ["reach(1) reach(2)", ""]})])
    entries = yaml.safe_load(tests_yaml(sub))
    assert entries[0]["template"] == "tiger/S2" and entries[0]["answers"] == ["reach(1) reach(2)", ""]
    assert read_test(entries[0])["answers"] == sub.tests[0]["answers"]


# ---------------------------------------------------------------- one prompt folder per role, the writer's how, several templates (VERSION 44)


def test_each_role_has_one_prompt_folder_with_one_file_per_part():
    from core.llm import PROMPTS, prompt
    assert sorted(p.name for p in PROMPTS.iterdir() if p.is_dir() and not p.is_symlink()) == ["composer", "decomposer", "decomposer_checker",
                                                                                                "template_designer", "writer"]
    assert all((d / "system.md").exists() for d in PROMPTS.iterdir() if d.is_dir())
    own, applying = prompt("writer", own=True), prompt("writer", templates=True, run=True)
    assert "Every other predicate is a helper" in own and "__apply_template__" not in own and "run_code" not in own and "clingo syntax" in own
    assert "__apply_template__" in applying and "run_code" in applying and "Every other predicate is a helper" not in applying
    for role in ("decomposer", "writer"):  # never __ but in the syntax of dumbo-asp: it could confuse the model
        text = prompt(role, own=True, templates=True, run=True, mcp=True)
        assert "__" not in text.replace("__apply_template__", "").replace("__template__", "").replace("__end__", ""), role
    assert "=== " not in own + applying and "{" + "run}" not in own and "<how>" in own
    again = prompt("decomposer", "again", errors="- S2: too slow")
    assert "- S2: too slow" in again and "{" not in again and "Rethink the subtasks named above" in again
    assert "search_templates" in prompt("decomposer", templates=True) and "search_templates" not in prompt("decomposer")
    assert "run_clingo" in prompt("composer", tools=True) and "run_clingo" not in prompt("composer")


def test_the_decomposer_names_several_templates_and_writes_no_how():
    d = parse('<output>p/1</output><subtask>{"goal": "g", "in": "q/1", "visible": "p/1", '
              '"templates": ["@dumbo/Sudoku", "symmetric closure"]}</subtask><subtask>{"goal": "h", "in": "p/1", "out": "", "template": "Sudoku"}</subtask>')
    assert d.subtasks[0].templates == ["Sudoku", "symmetric closure"] and d.subtasks[1].templates == ["Sudoku"]
    assert d.subtasks[0].how == "" and "how" not in render(d)


def test_the_writer_says_how_its_code_works_and_it_is_saved():
    from core import agent
    sub = Subtask("S1", "rows", "each value once per row", inputs=["assign/3"])
    answer = "<how>\nOne constraint on two cells of a row.\n</how>\n```asp\n:- assign(R,C1,V), assign(R,C2,V), C1 < C2.\n```"
    agent.solve(sub, [], lambda system, user: answer, 1)
    assert sub.ok and sub.how == "One constraint on two cells of a row." and "how" not in sub.code
    assert "| One constraint on two cells of a row." in agent_text(sub)


def test_a_subtask_applies_two_templates_connected_by_a_local_predicate():
    from core import agent
    closure = Template("symmetric closure", "symmetric closure", "closure(X,Y) :- relation(X,Y).\nclosure(X,Y) :- relation(Y,X).")
    reach = Template("transitive closure", "transitive closure", "closure(X,Y) :- relation(X,Y).\nclosure(X,Z) :- closure(X,Y), relation(Y,Z).")
    sub = Subtask("S1", "connected both ways", inputs=["road/2"], outputs=["link/2"],
                  tests=[{"case": "", "facts": "road(1,2). road(2,3).", "answers": [["link(1,1)", "link(1,2)", "link(1,3)", "link(2,1)", "link(2,2)",
                                                                                     "link(2,3)", "link(3,1)", "link(3,2)", "link(3,3)"]]}])
    code = ('```asp\n__apply_template__("@dumbo/symmetric closure", (relation, road), (closure, both)).\n'
            '__apply_template__("@dumbo/transitive closure", (relation, both), (closure, link)).\nboth_seen(X) :- both(X,_).\n```')
    sent = []
    agent.solve(sub, [closure, reach], lambda s, u: sent.append((s, u)) or code, 1)
    assert sub.source == "template" and sub.ok and sub.test_result == "passed", (sub.errors, sub.test_result)
    from core.templater import make  # the helpers (both, both_seen), named plainly, become local in the template
    sub.templates = ["symmetric closure", "transitive closure"]
    assert make(sub) == [] and "(closure, __both)" in sub.made and "(relation, __both)" in sub.made
    assert "__both_seen(X) :- __both(X,_)." in sub.made and "(relation,road)" in sub.made and "(closure,link)" in sub.made
    assert '"@dumbo/symmetric closure"' in sent[0][1] and '"@dumbo/transitive closure"' in sent[0][1]
    assert "unknown template" in agent.apply_template('__apply_template__("@dumbo/Sudoku", (clue, road)).', [closure, reach])[1][0]


# ---------------------------------------------------------------- the decomposer searches the templates (template_search)


def test_the_search_returns_the_templates_closest_to_the_keywords(monkeypatch):
    from core.llm import LLM
    from core.pipeline import library
    from core.template_search import Search
    found = library("templates")
    words = ["graph", "latin", "closure"]  # a fake embedder: one dimension per word
    embed = lambda self, texts: __import__("numpy").array([[t.lower().count(w) + 0.01 for w in words] for t in texts])
    monkeypatch.setattr(Search, "embed", embed)
    search = Search(found, LLM(base_url="http://nowhere"))
    search.model = "fake"
    latin = search("latin square").splitlines()
    assert len(latin) == 8 and "Latin" in latin[0] and latin[0].startswith('- "') and "Reads " in latin[0]
    assert "closure" in search("closure of a relation").splitlines()[0]
    assert search(" ").startswith("give some keywords")


def test_the_search_writes_before_the_text_what_its_embedder_wants():
    from core.llm import LLM
    from core.template_search import EMBED_MODEL, INSTRUCTION, Search
    search = Search([], LLM(base_url="http://nowhere"))
    assert search.model == EMBED_MODEL == "qwen3-embedding:8b"
    assert search.prefixed("latin square", "search_query") == INSTRUCTION + "latin square"
    assert search.prefixed("- \"Latin Square\": ...", "search_document") == "- \"Latin Square\": ..."
    search.model = "nomic-embed-text:v1.5"
    assert search.prefixed("latin square", "search_query") == "search_query: latin square"


def test_the_decomposer_finds_templates_with_the_tool_and_names_them(monkeypatch):
    from core.decomposer import decompose, system_prompt
    from core.pipeline import library

    class ToolLLM:  # first a search, then the decomposition naming a template the search showed
        model, temperature, seed, tokens, calls, base_url = "fake", 0.0, 0, 0, 0, "http://nowhere"
        def _headers(self):
            return {}
        def __init__(self):
            self.sent = []
        def chat(self, messages, tools, think=None):
            self.sent.append((messages, tools))
            if len(self.sent) == 1:
                return {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "search_templates", "arguments": {"keywords": "latin square"}}}]}
            return {"role": "assistant", "content": DECOMPOSITION.replace('"in": "n/1"', '"templates": ["Latin Square"], "in": "n/1"')}
        def tool_calls(self, message):
            return [("", c["function"]["name"], c["function"]["arguments"]) for c in message.get("tool_calls") or []]
        def tool_reply(self, call_id, name, text):
            return {"role": "tool", "content": text, "tool_name": name}

    llm, found = ToolLLM(), library("templates")
    from core import template_search
    monkeypatch.setattr(template_search.Search, "__call__", lambda self, keywords: '- "Latin Square": a latin square.')
    d = decompose(lambda system, user: "unused", "problem", system=system_prompt(found), reviews=0, tools=llm, templates=found)
    messages, tools = llm.sent[0]
    assert [t["function"]["name"] for t in tools] == ["search_templates"] and "keywords" in str(tools[0])
    assert "Templates:" not in messages[0]["content"] and "search_templates" in messages[0]["content"]
    assert [m["content"] for m in messages if m["role"] == "tool"] == ['- "Latin Square": a latin square.']  # given back
    assert d.subtasks[0].templates == ["Latin Square"] and "search_templates" in d.exchanges[0]["answer"]



def test_the_checker_gets_the_problems_left_and_a_better_correction_replaces_the_decomposition():
    from core.decomposer import decompose
    bad = DECOMPOSITION.replace('"rename": {"n": "size", "square": "cell"}}', '"rename": {"n": "size", "square": "cell"}, "adapters": "size(B) :- 1 <= B."}', 1)
    assert bad != DECOMPOSITION
    ask, sent = checker_llm([bad, bad], [DECOMPOSITION, "OK"])  # the retry does not fix it; the checker's correction does
    d = decompose(ask, "the problem", retries=1, reviews=3)
    whole = [u for s, u in sent if "Now check the whole" in u][0]
    assert "cannot be used as it is" in whole and "do not run in clingo" in whole
    assert d.reviews == ["corrected", "OK"] and not d.subtasks[0].adapters
    ask, sent = checker_llm([bad, bad], ["OK"])
    assert decompose(ask, "the problem", retries=1, reviews=3).reviews[0].startswith("OK (but it still has these problems")


def test_a_subtask_measured_too_big_twice_is_kept_and_goes_back_to_the_decomposer():
    """The same code is measured once; after TOO_BIG_TRIES codes measured too big the writer stops with its code,
    and the composer does not send the measurement back to it again (stuck: the decomposer rethinks it)."""
    from core import agent
    subtask = Subtask(id="S1", goal="reach", inputs=["edge/2"], outputs=["reach/1"], rename={"reach": "visited"},
                      tests=[{"case": "", "facts": "edge(1,2).", "contains": ["reach(1)"]}])
    sent, measured = [], []
    ask = lambda system, text: sent.append(text) or ("```asp\nvisited(X) :- edge(X,_).\n```" if "for this problem only" in text
                                                     else "```asp\nreach(X) :- edge(X,_).\n```")
    big = "on the largest instance of the problem, the program ... grounds for more than 30 s and is stopped: in 10 s clingo made reach: 900000"
    size = lambda s: measured.append(s.code) or big
    agent.solve(subtask, None, ask, 3, size=size, specific=lambda s, why: agent.made_specific(s, "P", why))
    assert subtask.stuck and subtask.too_big == 2 and len(sent) == 2 and len(measured) == len(set(measured)) == 2
    assert subtask.ok and agent.grounds_too_much(subtask.test_result)
    import core.composer as composer
    d = pieces_of(GOOD)
    first = d.subtasks[0]
    first.too_big = 1
    real_check, real_big = composer.check, composer.too_big
    composer.check = lambda dec, program: (["grounding over 30 s"], real_check(dec, program)[1])
    composer.too_big = lambda dec, counts: {first.id: "on an example of the problem the grounding takes more than 30 s: ..."}
    try:
        asked = []
        result = compose(lambda s, u: "OK", d, "problem", 2, lambda s, problems: asked.append(s.id) or "fixed")
    finally:
        composer.check, composer.too_big = real_check, real_big
    assert asked == [] and first.stuck and result["by_subtask"][first.id] and result["errors"]


def test_writers_work_two_at_a_time_each_after_the_subtasks_it_reads_from():
    import threading
    import time
    from core.decomposer import Decomposition
    from core.pipeline import WRITERS, in_parallel, needs, upstream
    d = Decomposition([Subtask("S1", "a", inputs=["e/2"], outputs=["r/1"]),
                       Subtask("S2", "b", inputs=["r/1"], outputs=["t/1"], rename={"r": "r"}),
                       Subtask("S3", "c", inputs=["e/2"], outputs=["u/1"]),
                       Subtask("S4", "d", inputs=["x/1"], outputs=["v/1"], adapters="x(A) :- t(A), u(A).")])
    assert needs(d) == {"S1": set(), "S2": {"S1"}, "S3": set(), "S4": {"S2", "S3"}}
    assert upstream(d)["S4"] == {"S1", "S2", "S3"} and upstream(d)["S2"] == {"S1"}
    events, at_work, most, guard = [], [0], [0], threading.Lock()
    threading.current_thread().name, name = "p#1/template", threading.current_thread().name

    def work(s):
        with guard:
            at_work[0] += 1
            most[0] = max(most[0], at_work[0])
            events.append(("start", s.id, threading.current_thread().name))
        time.sleep(0.2)
        with guard:
            at_work[0] -= 1
            events.append(("end", s.id, threading.current_thread().name))
    try:
        in_parallel(d.subtasks, upstream(d), work)
    finally:
        threading.current_thread().name = name
    order = [(kind, i) for kind, i, _ in events]
    assert most[0] == WRITERS == 2 and {n for *_, n in events} == {"p#1/template"}
    assert order.index(("start", "S2")) > order.index(("end", "S1"))
    assert order.index(("start", "S4")) > max(order.index(("end", "S2")), order.index(("end", "S3")))
    from core import progress
    assert progress._lane.get() == ""  # the lane of this thread is left as it was: the next run gets its own


def test_a_call_is_sent_again_when_the_server_fails(monkeypatch):
    """The server lost the connection or answered 502 (laia-1 went down): the call is sent again; a call refused for
    its own sake (400) is not."""
    import httpx
    import core.llm as llm_module
    from core.llm import LLM
    monkeypatch.setattr(llm_module.time, "sleep", lambda s: None)
    llm = LLM(base_url="http://nowhere", provider="ollama")
    failures = [httpx.RemoteProtocolError("peer closed connection"), RuntimeError("the LLM server answered: EOF")]
    def stream(url, body):
        if failures:
            raise failures.pop(0)
        return {"message": {"role": "assistant", "content": "ok"}}
    monkeypatch.setattr(llm, "_stream", stream)
    assert llm._send("http://nowhere/api/chat", {})["message"]["content"] == "ok" and not failures
    refused = httpx.HTTPStatusError("bad", request=httpx.Request("POST", "http://x"), response=httpx.Response(400))
    monkeypatch.setattr(llm, "_stream", lambda url, body: (_ for _ in ()).throw(refused))
    try:
        llm._send("http://nowhere/api/chat", {})
        assert False, "a 400 must not be asked again"
    except httpx.HTTPStatusError:
        pass


def test_a_role_keeps_its_first_message_and_its_last_turn(monkeypatch):
    """v51: before a new turn the conversation keeps the task (its first message) and the last turn only."""
    from core.conversation import converse, kept
    turns = [{"role": "user", "content": f"m{k}"} if k % 2 == 0 else {"role": "assistant", "content": f"a{k}"} for k in range(6)]
    assert [m["content"] for m in kept(turns)] == ["m0", "m4", "a5"]
    monkeypatch.setenv("CONVERSATION", "all")
    assert kept(turns) == turns
    monkeypatch.delenv("CONVERSATION")
    sent, history = [], []
    for k in range(4):
        converse(lambda system, user: sent.append(user) or f"answer {k}", None, "system", history, f"message {k}")
    assert "message 0" in sent[3] and "message 2" in sent[3] and "message 1" not in sent[3]  # the task and the last turn


def test_a_writer_keeps_its_subtask_and_its_last_code_only():
    """v52: inside a turn only the last run_code and its result stay; between turns the writer keeps its subtask, the
    last message it got and its last answer, without the tool calls."""
    from core.conversation import latest_call, written
    call = lambda k: {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "run_code", "arguments": {"code": f"c{k}"}}}]}
    reply = lambda k: {"role": "tool", "content": f"r{k}"}
    turn = [{"role": "user", "content": "task"}, call(1), reply(1), call(2), reply(2), call(3), reply(3)]
    latest_call(turn, 1)
    assert turn == [{"role": "user", "content": "task"}, call(3), reply(3)]
    history = turn + [{"role": "assistant", "content": "answer 1"}, {"role": "user", "content": "the checks found"},
                      call(4), reply(4), {"role": "assistant", "content": "answer 2"}]
    assert [m["content"] for m in written(history)] == ["task", "the checks found", "answer 2"]
    assert [m["content"] for m in written(turn + [{"role": "assistant", "content": "answer 1"}])] == ["task", "answer 1"]
