"""benchmarks/tools/ablation.py: what is still to do, the faults of the server, the switches, the comparison with the full version."""

import subprocess
import json
import os
import time

import pytest

from benchmarks.tools import ablation


def record(label, problem, correct, generated=1000, outcome="wrong"):
    return {"label": f"{label}_{problem}", "problem": problem, "correct": correct, "total": 10, "outcome": outcome,
            "stats": {"generated": generated, "steps": {"WRITE": {"generated": generated, "llm_s": 10}}}}


@pytest.fixture
def results(tmp_path, monkeypatch):
    """Writes records as the bench does, in a repository of its own."""
    monkeypatch.setattr(ablation, "ROOT", tmp_path)

    def write(folder, *found):
        path = tmp_path / "results" / "bench" / f"{folder}-a_x"
        path.mkdir(parents=True)
        (path / "runs.jsonl").write_text("".join(json.dumps(r) + "\n" for r in found))
    return write


def test_a_run_without_a_word_of_the_model_is_done_again(results):
    results("1", record("a_full_r1", "pipes", 0, generated=0, outcome="none"), record("a_full_r1", "fortress", 0, outcome="none"),
            record("a_full_r1", "beer_jugs", 0, outcome="CRASH"), record("ab_full_r1", "ball_sort", 1))
    assert {job[2] for job in ablation.records("a")} == {"pipes", "fortress", "beer_jugs"}  # not those of another campaign
    args = ablation.arguments(["run", "--name", "a", "--configs", "full", "--rounds", "1", "--problems", "pipes,fortress,beer_jugs,ball_sort"])
    assert [job[2] for job in ablation.missing(args)] == ["pipes", "beer_jugs", "ball_sort"]  # a zero of the model is a result
    results("2", record("a_full_r1", "pipes", 7), *[record("a_full_r1", "beer_jugs", 0, outcome="CRASH")] * (ablation.TRIES - 1))
    assert [job[2] for job in ablation.missing(args)] == ["ball_sort"]  # done, and given up


def test_a_run_is_of_one_worker_until_it_gives_no_sign(results):
    args, job = ablation.arguments(["run", "--name", "a", "--configs", "full", "--rounds", "1", "--problems", "pipes,fortress"]), (1, "full", "pipes")
    assert ablation.take("a", job) and not ablation.take("a", job)
    assert ablation.free(args) == [(1, "full", "fortress")] and len(ablation.missing(args)) == 2
    long_ago = time.time() - ablation.STALE - 60
    os.utime(ablation.claim_of("a", job), (long_ago, long_ago))  # its worker was killed
    assert job in ablation.free(args) and ablation.take("a", job) and not ablation.take("a", job)
    ablation.alive("a", job)
    assert job not in ablation.free(args)
    ablation.give_back("a", job)
    ablation.give_back("a", job)  # it is not there any more: nothing to do
    assert job in ablation.free(args) and [f.name for f in (ablation.folder("a") / "claims").iterdir()] == []


def test_each_configuration_has_its_switches_off_and_the_seed_of_its_round(monkeypatch):
    monkeypatch.setenv("TEMPLATES", "off")  # of the shell: not of the campaign
    for config, off in ablation.SWITCHES.items():
        given = ablation.settings(config, 2)
        assert tuple(s for s in ablation.PARTS if given[s] == "off") == off
        assert given["THINK_ANALYZE"] == "off" and given["SEED"] == str(ablation.SEEDS[1])
    assert len(ablation.SWITCHES["all_off"]) == 5 and ablation.SWITCHES["full"] == ()
    assert len(set(ablation.SEEDS)) == len(ablation.SEEDS)


def test_the_difference_is_paired_and_has_a_margin(results, capsys):
    assert ablation.difference({"pipes": [0.1]}) is None  # one pair says nothing of the noise
    mean, margin = ablation.difference({"pipes": [0.5, 0.5], "fortress": [0.0, 0.2]})
    assert mean == pytest.approx(0.3) and margin == pytest.approx(2.06 * 0.05)
    args = ablation.arguments(["status", "--name", "a"])
    ablation.status(args)
    assert "no run of a yet" in capsys.readouterr().out
    results("1", *[record(f"a_full_r{k}", "pipes", n) for k, n in ((1, 10), (2, 9), (3, 10))], record("a_full_r4", "pipes", 0, generated=0),
            *[record(f"a_no_templates_r{k}", "pipes", n) for k, n in ((1, 2), (2, 1), (3, 3), (4, 10))],  # round 4 has no pair
            *[record(f"a_no_hints_r{k}", "pipes", n) for k, n in ((1, 10), (2, 10), (3, 8))])
    ablation.status(args)
    said = capsys.readouterr().out
    assert "| full | 3 | 29/30 | 97 | - | 100 |" in said
    assert "| no_templates | 4 | 16/40 | 40 | -77 ± 7 | 100 |" in said and "-3 ± 18 (may be chance)" in said
    assert "10 runs; 1 not counted" in said


def test_the_model_alone_is_a_configuration_of_the_bench(results, monkeypatch, tmp_path):
    given = []
    monkeypatch.setattr(ablation.subprocess, "Popen", lambda command, **kwargs: given.append(command))
    args = ablation.arguments(["run", "--name", "a"])
    for config in ("model_only", "model_syntax", "retry", "fix_errors", "fix_answers", "all_off"):
        ablation.begin(args, None, (1, config, "pipes"))
    assert [c[c.index("-c") + 1] for c in given] == ["model", "model_syntax", "retry", "fix_errors", "fix_answers", "agent"]
    assert (1, "model_only", "pipes") in ablation.missing(args) and (1, "all_off", "pipes") in ablation.missing(args)


def test_the_jobs_of_the_campaign_alone_are_cancelled(results, monkeypatch):
    given = []

    def slurm(command, **kwargs):
        given.append(command)
        return subprocess.CompletedProcess(command, 0, "RUNNING\nPENDING\n", "")
    monkeypatch.setenv("USER", "me")
    monkeypatch.setattr(ablation.subprocess, "run", slurm)
    monkeypatch.setattr(ablation, "missing", lambda args: [])
    ablation.watch(ablation.arguments(["watch", "--name", "a"]))
    assert given == [["scancel", "-u", "me", "-n", "tiger-a", "--state=PENDING"]]  # all done: those running end by themselves
    given.clear()
    ablation.stop(ablation.arguments(["stop", "--name", "a"]))
    assert given[-1] == ["scancel", "-u", "me", "-n", "tiger-a"]


def test_a_model_that_repeats_itself_has_failed(results, capsys):
    looped = record("a_all_off_r1", "pipes", 0, generated=0, outcome="CRASH") | {"error": "the LLM server answered: prediction aborted, token repeat limit reached"}
    results("1", record("a_full_r1", "pipes", 10), looped)
    assert (1, "all_off", "pipes") not in ablation.missing(ablation.arguments(["run", "--name", "a"]))  # a result: not done again
    ablation.status(ablation.arguments(["status", "--name", "a"]))
    said = capsys.readouterr().out
    assert "| all_off | 1 | 0/10 |" in said and "; 0 not counted" in said


def test_the_effects_are_told_problem_by_problem(results, capsys):
    """A part that helps one problem and harms another: a mean of 0, and an effect on both."""
    def run(config, k, problem, correct, got="SAT", note=""):
        ends = [{"correct": n < correct, "got": "SAT" if n < correct else got, "note": note} for n in range(10)]
        return record(f"a_{config}_r{k}", problem, correct) | {"instances": dict(enumerate(ends)), "templates": 1}
    results("1", *[run("full", k, "pipes", 9) for k in range(1, 9)], *[run("no_planning", k, "pipes", 4, "UNKNOWN", "solving over 120 s") for k in range(1, 9)],
            *[run("full", k, "fortress", 4) for k in range(1, 9)], *[run("no_planning", k, "fortress", 9, "ERROR") for k in range(1, 9)],
            *[run(c, k, "beer_jugs", 10) for c in ("full", "no_planning") for k in range(1, 9)])
    ablation.effects(ablation.arguments(["effects", "--name", "a", "--rounds", "1,2,3,4,5,6,7,8"]))
    said = capsys.readouterr().out
    assert "| pipes | +50** (8/8) |" in said and "| fortress | -50** (8/8) |" in said and "| beer_jugs | +0 (0/8) |" in said and "| **mean** | +0 |" in said
    assert "- pipes, planning: +50 points, p = 0.0078" in said and "| pipes | 0/8 | 8/8 | 0/8 | 0/8 |" in said
    assert "| pipes | 90 / 10 / 0 / 0 | 40 / 0 / 60 / 0 |" in said and "| 90 / 0 / 0 / 10 |" in said
    assert float(said.split("somewhere, p** | ")[1].split(" ")[0]) < 0.01


def test_the_chance_of_an_effect():
    assert ablation.sign_test([0.5] * 3) == 0.25 and ablation.sign_test([0.5] * 6) == pytest.approx(2 / 64) and ablation.sign_test([0, 0]) == 1
    assert ablation.somewhere({"a": [0.1, -0.1, 0.1, -0.1], "b": [0.0]}) > 0.5
    assert ablation.discoveries({"a": 0.001, "b": 0.04, "c": 0.9}) == {"a"}


def test_the_parts_that_did_something_in_a_run(tmp_path):
    for kind, k, found in (("encodings", 1, {"templates": []}), ("encodings", 2, {"templates": [], "trial": True}), ("runs", 1, {"unsat": {"found": []}, "shrink": None})):
        (tmp_path / kind).mkdir(exist_ok=True)
        (tmp_path / kind / f"encoding_{k}.json").write_text(json.dumps(found))
    assert ablation.acted({"path": str(tmp_path), "stats": {"steps": {"PLAN": {}}}, "templates": 0}) == {"planning", "hints", "trials"}
    assert ablation.acted({"path": str(tmp_path / "gone"), "templates": 1}) == {"templates"}


def test_the_jobs_stay_within_the_cores_allowed(results, monkeypatch):
    def workers(*given):
        return ablation.arguments(["watch", "--name", "a", *given]).workers
    assert workers("--workers", "8", "--max-cpus", "45") == 4 and workers("--workers", "2", "--max-cpus", "80") == 2 and workers("--workers", "8") == 8
    assert workers("--workers", "8", "--max-cpus", "20", "--cores", "5") == 4
    for wrong in (("--max-cpus", "9"), ("--cores", "4")):
        with pytest.raises(SystemExit):
            workers(*wrong)
    assert f"--cpus-per-task={ablation.CORES}\n" in ablation.JOB.read_text()  # the same by hand

    class Enough(Exception):
        pass
    given = []

    def slurm(command, **kwargs):
        given.append(command)
        return subprocess.CompletedProcess(command, 0, "", "")

    def sleep(_):
        raise Enough
    monkeypatch.setenv("USER", "me")
    monkeypatch.setattr(ablation.subprocess, "run", slurm)
    monkeypatch.setattr(ablation.time, "sleep", sleep)
    with pytest.raises(Enough):
        ablation.watch(ablation.arguments(["watch", "--name", "a", "--workers", "8", "--max-cpus", "15", "--cores", "5"]))
    jobs = [c for c in given if c[0] == "sbatch"]
    assert len(jobs) == 3 and all("--cpus-per-task=5" in c and c[c.index("--cores") + 1] == "5" for c in jobs)


@pytest.mark.parametrize("cores, order", [("10", ["begin", "begin", "end", "end"]), ("5", ["begin", "end", "begin", "end"])])
def test_with_few_cores_a_run_is_scored_before_the_next_starts(results, monkeypatch, cores, order):
    """The agent of each run ends at once, its scoring takes two looks."""
    import run as settings
    from support import workers
    done, jobs, seen = set(), ["pipes", "fortress"], []

    class Scoring:
        looks = 0

        def poll(self):
            self.looks += 1
            return 0 if self.looks > 2 else None

    def begin(args, servers, job):
        seen.append("begin")
        work = ablation.Work(job, Scoring(), ablation.Path("x.log"), time.time(), 0, set())
        work.agent_ended = lambda: True
        return work

    def end(args, work):
        seen.append("end")
        ablation.give_back(args.name, work.job)
        done.add(work.job)
    monkeypatch.setattr(settings, "load_settings", lambda env: None)
    monkeypatch.setattr(workers, "load", lambda file, llm: type("Servers", (), {"llms": [llm]}))
    monkeypatch.setattr(ablation, "missing", lambda args: [j for j in ((1, "full", p) for p in jobs) if j not in done])
    monkeypatch.setattr(ablation, "generates", lambda server: True)
    monkeypatch.setattr(ablation, "begin", begin)
    monkeypatch.setattr(ablation, "end", end)
    monkeypatch.setattr(ablation, "LOOK", 0)
    monkeypatch.setattr(ablation.signal, "signal", lambda *_: None)
    ablation.run(ablation.arguments(["run", "--name", "a", "--cores", cores]))
    assert seen == order


def test_the_loops_with_the_hints_differ_from_their_twins_by_the_hints_alone():
    for config in ("fix_errors", "fix_answers", "fix_slow"):
        plain, hinted = ablation.settings(config, 1), ablation.settings(f"{config}_ast", 1)
        assert {k for k in plain if plain[k] != hinted.get(k)} == {"AST_HINTS"} and hinted["AST_HINTS"] == "on"
        assert ablation.ALONE[config] == ablation.ALONE[f"{config}_ast"] == config
    made = ablation.arguments(["status", "--name", "a"])
    assert "fix_slow_ast" in made.configs and ablation.STEPS["hints, answers"] == ("fix_answers_ast", "fix_answers")


def test_the_hints_said_in_the_runs_are_counted_by_kind(results, capsys, tmp_path):
    why = "x is a constant, not a variable: ..."
    said = [{"status": "error", "causes": ["clingo has no mod: the modulo is \\\\"]},
            {"status": "wrong", "instances": {"c1": {"causes": [why, "never true here, though it has rules: r/1"]}}, "unsat": {"instance": "c1", "found": []}},
            {"status": "wrong", "instances": {"c1": {"causes": ["nothing limits N, so the grounding never ends:\n    p(N+1) :- p(N)."]}}, "shrink": [], "explosion": {"chain": [1]}},
            {"status": "correct", "instances": {"c1": {"causes": []}}}]
    results("1", record("a_fix_answers_ast_r1", "pipes", 9) | {"folder": "pipes/run1/fix_answers"})
    folder = tmp_path / "results" / "bench" / "1-a_x" / "pipes" / "run1" / "fix_answers"
    (folder / "runs").mkdir(parents=True)
    for k, run in enumerate(said, 1):
        (folder / "runs" / f"encoding_{k}.json").write_text(json.dumps(run))
    assert [ablation.hints_of(r) for r in said] == [{"syntax"}, {"never true", "unsat"}, {"endless", "explosion"}, set()]
    ablation.hints(ablation.arguments(["hints", "--name", "a"]))
    table = capsys.readouterr().out
    assert "| fix_answers_ast | 1 | 4 | 1 (1/1) | 0 | 1 (1/1) | 0 | 1 (1/1) | 0 | 1 (1/1) | 0 | 0 | 1 (1/1) | 0 |" in table
    assert ablation.acted({"path": str(folder), "templates": 0}) == {"hints"}
