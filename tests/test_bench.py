from bench import load_problems, score, summary


def test_reference_is_correct_and_a_broken_program_is_not():
    problems = load_problems()
    assert set(problems) >= {"latin_diagonal", "graeco_latin", "sudoku", "centered_door", "hot_pots", "reversible_ledger", "minizinc_derby"}
    sudoku = problems["sudoku"]
    assert all(s["correct"] for s in score(sudoku["reference"], sudoku).values())
    broken = sudoku["reference"].replace(":- assign(R1,C,V), assign(R2,C,V), R1 < R2.", "")
    assert not score(broken, sudoku)["i2_9x9"]["correct"]
    assert not any(s["correct"] for s in score("", sudoku).values())


def test_one_run_scores_the_program_on_the_shared_decomposition(tmp_path, monkeypatch):
    import argparse

    import bench
    from core.decomposer import parse

    from .test_pipeline import CODES, DECOMPOSITION

    class FakeLLM:
        model, calls, tokens, cached, temperature, seed = "fake", 0, 0, 0, 0.0, 1

        def __init__(self):
            self.codes = list(CODES)

        def ask(self, system, user):
            self.calls += 1
            return "OK" if system.startswith(("You review", "You validate")) else self.codes.pop(0)

        def chat(self, messages, tools):  # the writers' conversation with run_code: they answer without running it
            return {"role": "assistant", "content": self.ask(messages[0]["content"], messages[-1]["content"])}

        def tool_calls(self, message):
            return []

    monkeypatch.setattr(bench, "make_llm", lambda args, run: FakeLLM())
    problem = load_problems()["graeco_latin"]
    args = argparse.Namespace(attempts=3, mcp=False)
    record = bench.one_run("graeco_latin", problem, 1, "scratch", parse(DECOMPOSITION), args, tmp_path)
    assert (record["correct"], record["total"], record["outcome"]) == (4, 4, "VERIFIED")
    assert (record["subtasks_ok"], record["first_try"], record["llm_calls"]) == (5, 4, 7)  # 6 writer calls, 1 of the composer
    assert (tmp_path / "graeco_latin" / "run1" / "scratch" / "program.lp").exists()


def test_summary_table():
    run = lambda config, correct: {"problem": "sudoku", "config": config, "run": 1, "model": "m", "correct": correct, "total": 4,
                                   "outcome": "FAILED", "llm_calls": 3, "tokens": 10, "seconds": 1.0, "instances": {},
                                   "subtasks": 4, "subtasks_ok": 3, "first_try": 2, "templates_used": 0,
                                   "attempts": 1.5, "composer_fixes": 0}
    text = summary([run("scratch", 1), run("template", 4)], ["scratch", "template"], ["sudoku"])
    assert "| scratch | 1/4 | **1/4** |" in text and "| template | 4/4 | **4/4** |" in text and "| template | 1 | 0 | 3/4 | 2/4 |" in text


def test_one_worker_per_server_and_every_item_done():
    import argparse
    import time

    import bench

    args = argparse.Namespace(base_url=["http://gpu0", "http://gpu1", "http://gpu2"], jobs=1, endpoint=None, model=None)

    def task(item):
        time.sleep(0.01)
        return item, bench.make_llm(args, 1).base_url

    results = bench.parallel(list(range(9)), task, args)
    assert [r[0] for r in results] == list(range(9))
    assert {r[1] for r in results} <= set(args.base_url) and len({r[1] for r in results}) > 1


def test_llm_answers_are_cached_by_model_temperature_seed_think_and_prompt(tmp_path, monkeypatch):
    from core.llm import LLM

    asked = []
    monkeypatch.setattr(LLM, "_ask", lambda self, system, user, think: asked.append(user) or f"answer {len(asked)}")
    llm = LLM(model="m", cache=str(tmp_path / "llm.sqlite"))
    assert llm.ask("s", "u") == "answer 1" and llm.ask("s", "u") == "answer 1" and (llm.cached, len(asked)) == (1, 1)
    assert llm.ask("s", "other") == "answer 2"  # another prompt
    assert llm.ask("s", "u", think="true") == "answer 3"  # another reasoning setting
    assert LLM(model="m", cache=str(tmp_path / "llm.sqlite"), seed=2).ask("s", "u") == "answer 4"
    assert LLM(model="m", cache=str(tmp_path / "llm.sqlite"), temperature=0.6).ask("s", "u") == "answer 5"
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
    from core.validate import check_program
    facts, judge = test_examples(problem["folder"])[0]  # the composer's runs are judged by the checker too
    assert str(judge) == "any answer set that the checker of the contest accepts"
    assert "UNSAT" in check_program(":- 1 = 1.", facts, judge, problem["output"])[0][0]
