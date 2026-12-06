"""python bench.py: compare agentic-asp-solver with tigerASP without templates and with templates.

    python bench.py                                    all problems, all configurations, once
    python bench.py -p sudoku -c scratch,template -n 3 some problems and configurations, 3 runs each
    python bench.py --mcp                              the tigerASP writers also get the MCP solver
    python bench.py -j 4 --endpoint laia               4 runs in parallel, on the LAIA server
    python bench.py --base-url URL1 --base-url URL2    one worker per Ollama server (one run at a time each)
    python bench.py --list                             problems and configurations

Configurations:
    baseline         agentic-asp-solver, main branch, unchanged (core/baseline.py), with its own system prompts
    baseline_clingo  the same, with core/prompts/clingo.md of tigerASP after its solver prompt
    The baseline is scored on the code blocks of its answer (as tigerASP's answers are, extract_code); the score of
    its answer as it saves it (problem.lp, prose included) is in raw_correct.
    scratch    tigerASP: decomposition, writers from nothing
    template   tigerASP: the decomposer names a template for the subtasks it fits (core/library/templates.yaml); the other
               subtasks are written from nothing, as in scratch
The tigerASP writers run their code with the tool run_code before answering (--mcp: also with the MCP solver), each
alone in one conversation kept for the whole run.
For each problem and run the decomposer (with its review) is called once for scratch and once, with the search of the
templates (tool search_templates), for template.

Problems are in benchmarks/problems/<name>/ (problem.md, reference.lp, instances/*.lp, meta.yaml). A
program is correct on an instance when its answer sets, projected on the output predicates (at most 2
compared), are those of the reference encoding, or, when the instance has its official solution
(instances/<name>.expected, from benchmarks/import_lpcp.py; unique), the only answer set is that solution. The problem texts give no facts (no example): only the problem and
the input/output format; instances/example.lp is not scored, unless meta.yaml says score_example: true.
The framework sees only the example of the problem (instances/example.lp) and SEEN (2) instances, the smallest and the
largest (seen_instances): the composer runs the assembled program on them (test_examples), the writers
ground their code on the largest one (pipeline size_check); the decomposer never sees them. The other instances are
hidden: every instance is scored, and runs.jsonl and summary.md also give the hidden ones alone (hidden_correct).
meta.yaml score: derby (minizinc_derby, many optimal orders): an instance is correct when every answer set is an order
with the entertainment of the official solution (derby()).
meta.yaml score: checker (LPCP problems with many solutions and the contest's checker): an instance is correct when every
answer set, written in the contest's output format by the convert.py of the problem, passes its checker.py on the
contest's input (instances/<name>.in) (checked()).

Results in results/bench/<time>/: summary.md, runs.jsonl, bench.log, and the outputs of every run
(<problem>/run<k>/<config>/).
"""

import argparse
import copy
import faulthandler
import json
import logging
import os
import queue
import threading
import importlib.util
import re
import signal
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

import yaml
from dotenv import load_dotenv

from core import baseline, progress
from core.asp import extract_code, names, run_limited
from core.decomposer import Decomposition, decompose, render, system_prompt
from core.llm import LLM
from core.pipeline import ROOT, STATES, library, save, solve
from run import COMMON_OPTIONS, env_file, parser_with, settings, setup_logging

BENCH = ROOT / "benchmarks"
# 2: prompts built on subtasks with an interface and local (__) predicates; templates fixed, never replaced
# 3: templates expanded by dumbo-asp, composer limited to small changes, one run
# 4: the configurations without how have their own decomposition, from a decomposer not asked for the how
# 5: baseline agentic-asp-solver, templates named by the decomposer, writers with the MCP solver (--no-mcp: without)
# 6: problems without the example, baseline with its own prompts (and with clingo.md), templates folded in program.lp
# 7: every subtask made a stateless dumbo-asp template, a test per subtask run by the critic, writer prompt without __, LPCP instances scored on their official solutions
# 8: LLM cache also for the conversations with tools (with tokens and seconds), --no-critic also without the critic of the composer, scoring with the grounding limited to GROUND_LIMIT seconds
# 9: solving limited to SOLVE_LIMIT seconds (was 30), baseline program from its validator's last get_model, template without similar rules, decomposer and clingo prompts on interfaces, tests and aggregates
# 10: the decomposition is checked (each subtask alone, then the whole, with history; DECOMPOSER_REVIEWS rounds); the composed program is always validated by an LLM and the composer fixes the subtasks' pieces, assembled again
# 11: the writers run their code with run_code while they write (checks, test, example); the MCP solver only with --mcp; sum/count tests with equal values
# 12: a #sum element or weak constraint whose condition has variables outside its tuple is an error of the checks (equal tuples count once)
# 13: dumbo-asp's parser overridden (core/dumbo.py): directives and every statement go into the templates; no fallback for code dumbo-asp cannot parse, no renaming by the composer
# 14: the composer runs the assembled program on every instance with its official solution (test_examples) and the problem's example; the writers only on their tests; a made-up example of the decomposer is dropped; the composer is a shallow fixer (Validate WRONG: the run fails; a rewrite of a piece, > SMALL rules, is rejected)
# 15: the problems Validate places in a subtask (also WRONG) go back to its writer, who keeps its conversation for the whole run; the shallow fixer only for the others
VERSION = 53  # 53: Validate and the shallow fixer are one agent, the composer (core/composer.py): its LLM analyzes the assembled program and its run and fixes the wiring itself, in <wiring> blocks, with its tool rewire during its turn (the program is assembled and run again at once, it sees the new run) or in its answer (applied, it checks the program again in its next round); only the problems in the code of a subtask go to the writers; the prompt folders validate and shallow_fixer are one, composer (core/prompts/composer/system.md); the role is no longer called Validate. WRITER_THINK=plan (default all): a writer reasons only at the first call of each turn (the strategy) and answers without reasoning after a tool result (core/conversation.py planned; in the cache of 2026-12-01 the calls after a run_code were 56% of the writers' time). The template designer's tests whose facts repeat an atom are refused (val(3). val(3). is one fact: a writer reasoned 90k tokens on a total of 6). 52: a writer keeps less (core/conversation.py, the renamed core/mcp_solver.py: it holds the conversations of every role; the MCP solver is only its --mcp part): inside a turn only its last run_code and the result (latest_call: the code it ran before is dropped), between turns its subtask, the last message it got and its last answer, without the tool calls (written). 51: every role keeps of its conversation only its first message (the task) and its last turn (core/conversation.py kept; CONVERSATION=all: every turn, as until 50); the checker of the decomposition gets its evaluations of the single subtasks at the head of the message of the whole (they were turns of its history). 50: the audit of 2026-11-30: a subtask has an explicit state (pipeline.state_of: passed, untested, kept: tests fail, kept: too big, rejected; a rejected one makes the run fail; runs.jsonl counts them, accepted = VERIFIED with no kept or rejected subtask) and the tests run/not run on it; the cost tuples of each subtask are tagged with its id (templater.tagged: costs of two subtasks add up); the reference criterion compares all the projected answer sets (up to SCORE_MODELS, beyond: inconclusive), each run records its criterion (CRITERIA) and summary.md gives the scores per criterion; the baseline gets NUM_CTX (core/baseline_main.py) and its revision is recorded; the template designer is told that one string is one whole answer set (the answers of centered_door's S1 were written as one atom per answer set) and a failed test says how many answer sets it wants and got, each in braces. 49: when the program fails, the next round decomposes again only the failing subtasks (core/decomposer.py redecompose; pipeline failing_of: named by Validate, measured too big by clingo, or left out), each as a problem of its own (core/prompts/decomposer/subproblem.md: its goal, description, in given as facts, visible as output, and failed.md: why its code failed), in a new conversation with the same system prompt and checker; its new subtasks take its place on its interface (placed: renamed onto what it was renamed onto, a predicate between them that the rest uses gets name_<id>); the other subtasks are kept with their code, their writers' conversations and templates, and are not written again. Until 48 the whole problem was decomposed again (the conversation continued with the errors: still so when no subtask is named). 48: the decomposer's search_templates embeds with qwen3-embedding:8b (core/template_search.py EMBED_MODEL, its instruction before the query, num_ctx 2048: 5.4 GB), on every server; until 47 the first nomic-embed-text of the server: v2-moe on laia-3, v1.5 on laia-1 (studies/embedder.md: synthetic recall@8 1.00 against 0.93, recall@1 0.67 against 0.45). 47: speed. A subtask whose code clingo measured too big (grounding or search) TOO_BIG_TRIES (2) times is no longer sent back to its writer: the writer stops with its code (core/agent.py measured: the same code is measured once, by run_code and by the checks of the answer; its last run_code says it was the last measurement), the composer stops when only such subtasks are left, and the round fails with them first for the decomposer (in v46 one subtask took 15-35 calls of ~30k tokens, 50-100 min, and was kept anyway). WRITERS (2) writers at the same time (core/pipeline.py in_parallel), each subtask once those it reads from are written (needs, upstream); its size is measured on the program made of it and its upstream only (was: the subtasks written so far). 46: every role keeps its conversation as messages (core/conversation.py converse), never a summary of the earlier turns; the decomposer's conversation is kept with the decomposition and, when its program fails, continued with what failed only (again.md: the subtasks to rethink, by Validate or measured by clingo, then the errors), not a new conversation with the problem and the decomposition again; no prompt mentions __: the templater makes the helpers local also in code that applies library templates (the adapter check on __ is gone), and a template's code is shown to its writer without the __ of its local names. 45: the checker of the decomposition gets the problems a decomposition still has after the decomposer's retries (an unsafe adapter, ...) and must correct them; a correction with fewer problems replaces it (before, a broken decomposition was kept). a subtask that applies one library template gets its tests; the template designer writes those of the subtasks written from nothing or combining several templates. the decomposer no longer gets the catalogue of the templates in its system prompt: with --templates it searches the library with the tool search_templates (core/template_search.py: its keywords embedded by the Ollama server's nomic-embed-text, the 8 closest templates by cosine, in the catalogue's format) and names those it chooses. 44: one prompt folder per role (core/prompts/decomposer, decomposer_checker, template_designer, writer, validate, shallow_fixer; with core/prompts/clingo.md), system.md its system prompt and one file per message or piece of it (core/llm.py prompt); the decomposer no longer writes how: the writer decides, and says in <how> how its code works (saved in subtask.how and agents.txt, for debugging); a subtask can apply several templates of the library ("templates": [...]; the tests of a library template are used only when it applies one). 43: every template of the library has tests: the 15 that dumbo-asp does not test got tests written for tigerASP (core/library/tests.yaml, facts and all the answer sets, worked out from the descriptions; two more, that equivalence closure and connected graph fail, are kept there but not active); the tests of every template tigerASP makes are saved with it (templates/<id>.tests.yaml, on its in/out). 42: a test of the template designer lists ALL the answer sets its code must have on its facts (answers; [] for none, [""] for one without out atoms), never SAT/UNSAT or partial checks: the code's answer sets are enumerated (projected on its out, clingo --project=show; the optimal ones with an optimization) and compared with them, missing and unexpected ones reported; the dumbo-asp tests of the library stay as they are. While a run goes on, live.json in its folder holds its decomposition so far (pipeline snapshot), so the debugger opens a running run as a finished one. 41: the decomposer writes no tests (it splits the problem and names the template of each subtask); a subtask whose library template has tests gets the tests dumbo-asp made with it (core/library/tests.yaml, copied from https://github.com/alviano/dumbo-asp/tree/main/tests/dumbo_asp/templates, 15 of the 30 templates; core/library.py reads them on the template's predicates, core/validate.py runs them renamed as the writer's __apply_template__ renames them, not when an adapter connects one of their predicates), any other subtask gets 2-3 tests from the template designer (core/template_designer.py, core/prompts/template_designer.md) before its writer; a test checks exactly, contains, count, unsat (the dumbo-asp checks) or answers (all the answer sets, the optimal ones with an optimization), on every answer set up to TEST_MODELS (50); template_designer.txt. 40: in a conversation with tools the reasoning of every assistant turn but the last is no longer sent (core/llm.py without_old_reasoning): the server put it back into the prompt, and in v39 the writer of ball_sort's S1 grew by its whole reasoning at each run_code, 7k -> 108k tokens and 28 s -> 11 min a call in 8 turns; a writer's conversation over HISTORY (120000) characters starts again with the task, its code and what to do (agent.shortened). From the benchmarks started after 08:45 of 2026-11-24 (same results): each problem is decomposed just before its run, not all at the start (decomposer_of), so that two benchmarks that split the problems (scripts/meet.py) do not decompose the same ones. 39: a writer's final answer without text (qwen with reasoning left everything in its reasoning: in v38 the 4 attempts of ball_sort's specific rewrite of S1 ended so, after 18-47k tokens, 'there is no code') is asked once more without tools and without reasoning (core/conversation.py not_empty); llm_calls.txt shows the end of the reasoning of an empty answer. 38: the composed program is solved for up to SOLVE_EXAMPLE (120) s on each example (was 30, also the forced run of the expected output); when the solving is stopped there with errors (the search is too large: in v37 ball_sort's S1 timed out on its largest seen instance, 296k ground rules, 3.3M choices), the writers of the subtasks with a choice rule (those Validate named first) get it measured, as a grounding too big (composer too_slow), and the subtask is written again for this problem only (agent TOO_BIG: "the solving takes more than"); at the last round of Validate such a line gives one more round. 37: the framework sees only the example of the problem and SEEN (2) instances, the smallest and the largest (seen_instances; until 36 the composer ran on every instance with its solution or judged by the checker): the others are hidden; every instance is still scored, and runs.jsonl (hidden_correct, hidden_total, seen) and summary.md also give the hidden ones alone. 36: when the code of a subtask grounds too much (on the largest instance, pipeline size_check, or on an example, composer too_big sent back by Validate) its template is set aside and the subtask is written again for this problem only (core/agent.py go_specific, made_specific; pipeline specific_of): the writer gets core/prompts/writer_specific.md with the problem text, the subtask on the problem's predicates (its renaming applied, then empty), its code so far and the ground counts, in a new conversation with attempts of its own; Subtask.specific says why; a subtask whose template a reuse applies again stays neutral. The Ollama answers are streamed (the same answer; core/llm.py) and every role sends progress events (core/progress.py, progress.jsonl of the benchmark) for the debugger page. 35: a writer is told its code grounds too much on the largest instance only when one of its predicates makes at least BIG (100000) ground rules in 10 s (in v34 crazy_frog's S2 was told so with 2719, its writer chased it for every attempt and the path subtask was left without code: 0/10, from 6/10); when the solving of a run on an example is stopped (UNKNOWN, or no optimum proven), the composer, Validate (run_clingo, run_program) and the decomposer's rounds get clingo's statistics of that run (asp.stats_text: rules, atoms, recursive components, variables, constraints, choices, conflicts). 34: once its test passes, a writer's code is also grounded on the largest instance, with the subtasks written before it (core/pipeline.py size_check, SIZED); when that takes more than 30 s the writer gets the ground rules of its code counted by clingo (never the instance) and must rewrite them; at the last attempt the code is kept, as when its test fails. 33: when the composer ends with errors, the decomposer is asked for a new decomposition that avoids them (core/prompts/decomposer_again.md: the failed decomposition and the errors of its program), written and composed again, up to ROUNDS (3) rounds in all (core/pipeline.py solve); the outputs of the failed rounds are kept under round<k>/. 32: the same code and prompts, on 15 LPCP problems: 11 more (2021 problems 1-5, 2022 problems 1-5, 2026 problem 2) scored by the contest's checker (meta.yaml score: checker; checked()); as the official solutions of the other problems, the checker judges the composer's runs on every instance of these (test_examples, Judge). 31: the code and prompts of v29 again (the simulation of v30 removed: its direct solution in Python shared the decomposer's reading of centered_door, 0/5, and missed the grounding of minizinc, 3/4); first run with gpt-oss:20b (THINK=low: with high, and still often with medium, it reasoned until the context was full), to see whether the pipeline works with a model other than qwen; a subtask field written as a json list is read as its lines (gpt-oss); a renaming onto an atom instead of a predicate name (gpt-oss wrote "cols": "grid_size(_,C)", and dumbo-asp made a broken program) is sent back to the decomposer as a format error. Then llama3.3:70b (no reasoning, NUM_CTX=65536: with 131072 it does not fit in the GPU of laia-1) and mistral-small3.2:24b (no reasoning, NUM_CTX=131072), to show the pipeline on other families; LLM_TIMEOUT=1500 (25 min a call: llama answered for over 20 minutes, likely repeating itself). 30: the checker of the decomposition simulates it with run_python before its verdict (core/prompts/decomposer_simulate.md): a direct solution of the problem and the chain of the subtasks (each a function from its in to its out, connected by the renaming and the adapters) on small cases it makes up, compared; up to CHECK_CALLS (30) turns with tool calls; an answer without a verdict (empty, as in v29 on centered_door) is asked once more without tools. 29: fairness: the prompts no longer hold examples shaped on the benchmark (decomposer and wiring examples about bridges, cable and the central nodes of two networks; clingo.md hints shaped on the minizinc and centered_door solutions): neutral examples (reach, items) and the same techniques in general words; no "reviewer" in the writer prompts (the critic is gone). 28: when Validate ran out of tool calls without a verdict in the format (empty, or its reasoning cut mid-way), it is asked once more, without tools, with what it did and saw with clingo, for the verdict alone (in v27 bugs it had found never reached the writers). 27: Validate has clingo as tools (run_clingo: any code alone; run_program: the composed program on facts it chooses) and reports only problems it showed with them, with the facts of the case (core/prompts/validate_tools.md). 26: clingo.md: never carry a computed number (running sum, recursive size) in an atom, count the atoms in one aggregate; never guess what can be fixed (a root). Validate gets the ground rules clingo counted, by subtask, and judges the grounding only from them. 25: Validate keeps its conversation across the rounds (told what was done for its last answer); clingo.md gets general rules on the size of the grounding, and the decomposer checkers get clingo.md; the expected output is compared only on the output predicates it lists (a total/1 the decomposer added made every forced run UNSAT). 24: every clingo run is in a child process stopped after its grounding limit (120 s; 30 s on the examples): a writer's recursion that never ended had blocked the run for hours; a forced run of the expected output that is UNKNOWN is not reported as "not an answer set"; Validate never reports as invalid a construct clingo accepts (e.g. negative weights). 23: 23: on a grounding timeout the writers get the ground rules counted by predicate of their code (clingo --text), not deduced by Validate; Validate never reports syntax errors clingo does not give. 22: the writer fixing for Validate is told to fix each problem as it says (change the method when told), its test passing is not enough. 21: Validate writes each problem of a subtask as an instruction its writer can follow alone (which rule, why, the size to handle, what to do instead). 20: an empty decomposer answer is asked again ("missing subtasks") without reasoning (qwen reasoned until it solved reversible_ledger and wrote nothing, also with think low). 19: decomposer prompt back to the v17 text (the structured one of v18 made worse decompositions, 1/18); an answer without subtasks is asked again with "missing subtasks". 18: structured decomposer prompt (how to work in 4 steps, never solve; sections), one prompt file for every setting, audit (dead params removed). 17: reuse: a subtask with the same pattern as another one applies its template again with its own renaming (no writer); the wiring lines of a WRONG go to the shallow fixer; adapters must run in clingo (unsafe variables). 16: neutral subtasks: each one has its own interface (generic names); the decomposer writes the renaming of its in/out onto the problem's predicates (and adapter rules where an input has another form); the program is made only of templates applied with that renaming by dumbo-asp; the shallow fixer fixes only renamings and adapters; the decomposer's self-check also splits and merges
GROUND_LIMIT = 60  # seconds of grounding of a program on an instance when scoring; beyond, the instance is UNKNOWN (not correct)
SOLVE_LIMIT = 180  # seconds of solving when scoring (an optimum must be proven in it)
SCORE_MODELS = 1000  # answer sets enumerated (projected on the output) to compare a program with the reference encoding
CRITERIA = {  # how the instances of a problem are scored: different properties, reported apart (criterion_of)
    "reference": "the same answer sets as the reference encoding, projected on the output, all of them (up to SCORE_MODELS: beyond, inconclusive and not correct)",
    "official": "exactly one answer set, equal to the official solution on the output (or no answer set when it is UNSAT)",
    "checker": "the first answer set is accepted by the contest's checker (a valid solution; others are not checked)",
    "derby": "every answer set is an order whose entertainment is the optimal one of the official solution"}
SEEN = 2  # instances of a problem the framework sees, with its example: the smallest and the largest; the others are hidden
CONFIGS = {"baseline": None, "baseline_clingo": None, "scratch": False, "template": True}  # with templates; None: agentic-asp-solver
ENDPOINTS = {
    "local": {"provider": "ollama", "base_url": "http://localhost:11434", "key": "PROVIDER_API_KEY"},
    "laia": {"provider": "openai", "base_url": "https://laia-1.alviano.net:11444/gpu-0/v1", "key": "LAIA_API_KEY"},
}
LLM_OPTIONS = [
    (("-n", "--runs"), {"type": int, "default": 1, "help": "runs of each problem (default: 1)"}),
    (("-j", "--jobs"), {"type": int, "default": 1, "help": "runs in parallel (default: 1)"}),
    (("--endpoint",), {"choices": list(ENDPOINTS), "help": "LLM server (default: the .env settings)"}),
    (("--base-url",), {"action": "append", "help": "an Ollama server, repeatable: one worker per server, -j is ignored"}),
    (("--attempts",), {"type": int, "default": 3, "help": "agent attempts per subtask (default: 3)"}),
] + COMMON_OPTIONS
OPTIONS = [
    (("-p", "--problems"), {"help": "comma-separated problems (default: all)"}),
    (("-c", "--configs"), {"help": "comma-separated configurations (default: all)"}),
    (("--list",), {"action": "store_true", "help": "list problems and configurations and exit"}),
    (("--label",), {"default": "", "help": "a name for this benchmark (e.g. reduced-thinking: a server setting the code does not see), "
                                           "added to its folder and to each run; the page shows its runs apart"}),
] + LLM_OPTIONS
LOCK = threading.Lock()
log = logging.getLogger("tigerasp")
_worker = threading.local()  # base_url of the Ollama server the current worker uses (--base-url)


def chosen(args: argparse.Namespace, problems: dict) -> tuple[list[str], list[str]]:
    """The problems and configurations asked on the command line (default: all)."""
    chosen_problems = args.problems.split(",") if args.problems else list(problems)
    chosen_configs = args.configs.split(",") if args.configs else list(CONFIGS)
    if unknown := [n for n in chosen_problems + chosen_configs if n not in problems and n not in CONFIGS]:
        raise SystemExit(f"unknown problem or configuration: {unknown[0]} (see --list)")
    return chosen_problems, chosen_configs


def listing(problems: dict) -> str:
    """--list: the problems with their instances, and the configurations."""
    found = ", ".join(f"{n} ({len(p['instances'])} instances)" for n, p in problems.items())
    return f"problems: {found}\nconfigurations: {', '.join(CONFIGS)}"


def new_output(label: str = "") -> Path:
    """A new results/bench/<time>/ folder, with the log written to its bench.log."""
    out = ROOT / "results" / "bench" / (time.strftime("%Y%m%d-%H%M%S") + (f"-{label}" if label else ""))
    out.mkdir(parents=True)
    setup_logging(out / "bench.log")
    progress.to_file(out / "progress.jsonl")  # what each run is doing now, for the debugger page
    return out


def run_all(problems: dict, chosen_problems: list[str], chosen_configs: list[str], args: argparse.Namespace, out: Path) -> str:
    """Run every configuration of every problem, each on its decomposition, made just before its first run; the summary."""
    pairs = [(p, k) for p in chosen_problems for k in range(1, args.runs + 1)]
    kinds = {CONFIGS[c] for c in chosen_configs if CONFIGS[c] is not None}
    log.info("%d decompositions, then %d runs (%d configurations each; each decomposition just before its first run), on %s, output in %s",
             len(pairs) * len(kinds), len(pairs) * len(chosen_configs), len(chosen_configs),
             ", ".join(args.base_url) if args.base_url else f"{args.jobs} parallel workers", out)
    decomposition = decomposer_of(problems, args, out)
    records, report = [], lambda rs: summary(rs, chosen_configs, chosen_problems)
    job = lambda item: keep(out, records, run_job(item, problems, decomposition, args, out), report)
    parallel([(p, k, c) for p, k in pairs for c in chosen_configs], job, args)
    return report(records)


def decomposer_of(problems: dict, args: argparse.Namespace, out: Path):
    """decomposition(name, k, templates): the decomposition of one problem and run, without the search of the
    templates or with it, made the first time it is asked (its configurations share it) and its cost. Made just before
    the run, not all at the start: two benchmarks that split the problems between them (scripts/meet.py) decompose
    only the problems they run."""
    found, locks, guard = {}, {}, threading.Lock()

    def decomposition(name: str, k: int, templates: bool) -> tuple[Decomposition, dict]:
        key = (name, k, templates)
        with guard:
            lock = locks.setdefault(key, threading.Lock())
        with lock:
            if key not in found:
                found[key] = decompose_once(name, problems[name], k, templates, args, out)
        return found[key]
    return decomposition


def decompose_once(name: str, problem: dict, k: int, templates: bool, args: argparse.Namespace, out: Path) -> tuple[Decomposition, dict]:
    """The decomposition shared by the configurations of one problem and run without templates (or with them), and its cost."""
    suffix = "_templates" if templates else ""
    threading.current_thread().name = f"{name}#{k}/decomposer{suffix}"
    llm, start = make_llm(args, k), time.time()
    found = library("templates") if templates else None
    progress.step("component", "Decomposer", node="decomposer", status="running")
    decomposition = decompose(llm.ask, problem["text"], settings()["decomposer_retries"], system_prompt(found),
                              settings()["decomposer_reviews"], tools=llm, templates=found)
    (out / name / f"run{k}").mkdir(parents=True, exist_ok=True)
    (out / name / f"run{k}" / f"decomposer{suffix}.txt").write_text(render(decomposition), encoding="utf-8")
    log.info("%d subtasks", len(decomposition.subtasks))
    progress.step("component", "Decomposer", node="decomposer", status="passed" if decomposition.subtasks else "failed")
    return decomposition, {"llm_calls": llm.calls, "tokens": llm.tokens, "seconds": round(time.time() - start, 1)}


def run_job(item: tuple[str, int, str], problems: dict, decomposed, args: argparse.Namespace, out: Path) -> dict:
    """One configuration of one problem and run, on its decomposition (decomposed(name, k, templates), made now
    if not yet), with the cost of the decomposer. The run says it started before its decomposition (scripts/meet.py)."""
    name, k, config = item
    if CONFIGS[config] is None:
        return baseline_run(name, problems[name], k, config, args, out)
    threading.current_thread().name = f"{name}#{k}/{config}"
    progress.step("component", f"{name} run {k} ({config})", node="run", status="running")
    try:
        decomposition, cost = decomposed(name, k, CONFIGS[config])
    except Exception as e:  # noqa: BLE001 - a decomposer that crashed is a result too: never a run left out of runs.jsonl
        log.exception("the decomposer failed")
        llm, (fields, scores) = make_llm(args, k), crashed(problems[name], e)
        return finished(base_record(name, config, k, llm, args) | {"criterion": criterion_of(problems[name])} | fields, scores, llm, time.time())
    return one_run(name, problems[name], k, config, decomposition, args, out) | {"decomposer": cost}


def keep(out: Path, records: list[dict], record: dict, report) -> None:
    """Add a finished run to runs.jsonl and rewrite summary.md (report(records): its text)."""
    with LOCK:
        records.append(record)
        with open(out / "runs.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(record) + "\n")
        (out / "summary.md").write_text(report(records), encoding="utf-8")


def one_run(name: str, problem: dict, k: int, config: str, decomposition: Decomposition, args: argparse.Namespace, out: Path) -> dict:
    """Solve one problem with one configuration on the shared decomposition, and score the program."""
    threading.current_thread().name = f"{name}#{k}/{config}"
    llm, start = make_llm(args, k), time.time()
    progress.step("component", f"{name} run {k} ({config})", node="run", status="running")
    try:
        fields, scores = solve_and_score(problem, config, decomposition, llm, args, out / name / f"run{k}" / config)
    except Exception as e:  # noqa: BLE001 - a crashed run is a result of the benchmark
        log.exception("run failed")
        fields, scores = crashed(problem, e)
    return finished(base_record(name, config, k, llm, args) | {"criterion": criterion_of(problem)} | fields, scores, llm, start)


def base_record(name: str, config: str, k: int, llm: LLM, args: argparse.Namespace) -> dict:
    """What identifies a run: problem, configuration, run number and LLM settings."""
    return {"problem": name, "config": config, "run": k, "model": llm.model, "temperature": llm.temperature, "seed": llm.seed,
            "think": getattr(llm, "think", ""), "num_ctx": getattr(llm, "num_ctx", 0), "version": VERSION, "stream": getattr(llm, "stream", ""),
            "decomposer_reviews": settings()["decomposer_reviews"], "mcp": config.startswith("baseline") or getattr(args, "mcp", False),
            "label": getattr(args, "label", "")}


def solve_and_score(problem: dict, config: str, decomposition: Decomposition, llm: LLM, args: argparse.Namespace,
                    folder: Path) -> tuple[dict, dict]:
    """Run the pipeline with a configuration, save its outputs in folder, and score its program on the instances."""
    result = solve(problem["text"], llm.ask, templates=CONFIGS[config], decomposition=copy.deepcopy(decomposition), tools=llm,
                   mcp=getattr(args, "mcp", False), examples=problem["test_examples"], live=folder,
                   **settings() | {"attempts": args.attempts})
    save(result, folder)
    return run_fields(result) | {"seen": problem["seen"]}, score(result["program"], problem)


def states_fields(result: dict) -> dict:
    """How many subtasks ended in each state (pipeline.STATES), the tests run and not run on them, and how many were
    written for this problem only; accepted: the program is VERIFIED and no subtask is kept without passing."""
    states = list((result.get("subtask_states") or {}).values())
    counted = {f"subtasks_{state.replace('kept: ', 'kept_').replace(' ', '_')}": sum(s["state"] == state for s in states) for state in STATES}
    return counted | {"tests_run": sum(s["tests_run"] for s in states), "tests_not_run": sum(len(s["tests_skipped"]) for s in states),
                      "subtasks_specific": sum(s["specific"] for s in states),
                      "accepted": result["outcome"] == "VERIFIED" and not any(s["state"].startswith(("kept", "rejected")) for s in states)}


def run_fields(result: dict) -> dict:
    """What the writers and the composer did in a run."""
    subtasks = result["decomposition"]["subtasks"]
    agents, ok = [s for s in subtasks if s["source"] != "template"], [s for s in subtasks if s["code"] and not s["errors"]]
    return {"outcome": result["outcome"], "rounds": result.get("rounds", 1), "subtasks": len(subtasks), "subtasks_ok": len(ok), "first_try": sum(s["attempts"] <= 1 for s in ok),
            "templates_used": sum(s["source"] == "template" for s in subtasks),
            "attempts": round(sum(s["attempts"] for s in agents) / len(agents), 2) if agents else 0,
            "composer_fixes": sum(not e["result"][0].startswith(("composer:", "validate:")) for e in result["composer_exchanges"] if e["result"])} | states_fields(result)


def baseline_run(name: str, problem: dict, k: int, config: str, args: argparse.Namespace, out: Path) -> dict:
    """agentic-asp-solver on one problem and run, scored on the code of its answer; files in <problem>/run<k>/<config>/."""
    threading.current_thread().name = f"{name}#{k}/{config}"
    llm, start = make_llm(args, k), time.time()
    progress.step("component", f"{name} run {k} ({config}): agentic-asp-solver", node="run", status="running")
    result = baseline.solve(problem["text"], llm, out / name / f"run{k}" / config, clingo=config == "baseline_clingo")
    answer = result.get("asp_code", "")
    raw = score(answer, problem)
    stats = result.get("statistics") or {}
    llm.tokens = stats.get("total_tokens", 0)
    fields = NO_PIECES | {"outcome": "VERIFIED" if result.get("success") else "FAILED", "attempts": result.get("iterations", 0),
                          "tool_calls": stats.get("tool_calls", 0), "num_ctx": llm.num_ctx, "baseline_revision": baseline.revision(),
                          "raw_correct": sum(s["correct"] for s in raw.values())}
    return finished(base_record(name, config, k, llm, args) | {"criterion": criterion_of(problem)} | fields, score(extract_code(answer), problem), llm, start)


NO_PIECES = {"subtasks": 0, "subtasks_ok": 0, "first_try": 0, "templates_used": 0, "attempts": 0, "composer_fixes": 0}


def crashed(problem: dict, error: Exception) -> tuple[dict, dict]:
    """The fields and scores of a run that crashed."""
    fields = {"outcome": "CRASH", "error": str(error)} | NO_PIECES
    return fields, {n: {"expected": "?", "got": "CRASH", "correct": False} for n in problem["instances"]}


def finished(record: dict, scores: dict, llm: LLM, start: float) -> dict:
    """The record with its scores and cost; VERIFIED only when every test instance is correct (the example apart)."""
    if record["outcome"] != "CRASH":
        record |= {"example": record["outcome"], "outcome": "VERIFIED" if all(s["correct"] for s in scores.values()) else "FAILED"}
    hidden = [n for n in scores if n not in record.get("seen", [])]  # the baseline sees no instance: all hidden
    record |= {"hidden_correct": sum(scores[n]["correct"] for n in hidden), "hidden_total": len(hidden)}
    record |= {"instances": scores, "correct": sum(s["correct"] for s in scores.values()), "total": len(scores),
               "llm_calls": llm.calls, "cached_calls": llm.cached, "tokens": llm.tokens, "seconds": round(time.time() - start, 1)}
    progress.step("component", f"{record['correct']}/{record['total']} instances correct", node="run",
                  status="passed" if record["outcome"] == "VERIFIED" else "failed", correct=record["correct"], total=record["total"])
    log.info("%d/%d instances correct, %s, %d LLM calls, %.0fs", record["correct"], record["total"], record["outcome"],
             record["llm_calls"], record["seconds"])
    return record


def load_problems() -> dict[str, dict]:
    """Every benchmark problem: text, reference encoding, output predicates and scored instances."""
    return {folder.name: load_problem(folder) for folder in sorted(p for p in (BENCH / "problems").iterdir() if p.is_dir())}


def load_problem(folder: Path) -> dict:
    """One problem: problem.md, reference.lp, the output of meta.yaml, the example (instances/example.lp) and the
    scored instances: the other instances/*.lp, and the example too when meta.yaml says score_example: true."""
    meta = yaml.safe_load((folder / "meta.yaml").read_text())
    instances = sorted(f for f in (folder / "instances").glob("*.lp") if f.stem != "example" or meta.get("score_example"))
    reference = folder / "reference.lp"
    return {"text": (folder / "problem.md").read_text(), "reference": reference.read_text() if reference.exists() else "",
            "example": (folder / "instances" / "example.lp").read_text(), "output": meta["output"],
            "instances": {f.stem: f.read_text() for f in instances}, "score": meta.get("score", ""), "folder": folder,
            "expected": {f.stem: f.with_suffix(".expected").read_text() for f in instances if f.with_suffix(".expected").exists()},
            "test_examples": test_examples(folder), "seen": [f.stem for f in seen_instances(folder)]}


def test_examples(folder: Path) -> list[tuple[str, str]]:
    """(facts, expected output) on which the framework runs the program: the example of the problem, then the SEEN
    instances (seen_instances). Expected: the official solution (.expected), or, for a problem scored by the contest's
    checker, any answer set it accepts (Judge); "" (an answer set) when there is neither."""
    example = folder / "instances" / "example.lp"
    return [(f.read_text(), expected_of(folder, f)) for f in [example] + seen_instances(folder) if f.exists()]


def seen_instances(folder: Path) -> list[Path]:
    """The instances the framework sees (besides the example): the smallest and the largest (by the size of their
    facts), SEEN in all, preferring those with an official solution; the others are hidden."""
    given = sorted(f for f in (folder / "instances").glob("*.lp") if f.stem != "example")
    solved = [f for f in given if f.with_suffix(".expected").exists()] or given
    by_size = sorted(solved, key=lambda f: (f.stat().st_size, f.name))
    return sorted({by_size[0], by_size[-1]} if len(by_size) > 1 and SEEN > 1 else set(by_size[:SEEN]), key=lambda f: f.name)


def expected_of(folder: Path, instance: Path):
    """The expected output of an instance: the contest's checker (Judge), its official solution, else UNSAT when the
    reference encoding has no answer set on it, else "" (any answer set: the reference's answer is not given)."""
    if yaml.safe_load((folder / "meta.yaml").read_text()).get("score") == "checker" and instance.with_suffix(".in").exists():
        return Judge(str(folder), instance.stem)
    expected, reference = instance.with_suffix(".expected"), folder / "reference.lp"
    if expected.exists():
        return expected.read_text()
    unsat = reference.exists() and run_limited(reference.read_text() + "\n" + instance.read_text(), timeout=60)["status"] == "UNSAT"
    return "UNSAT" if unsat else ""


@dataclass(frozen=True)
class Judge:
    """The expected output of an instance of a problem scored by the contest's checker: any answer set it accepts
    (called with the atoms of an answer set: "" when accepted, else why not)."""

    folder: str
    instance: str

    def __call__(self, atoms: list[str]) -> str:
        return verdict(Path(self.folder), self.instance, atoms)

    def __str__(self) -> str:
        return "any answer set that the checker of the contest accepts"


def score(program: str, problem: dict) -> dict[str, dict]:
    """Per instance: expected and obtained status, and whether the program is correct on it."""
    return {name: scored_one(program, problem, facts, name) for name, facts in problem["instances"].items()}


def scored_one(program: str, problem: dict, facts: str, name: str) -> dict:
    """One instance scored, with its progress events."""
    progress.step("activity", f"scoring instance {name} (grounding up to {GROUND_LIMIT} s, solving up to {SOLVE_LIMIT} s)", instance=name)
    found = score_instance(program, problem, facts, problem.get("expected", {}).get(name), name)
    progress.step("score", f"{name}: {found['got']} (expected {found['expected']}){' ✓' if found['correct'] else ''}", instance=name,
                  correct=found["correct"])
    return found


def criterion_of(problem: dict) -> str:
    """The key of CRITERIA that scores the instances of a problem."""
    if problem.get("score") in ("checker", "derby"):
        return problem["score"]
    return "official" if problem.get("expected") else "reference"


def score_instance(program: str, problem: dict, facts: str, solution: str | None = None, instance: str = "") -> dict:
    """Expected and obtained status on one instance, and whether the answer sets are those of the reference (or the
    official solution, when given: its atoms, or UNSAT). A problem with score: derby is scored by derby(), one with
    score: checker by checked() (instance: the name of the instance, for its contest input)."""
    if problem.get("score") == "derby":
        return derby(program, facts, solution or "")
    if problem.get("score") == "checker":
        return checked(program, problem, instance, facts)
    models = 2 if solution is not None else SCORE_MODELS  # the official solution: one answer set; the reference: all of them
    expected, reference, _ = official(solution) + ("",) if solution is not None else answers(problem["reference"], facts, problem["output"], models)
    status, got, note = answers(program, facts, problem["output"], models) if program else ("NO PROGRAM", set(), "")
    inconclusive = solution is None and max(len(reference), len(got)) >= SCORE_MODELS
    note = f"inconclusive: more than {SCORE_MODELS} answer sets" if inconclusive else note
    return {"expected": expected, "got": status, "correct": status == expected and got == reference and not inconclusive, "note": note,
            "answer": first_answer(got), **({} if solution is not None else {"expected_answer": first_answer(reference), "inconclusive": inconclusive})}


def first_answer(found: set[frozenset]) -> list[str]:
    """The atoms of one answer set (the first in order), sorted; [] when there is none."""
    return sorted(min(found, key=sorted)) if found else []


def derby(program: str, facts: str, solution: str) -> dict:
    """MiniZinc Derby (many optimal orders): correct when every answer set is an order of the instances whose
    entertainment equals that of the official solution."""
    status, got, note = answers(program, facts, ["position/2"]) if program else ("NO PROGRAM", set(), "")
    scores = [tuple(map(int, t)) for t in re.findall(r"score\((\d+),(\d+),(\d+)\)", facts)]
    best = entertainment(scores, order_of(solution.replace(".", " ").split(), scores))
    values = [entertainment(scores, order_of(list(answer), scores)) for answer in got]
    shown = f"{status} {'/'.join(str(v) for v in values) or '-'} of {best}" if status == "SAT" else status
    return {"expected": f"SAT {best}", "got": shown, "correct": status == "SAT" and bool(values) and all(v == best for v in values),
            "note": note, "answer": first_answer(got)}


def checked(program: str, problem: dict, instance: str, facts: str) -> dict:
    """An LPCP problem with many solutions: correct when every answer set (at most 2) passes the contest's checker."""
    status, got, note = answers(program, facts, problem["output"]) if program else ("NO PROGRAM", set(), "")
    wrong = [w for w in (verdict(problem["folder"], instance, sorted(answer)) for answer in got) if w]
    correct = status == "SAT" and bool(got) and not wrong
    shown = f"SAT {'CORRECT' if correct else 'WRONG'}" if status == "SAT" else status
    return {"expected": "SAT CORRECT", "got": shown, "correct": correct, "note": note or "; ".join(wrong)[:500],
            "answer": first_answer(got)}


def verdict(folder: Path, instance: str, atoms: list[str]) -> str:
    """"" when the checker of the problem accepts the answer set on the contest's input, else its complaint. The
    checker reads the input and the answer on stdin and ends with CORRECT (checker.py, 2021-2022), or reads two
    files and prints OK (check.py, 2026)."""
    folder = folder.resolve()
    spec = importlib.util.spec_from_file_location("convert", folder / "convert.py")
    convert = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(convert)
    given = (folder / "instances" / f"{instance}.in").read_text()
    try:
        answer = convert.answer(atoms, given)
    except Exception as e:  # atoms that the contest's format cannot hold
        return f"the answer set cannot be written in the contest's output format: {e!r}"
    with tempfile.TemporaryDirectory() as work:
        if (folder / "check.py").exists():
            (Path(work) / "in").write_text(given)
            (Path(work) / "out").write_text(answer)
            command, stdin = [sys.executable, "-W", "ignore", str(folder / "check.py"), f"{work}/in", f"{work}/out"], ""
        else:
            command, stdin = [sys.executable, "-W", "ignore", str(folder / "checker.py"), "--quiet"], given.rstrip("\n") + "\n" + answer
        try:
            result = subprocess.run(command, cwd=work, input=stdin, capture_output=True, text=True, timeout=120)
        except subprocess.TimeoutExpired:
            return "the checker did not finish in 120 s"
    printed = result.stdout.strip().splitlines()
    accepted = result.returncode == 0 and bool(printed) and (printed[-1].strip().startswith("CORRECT") or printed[-1].strip() == "OK")
    said = (result.stdout + result.stderr).strip()
    return "" if accepted else said[-500:] or f"checker exit code {result.returncode}"


def order_of(atoms: list[str], scores: list[tuple]) -> list[int] | None:
    """The instances in the order of the position(I,P) atoms; None when they are not one position per instance, 1..n."""
    pairs = [tuple(map(int, m.groups())) for a in atoms if (m := re.fullmatch(r"position\((\d+),(\d+)\)", a))]
    instances = sorted({i for i, _, _ in scores})
    by_position = dict((p, i) for i, p in pairs)
    if sorted(i for i, _ in pairs) != instances or sorted(by_position) != list(range(1, len(instances) + 1)):
        return None
    return [by_position[p] for p in sorted(by_position)]


def entertainment(scores: list[tuple], order: list[int] | None) -> int:
    """Points of revealing the instances in order (as the contest's score.py): 2 per change of the leaders, 1 per
    change of the last ones; -1 for no order."""
    if order is None:
        return -1
    teams = {t for _, t, _ in scores}
    total, cumulative, before = 0, dict.fromkeys(teams, 0), None
    for instance in order:
        for i, t, s in scores:
            cumulative[t] += s if i == instance else 0
        high, low = max(cumulative.values()), min(cumulative.values())
        now = ({t for t in teams if cumulative[t] == high}, {t for t in teams if cumulative[t] == low})
        total += 2 * (now[0] != before[0]) + (now[1] != before[1]) if before else 0
        before = now
    return total


def official(solution: str) -> tuple[str, set[frozenset]]:
    """Status and answer set of an official solution (atoms separated by spaces or periods, or UNSAT)."""
    atoms = frozenset(a for a in solution.replace(".", " ").split() if a)
    return ("UNSAT", set()) if atoms == {"UNSAT"} else ("SAT", {atoms})


def answers(program: str, facts: str, output: list[str], models: int = 2) -> tuple[str, set[frozenset], str]:
    """Status, answer sets (at most models, projected on the shown atoms: clingo --project) on the output predicates,
    and why there is no answer: the grounding or the solving went over its limit, or clingo's error ("" otherwise)."""
    shown = names(output)
    result = run_limited(program + "\n" + facts + "".join(f"\n#show {o}." for o in output), models=models, timeout=SOLVE_LIMIT,
                         ground_limit=GROUND_LIMIT, project=True)
    if result["error"]:
        return "ERROR", set(), result["error"][:500]
    note = ("; ".join(m for m in result["messages"] if "grounding over" in m or m == "no answer") or f"solving over {SOLVE_LIMIT} s") if result["status"] == "UNKNOWN" \
        else f"solving over {SOLVE_LIMIT} s: no model proven optimal" if result["status"] == "SAT" and not result["answers"] else ""
    return result["status"], {frozenset(a for a in answer if a.split("(")[0] in shown) for answer in result["answers"]}, note


def make_llm(args: argparse.Namespace, run: int) -> LLM:
    """LLM from the environment, with the endpoint and model of the command line; the seed is SEED + the run number,
    so that the runs differ when the temperature is above 0 and each run can be repeated (and found in the cache)."""
    llm = LLM.from_env()
    llm.seed += run
    if args.endpoint:
        use_endpoint(llm, ENDPOINTS[args.endpoint])
    if url := getattr(_worker, "base_url", None):  # the key of PROVIDER_API_KEY only for the server of PROVIDER_BASE_URL
        same = url.rstrip("/") == llm.base_url.rstrip("/")
        llm.provider, llm.base_url, llm.api_key = "ollama", url, llm.api_key if same else "ollama"
    llm.model = args.model or llm.model
    return llm


def use_endpoint(llm: LLM, endpoint: dict) -> None:
    """Point the LLM to one of ENDPOINTS."""
    llm.provider, llm.base_url = endpoint["provider"], endpoint["base_url"]
    llm.api_key = os.getenv(endpoint["key"], llm.api_key)


def parallel(items: list, fn, args: argparse.Namespace) -> list:
    """fn on every item, in order of the results: one worker per --base-url (bound to it), else --jobs workers."""
    pending: queue.Queue = queue.Queue()
    for pair in enumerate(items):
        pending.put(pair)
    results = [None] * len(items)
    threads = [threading.Thread(target=worker, args=(url, pending, fn, results)) for url in (args.base_url or [None] * args.jobs)]
    start_and_wait(threads)
    return results


def worker(url: str | None, pending: queue.Queue, fn, results: list) -> None:
    """Take items until none is left, running fn on each (bound to the Ollama server url, when given)."""
    _worker.base_url = url
    while True:
        try:
            index, item = pending.get_nowait()
        except queue.Empty:
            return
        results[index] = guarded(fn, item)


def guarded(fn, item):
    """fn(item), or None, with the error in the log, when it fails (the other items go on)."""
    try:
        return fn(item)
    except Exception:  # noqa: BLE001 - one failed item must not stop its worker
        log.exception("%s failed", item)
        return None


def start_and_wait(threads: list[threading.Thread]) -> None:
    """Start the threads and wait for all of them."""
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()


def summary(records: list[dict], configs: list[str], problems: list[str]) -> str:
    """Markdown: correct instances per configuration and problem, then what the agents did and what it cost."""
    head = ["# tigerASP benchmark", "", f"Model: {records[0]['model'] if records else '-'}. "
            "Cells: correct hidden instances / scored instances, summed over the runs. "
            "The configurations of a problem and run share the same decomposition. These are development results: the "
            "framework was built looking at the scores of these instances.", ""]
    return "\n".join(head + correct_table(records, configs, problems) + criteria_table(records, configs) + activity_table(records, configs)
                     + states_table(records, configs) + runs_table(records, configs)) + "\n"


def criteria_table(records: list[dict], configs: list[str]) -> list[str]:
    """Correct instances per configuration and scoring criterion (CRITERIA): they measure different properties."""
    used = [c for c in CRITERIA if any(r.get("criterion") == c for r in records)]
    if not used:
        return []
    lines = ["", "| configuration | " + " | ".join(used) + " |", "|---|" + "---|" * len(used)]
    for config in configs:
        rows = [r for r in records if r["config"] == config]
        cells = [f"{sum(r['correct'] for r in rows if r.get('criterion') == c)}/{sum(r['total'] for r in rows if r.get('criterion') == c)}" for c in used]
        lines.append(f"| {config} | " + " | ".join(cells) + " |")
    inconclusive = sum(bool(i.get("inconclusive")) for r in records for i in (r.get("instances") or {}).values() if isinstance(i, dict))
    return lines + [""] + [f"- {c}: {CRITERIA[c]}" for c in used] + ([f"- inconclusive instances (not correct): {inconclusive}"] if inconclusive else [])


def states_table(records: list[dict], configs: list[str]) -> list[str]:
    """How the subtasks ended (pipeline.STATES) and the tests run on them, per configuration of tigerASP."""
    keys = [f"subtasks_{state.replace('kept: ', 'kept_').replace(' ', '_')}" for state in STATES]
    rows_of = {c: [r for r in records if r["config"] == c and "accepted" in r] for c in configs}
    if not any(rows_of.values()):
        return []
    lines = ["", "| configuration | accepted runs | " + " | ".join(STATES) + " | tests run | tests not run | specific |", "|---" * (len(STATES) + 5) + "|"]
    for config, rows in rows_of.items():
        if rows:
            total = lambda key: sum(r.get(key, 0) for r in rows)
            lines.append(f"| {config} | {sum(r['accepted'] for r in rows)}/{len(rows)} | " + " | ".join(str(total(k)) for k in keys)
                         + f" | {total('tests_run')} | {total('tests_not_run')} | {total('subtasks_specific')} |")
    return lines


def correct_table(records: list[dict], configs: list[str], problems: list[str]) -> list[str]:
    """Correct instances per configuration and problem."""
    lines = ["| configuration | " + " | ".join(problems) + " | total |", "|---|" + "---|" * (len(problems) + 1)]
    for config in configs:
        cells = [f"{c}/{t}" for c, t in (correct(records, config, p) for p in problems)]
        c, t = correct(records, config)
        lines.append(f"| {config} | " + " | ".join(cells) + f" | **{c}/{t}** |")
        cells = [f"{c}/{t}" for c, t in (correct(records, config, p, hidden=True) for p in problems)]
        c, t = correct(records, config, hidden=True)
        lines.append(f"| {config}, hidden only | " + " | ".join(cells) + f" | **{c}/{t}** |")
    return lines


def correct(records: list[dict], config: str, problem: str | None = None, hidden: bool = False) -> tuple[int, int]:
    """Correct and scored instances of a configuration (on one problem, or all); hidden: only those the framework
    did not see."""
    rows = [r for r in records if r["config"] == config and (problem is None or r["problem"] == problem)]
    prefix = "hidden_" if hidden else ""
    return sum(r.get(prefix + "correct", 0) for r in rows), sum(r.get(prefix + "total", 0) for r in rows)


def activity_table(records: list[dict], configs: list[str]) -> list[str]:
    """What the agents did and what it cost, per configuration."""
    lines = ["", "| configuration | runs | VERIFIED | subtasks ok | first try | templates used | "
             "avg attempts | composer fixes | avg LLM calls | avg tokens | avg seconds |", "|---" * 11 + "|"]
    return lines + [activity_row(config, rows) for config in configs if (rows := [r for r in records if r["config"] == config])]


def activity_row(config: str, rows: list[dict]) -> str:
    """One row of the activity table."""
    total = lambda key: sum(r[key] for r in rows)
    subtasks = total("subtasks") or 1
    return (f"| {config} | {len(rows)} | {sum(r['outcome'] == 'VERIFIED' for r in rows)} | "
            f"{total('subtasks_ok')}/{subtasks} | {total('first_try')}/{subtasks} | {total('templates_used')} | "
            f"{total('attempts') / len(rows):.2f} | {total('composer_fixes')} | "
            f"{total('llm_calls') / len(rows):.1f} | {total('tokens') / len(rows):.0f} | {total('seconds') / len(rows):.0f} |")


def runs_table(records: list[dict], configs: list[str]) -> list[str]:
    """Every run, with its result on each instance."""
    lines = ["", "## Runs", "", "| problem | run | configuration | correct | outcome | per instance (got / expected) |", "|---|---|---|---|---|---|"]
    for r in sorted(records, key=lambda r: (r["problem"], r["run"], configs.index(r["config"]))):
        detail = ", ".join(f"{n}: {s['got']}/{s['expected']}{' ✔' if s['correct'] else ''}" for n, s in r["instances"].items())
        lines.append(f"| {r['problem']} | {r['run']} | {r['config']} | {r['correct']}/{r['total']} | {r['outcome']} | {detail} |")
    return lines


def main() -> None:
    """Entry point."""
    faulthandler.register(signal.SIGUSR1, all_threads=True)  # kill -USR1 <pid>: the stack of every thread, on stderr
    args = parser_with(__doc__, OPTIONS).parse_args()
    load_dotenv(args.env or env_file())
    if args.no_stream:
        os.environ["LLM_STREAM"] = "0"  # every LLM of the runs (make_llm: LLM.from_env)
    problems = load_problems()
    if args.list:
        return print(listing(problems))
    chosen_problems, chosen_configs = chosen(args, problems)
    text = run_all(problems, chosen_problems, chosen_configs, args, out := new_output(args.label))
    print(f"{text}\nOutput in {out}")


if __name__ == "__main__":
    main()
