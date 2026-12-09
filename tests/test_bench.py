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
                                   "seconds": 1.0, "instances": {}, "encodings": 2, "attempts": 1, "votes": 3, "decomposed": True, "templates": 2}
    text = summary([run("baseline", 1), run("agent", 4)], ["baseline", "agent"], ["sudoku"])
    assert "| baseline | 1/4 | **1/4** |" in text and "| agent | 4/4 | **4/4** |" in text and "| agent, hidden only | 4/4 | **4/4** |" in text
    assert "| sudoku | 1 | wrong | 2 | 1 | 3 | yes | 2 | 3 | 10 | 1 |" in text


def test_the_folder_of_a_run_holds_the_problem_and_the_seen_instances_only(tmp_path):
    import bench

    problem = load_problems()["hot_pots"]
    folder = bench.prepare_folder(problem, tmp_path / "run")
    assert sorted(f.name for f in folder.path.iterdir()) == ["instances", "problem.md"]
    names = sorted(f.name for f in (folder.path / "instances").iterdir())
    assert names == sorted(["example.lp"] + [f"{n}.lp" for n in problem["seen"]] + [f"{n}.expected" for n in problem["seen"]])
    assert folder.expected(problem["seen"][0]) == problem["expected"][problem["seen"][0]]
    checked = bench.prepare_folder(load_problems()["strawberry_vanilla"], tmp_path / "checked")
    assert (checked.path / ".checker").exists() and str(checked.expected("example")).startswith("any answer set")


def test_the_workers_share_the_items_and_each_has_its_server():
    import time

    from core.llm import LLM
    from support.workers import load

    path = Path(__file__).parent / "workers.json"
    path.write_text('{"strategy": "subtasks", "workers": [{"url": "laia-3:0"}, {"url": "http://gpu1"}, {"url": "laia-1", "token": "$NO_SUCH_KEY"}]}')
    try:
        workers = load(path, LLM(model="m"))
    finally:
        path.unlink()
    assert workers.strategy == "subtasks" and [w.base_url for w in workers.llms][:2] == ["http://127.0.0.1:11430", "http://gpu1"]
    assert workers.llms[2].base_url.startswith("https://laia-1") and workers.llms[2].model == "m"
    results = workers.map(list(range(9)), lambda item, llm: (time.sleep(0.01), item, llm.base_url)[1:])
    assert [r[0] for r in results] == list(range(9)) and len({r[1] for r in results}) > 1


def test_llm_answers_are_cached_by_model_temperature_seed_think_and_prompt(tmp_path, monkeypatch):
    from core.llm import LLM

    asked = []
    monkeypatch.setattr(LLM, "_ask", lambda self, system, user, think, schema=None: asked.append(user) or f"answer {len(asked)}")
    llm = LLM(model="m", cache=str(tmp_path / "llm.sqlite"))
    assert llm.ask("s", "u") == "answer 1" and llm.ask("s", "u") == "answer 1" and (llm.cached, len(asked)) == (1, 1)
    assert llm.ask("s", "other") == "answer 2"  # another prompt
    assert llm.ask("s", "u", think="true") == "answer 3"  # another reasoning setting
    assert LLM(model="m", cache=str(tmp_path / "llm.sqlite"), seed=2).ask("s", "u") == "answer 4"
    assert LLM(model="m", cache=str(tmp_path / "llm.sqlite"), temperature=0.2).ask("s", "u") == "answer 5"
    assert LLM(model="other", cache=str(tmp_path / "llm.sqlite")).ask("s", "u") == "answer 6"
    assert LLM(model="m", cache=str(tmp_path / "llm.sqlite")).ask("s", "u") == "answer 1"  # a new LLM finds the saved answer
    assert LLM(model="m", cache="off").ask("s", "u") == "answer 7"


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
