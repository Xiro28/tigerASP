from pathlib import Path

from bench import load_problems, score, summary


def test_reference_is_correct_and_a_broken_program_is_not():
    problems = load_problems()
    assert set(problems) >= {"latin_diagonal", "graeco_latin", "sudoku", "centered_door", "hot_pots", "reversible_ledger", "minizinc_derby"}
    sudoku = problems["sudoku"]
    assert all(s["correct"] for s in score(sudoku["reference"], sudoku).values())
    broken = sudoku["reference"].replace(":- assign(R1,C,V), assign(R2,C,V), R1 < R2.", "")
    assert not score(broken, sudoku)["i2_9x9"]["correct"]
    assert not any(s["correct"] for s in score("", sudoku).values())


def test_summary_table():
    run = lambda config, correct: {"problem": "sudoku", "config": config, "run": 1, "model": "m", "correct": correct, "total": 4,
                                   "hidden_correct": correct, "hidden_total": 4, "outcome": "wrong", "llm_calls": 3, "tokens": 10,
                                   "seconds": 1.0, "instances": {}, "encodings": 2, "attempts": 1, "portions": 1, "templates": 2}
    text = summary([run("agent", 4)], ["agent"], ["sudoku"])
    assert "| agent | 4/4 | **4/4** |" in text and "| agent, hidden only | 4/4 | **4/4** |" in text
    assert "| sudoku | 1 | wrong | 2 | 1 | 1 | 2 | 3 | 10 | 1 |" in text


def test_the_folder_of_a_run_holds_the_problem_and_the_seen_instances_only(tmp_path):
    import bench

    problem = load_problems()["hot_pots"]
    folder = bench.prepare_folder(problem, tmp_path / "run")
    assert sorted(f.name for f in folder.path.iterdir()) == ["instances", "problem.md"]
    names = sorted(f.name for f in (folder.path / "instances").iterdir())
    assert names == sorted(["example.lp", "example.expected"] + [f"{n}.lp" for n in problem["seen"]] + [f"{n}.expected" for n in problem["seen"]])
    assert folder.expected(problem["seen"][0]) == problem["expected"][problem["seen"][0]]
    checked = bench.prepare_folder(load_problems()["strawberry_vanilla"], tmp_path / "checked")
    assert (checked.path / ".checker").exists() and str(checked.expected("example")).startswith("any answer set")
    assert checked.expected("example")(checked.possible("example").replace(".", " ").split()) == ""


def test_the_answer_of_an_example_gives_away_no_hidden_instance():
    import re

    atoms = lambda file: sorted(re.findall(r"\w+\([^()]*\)", file.read_text()))
    for name, problem in load_problems().items():
        folder = problem["folder"] / "instances"
        if (folder / "example.expected").exists() or (folder / "example.possible").exists():
            same = [n for n in problem["instances"] if n not in problem["seen"] and atoms(folder / f"{n}.lp") == atoms(folder / "example.lp")]
            assert not same, name


def test_the_workers_share_the_items_and_each_has_its_server():
    import time

    from core.llm import LLM
    from support.workers import load

    path = Path(__file__).parent / "workers.json"
    path.write_text('{"strategy": "multi-problem", "workers": [{"url": "laia-3:0"}, {"url": "http://gpu1"}, {"url": "laia-1", "token": "$NO_SUCH_KEY"}]}')
    try:
        workers = load(path, LLM(model="m"))
    finally:
        path.unlink()
    assert workers.strategy == "multi-problem" and [w.base_url for w in workers.llms][:2] == ["http://127.0.0.1:11430", "http://gpu1"]
    assert workers.llms[2].base_url.startswith("https://laia-1") and workers.llms[2].model == "m"
    results = workers.map(list(range(9)), lambda item, llm: (time.sleep(0.01), item, llm.base_url)[1:])
    assert [r[0] for r in results] == list(range(9)) and len({r[1] for r in results}) > 1


def test_an_instance_with_its_official_solution_is_scored_on_it():
    problem = load_problems()["hot_pots"]
    assert set(problem["expected"]) == set(problem["instances"]) and not problem["reference"]
    assert not any(s["correct"] for s in score(":- 1 = 1.", problem).values())
    from bench import official
    assert official("move(1,d,4).\nmove(2,l,1).") == ("SAT", {frozenset({"move(1,d,4)", "move(2,l,1)"})})
    assert official("UNSAT") == ("UNSAT", set())


def test_the_derby_is_scored_on_the_entertainment_of_the_order():
    derby = load_problems()["minizinc_derby"]
    official = score(derby["expected"]["c1"], derby)["c1"]  # the official order, as a program
    assert official["correct"] and official["expected"] == "SAT 27"
    assert not score("position(I,I) :- score(I,1,_).", derby)["c1"]["correct"]  # the identity order: 16 points


def test_a_problem_with_many_solutions_is_scored_by_the_contest_checker():
    problem = load_problems()["strawberry_vanilla"]
    rows = ["1 0 0 1 1 0 0", "1 0 1 0 0 1 0", "1 0 1 0 1 0 1", "1 0 0 1 0 0 1", "0 1 1 0 1 0 0", "0 1 1 0 0 1 1", "0 0 0 1 0 1 1"]
    solution = " ".join(f"flavor({r},{c},{v})." for r, row in enumerate(rows, 1) for c, v in enumerate(row.split(), 1))
    example = {"example": problem["example"]}
    assert score(solution, problem | {"instances": example})["example"]["correct"]  # the example of the statement
    wrong = score(solution.replace("flavor(1,1,1)", "flavor(1,1,0)"), problem | {"instances": example})["example"]
    assert not wrong["correct"] and wrong["got"] == "SAT WRONG" and "block" in wrong["note"]
    missing = score(solution.replace("flavor(1,1,1).", ""), problem | {"instances": example})["example"]
    assert not missing["correct"] and "output format" in missing["note"]
    from bench import test_examples
    facts, judge = test_examples(problem["folder"])[0]  # the agent's runs are judged by the checker too
    assert str(judge) == "any answer set that the checker of the contest accepts"


def test_expected_atoms_are_the_only_answer_set_and_many_answers_come_with_a_judge(tmp_path):
    import bench
    from core.asp import run_limited
    from core.validate import example_errors

    def errors(code: str) -> tuple[list[str], bool]:
        report = {"match": None}
        found = example_errors(code, "p(1).", ["p/1"], run_limited(code, models=3), report, False)
        return found, report["match"]

    found, match = errors("p(1). { p(2) }.")  # answer sets {p(1)} and {p(1), p(2)}: the expected output is one of them
    assert match is False and "more than one answer set" in found[0] and "p(2)" in found[0]
    assert errors("p(1).") == ([], True)
    derby = bench.prepare_folder(load_problems()["minizinc_derby"], tmp_path / "derby")  # many optimal orders: a judge
    seen = load_problems()["minizinc_derby"]["seen"][0]
    judge = derby.expected(seen)
    assert isinstance(judge, bench.Judge) and not (derby.path / "instances" / f"{seen}.expected").exists()
    official = (Path(judge.folder) / "instances" / f"{seen}.expected").read_text().replace(".", " ").split()
    assert judge(official) == "" and "not one position per instance" in judge([])


def test_the_answer_set_the_checker_does_not_accept_is_shown():
    from core.asp import shorten
    from core.validate import example_errors

    judge = bench_judge("ball_sort", "example")
    known = (Path(judge.folder) / "instances" / "example.possible").read_text().replace(".", " ").split()
    told = lambda *answers: example_errors("", judge, [], {"status": "SAT", "answers": list(answers), "costs": []}, {}, False)
    assert told(known) == []
    empty = told(["step(1)"], known)  # the last one is right: the one that is not is said
    assert len(empty) == 1 and "it is empty, it has no atom of the output. The checker says: Wrong final state" in empty[0]
    cut = told(["step(1)"] + [a for a in known if not a.startswith("move(11,")])
    assert cut[1].startswith("that answer set: move(1,1,6) move(2,2,6)") and cut[1].endswith("move(10,2,5)")
    assert shorten([[], ["a", "b"]], 1) == "(empty: this answer set shows no atom)\na ..."


def bench_judge(problem: str, instance: str):
    from bench import Judge
    return Judge(str(load_problems()[problem]["folder"]), instance)
