# tigerASP

tigerASP writes ASP encodings for clingo from the text of a combinatorial problem and a few instances. One LLM agent
works in the folder of the problem, driven by a small state machine; every run of its code on the seen instances
decides the next step.

```
ANALYZE ─► PLAN (the problem in plain words) ─► WRITE ─► run on the instances
   correct: DONE
   clingo error: WRITE again (ERROR_FIXES=3 in a row), not an attempt
   wrong or too slow: attempt F<n> ─► DIAGNOSE (the cause, the rules to change) ─► WRITE (only those rules)
   minutes up (or MAX_ATTEMPTS failed attempts, when set): STOP, with the best encoding (most seen instances right)
```

- **Messages.** Each message of the agent is one JSON object under a schema the server enforces as a grammar: a tool
  call (`{"tool": "cat", "next_step": "ANALYZE", "path": ...}`) or the answer (`{"tool": "answer", "next_step": ...,
  "strategy": ..., "code": ...}`). The schema of each turn has only the steps that can follow.
- **Steps.** ANALYZE reads the folder; PLAN explains the problem in plain words in `notes/direct.md` (neither
  is told of ASP or code) and names the library's templates that solve its parts, shown to it as parts already solved, in
  words; WRITE applies them and finds others with `search_templates`; only WRITE writes code. It ends when a whole program is right on an instance or too slow, and the program is run on all. After a failed attempt DIAGNOSE, from a clean history, says which rules to change and what they must say; WRITE writes only those, and the framework puts them in the encoding.
  The task of a step holds its procedure.
- **Runs.** The framework runs every encoding on the seen instances and checks the answers: the expected atoms must
  be the only answer set on the output (optimal, when the encoding optimizes), an expected UNSAT must be UNSAT, and an
  instance with many answers is judged by the problem's checker. The best encoding is kept.


## This branch: Python first

Before the encoding, the model solves the problem in Python, with a backtracking search (`solve`) and one function for each condition of the
problem (`CONDITIONS`). The program runs on the seen instances and is judged like an encoding: by the expected output or by the checker. From a
right output the framework makes others that break a condition, and uses them to try the pieces of the ASP encoding one by one: the tool
`check_piece` says whether the rules of a condition accept the right output and refuse those that break it. The same outputs are tried on a whole
encoding that is wrong. The final answer is still the ASP encoding: the Python program is only a reference (`core/python_first.py`).

`PYTHON_FIRST=off` gives the agent without this step (`no_python` in the ablations); `PYTHON_ANSWERS` (4), `PYTHON_MINUTES` (8) and
`PYTHON_SECONDS` (60) limit it. The program runs in a process apart, with few modules and limits of time and memory: a barrier against
mistakes, not a sandbox against hostile code. The conditions are written by the model, and nothing proves that they are complete. This branch has not been
measured against the agent without this step yet.

## Repository

| folder | what it holds |
|---|---|
| `benchmarks/test/` | the 18 problems used while building tigerASP |
| `benchmarks/validazione/` | 18 problems never used while building it (LPCP 2020, 2023, 2024, 2025); its README says how they were made and checked |
| `benchmarks/tools/` | the scripts that built the test set (`test/`); the import of the examples' answers from the LPCP statements (`import_examples.py`); the reference encodings of the validation set and the scripts that check it (`validazione/`) |
| `core/`, `support/`, the files at the top | the code (below) |
| `tests/` | the tests |
| `results/` | the runs (not in git) |

## Code

| file | role |
|---|---|
| `cli.py` | the command line, `tiger COMMAND` (typer and rich): the agent's commands, bench, and ping, templates, template, expand, status, show (below) |
| `run.py` | the agent's commands on a folder (solve, code, run), the settings they share, the check of the servers |
| `session.py` | the attempts of a command: each a process of its own, killed when its minutes are up; the strategy it leaves |
| `core/convert.py`, `core/conversion_run.py` | `tiger convert`: instances written as in the statement to ASP facts, before the agent |
| `bench.py` | the benchmark: a folder per problem (problem text, example, 2 seen instances), `solve`, scoring on every instance |
| `screen.py`, `support/blocks.py`, `support/panels.py`, `support/highlight.py` | the screen of `tiger solve` and `tiger code` at a terminal (Textual, from Alviano's tiger): the work as it happens, the panels, the box for the notes to the model; its blocks, its panels, the colours of ASP |
| `benchmarks/tools/ablation.py` | the ablations, one benchmark after the other, and their comparison with the full version |
| `benchmarks/tools/campaign.py` | many benchmarks on many GPUs from one queue, up to a deadline; it goes on from where it was stopped |
| `agent.py` | the loop: the classes of the tool calls (with `next_step`), decide (the task of a step), the execution of a call (`cat`, `grep`, `echo`, `search_parts`, `clingo`, `search_templates`), the loop of a step, the tables of the moves and the state machine of the code, the correction by the runs, the best encoding kept, the hidden templates left out |
| `core/portions.py` | the rules of an encoding that ground most, with what they read and what the rest needs of them: told to DIAGNOSE |
| `core/folder.py` | the problem folder: its layout, encodings, runs, failures, portions, conversations, history |
| `support/runner.py` | runs an encoding on the instances, checks the answers, counts the ground rules by origin and by rule of the encoding (AST, with lines); when it is UNSAT but must have answer sets, the constraints without which it has one, and what each lacks (the atoms it needs never derived, what their rules read) |
| `core/blame.py` | how a constraint comes to be violated, from its atoms back to the choices, in a few lines, without the LLM: DIAGNOSE reads it |
| `core/explosion.py` | where a grounding that was stopped grows, from the heaviest predicate back to what its rule reads, without the LLM: DIAGNOSE reads it |
| `core/shrink.py` | how to write again the rules that ground too much, from their form (AST), without the LLM: DIAGNOSE reads it |
| `support/progress.py` | the progress events of a run (the screen, `live.jsonl`, `progress.jsonl`) |
| `core/templater.py` | expansion of `__apply_template__` calls of the library, one by one, with the origin of every predicate |
| `core/causes.py` | why some code gives nothing or does not run, from its AST and the atoms of its grounding, without the LLM: lowercase names written for variables, conditions no atom matches, predicates without rules or never true, unsafe variables |
| `core/syntax.py` | why clingo refuses a rule (syntax error), from its words, without the LLM: what it has that clingo has not, and how to write it |
| `core/fsm.py` | the state machine: states with an action and the states they may go to; a move elsewhere is an error |
| `support/stats.py` | the statistics of a run of the benchmark: tokens read and generated, context pressure, seconds per step, the portions told to DIAGNOSE |
| `support/workers.py` | the LLM servers (one problem per worker at a time) from a JSON file |
| `core/validate.py`, `core/asp.py` | clingo checks and runs with limits |
| `core/llm.py` | LLM calls (Ollama or OpenAI-compatible, structured output) |
| `core/template_search.py`, `core/library/` | the library of templates (dumbo-asp's, `@dumbo/`; the supplementary ones from ASP textbooks, `@lib/`: modules, and composite patterns made of them), what each does in plain words for PLAN (`plain.yaml`), its search by embeddings and by words, the hidden templates (`HIDE_TEMPLATES`, `.hide_templates`) |
| `core/prompts/` | the prompts: `agent/` (the small ones, put into the others or sent alone, in `agent/parts/`), `clingo_syntax.md` |

## The problem folder

```
problem.md, instances/<name>.lp, .expected  the inputs (never written by the agent); .possible: one valid output among many
notes/direct.md                             the plan, written by the agent
encodings/encoding_K.lp, encoding_K.json    the encodings, numbered from 1, and what each tried
runs/encoding_K.json                        per instance: outcome, seconds, ground rules, by origin, the heaviest rules of the encoding (with their lines); unsat: the constraints that make it UNSAT, with what they lack and how they come to be violated; explosion: where a stopped grounding grows
runs/encoding_K.lp                          the program that ran: the encoding with its templates expanded as they were then
kept.json                                   {"encoding": K}: the encoding the round ends with (the best)
failures.json                               [{"id": "F1", "phase", "encoding", "text"}]
strategies/strategy_N.md                    what attempt N did: how it ended, the strategy of its encoding, what it tried, its plan
portions/P<n>.json                          the rules that ground most: encoding, instances, heaviest rules, lines, code, inputs, outputs
conversations/NNN_step.json                 every conversation (not shown to the agent)
history.jsonl, live.jsonl, running.json     commands and actions, LLM progress, the running command
.hide_templates                             templates the agent neither sees nor applies, one per line (not shown to the agent)
```

## Install

Python 3.13 or later (dumbo-asp needs it; without one: `uv python install 3.13`, then `poetry env use` its path).

```bash
poetry install --with bench,dev   # the dependencies and the command tiger; bench: the contest checkers, dev: the tests
poetry shell                      # or prefix each command with: poetry run
tiger --help                      # without installing: python cli.py --help
```

## Run

```bash
ollama pull qwen3.8:27b && ollama pull qwen3-embedding:8b   # the default model, and the embedder of the template search
cp .env.example .env      # or reuse agentic-asp-solver/.env (used when tigerASP/.env is missing)
tiger ping                                   # the LLM servers: model, context loaded, thinking, the embedder
tiger solve results/agent/<folder> --minutes 30             # one attempt of 30 minutes (default 60)
tiger solve results/agent/<folder> --minutes 20 --n-step 3  # up to 3 attempts of 20 minutes
tiger run results/agent/<folder> --encoding-n 2
tiger status results/agent/<folder>          # every encoding and how it ran, the rules that ground most
```

An attempt (`--minutes X`: 20, 30, 40, 60 or any other number) is a session, a process of its own. When its minutes are up it is
killed, with the clingo it runs, wherever it is. Then, without the model, what it wrote last is run on the instances (this comes
on top of the minutes), the best encoding is kept and printed, and `strategies/strategy_N.md` says how the attempt ended, the
strategy of the encoding, what was tried and the plan. An attempt ends before its minutes when an encoding is right on the
instances of the folder; the failed encodings have no limit, unless `MAX_ATTEMPTS` sets one.

With `--n-step Y` (also `-n-step=Y`) there are up to Y attempts, until one is right. A new one remembers nothing: it reads the
folder (the problem, the strategies, the encodings and their runs), then its plan says how to proceed, from the best encoding or
from a new one. `tiger solve` given again on the folder does the same.

At a terminal `tiger solve` and `tiger code` open **the screen**: each step with its work under it, the reasoning as it
comes, every tool call and every encoding on a line coloured by how it came back (a click, or `e` for all, shows it whole).
What you write in the box at the bottom reaches the model at its next turn. Keys: `x` instances, `s` steps, `p` plan,
`f` files, `m` time, `l` calls, `t` tokens, `?` all of them; ctrl+c stops before the next turn, twice at once. When the
round ends, `q` leaves and prints the record on the terminal. `--plain`, or an output that is not a terminal (bench), gives the log instead; with the screen the log goes to the folder's `terminal.log`.

The commands that look and check, without the agent:

| command | what it gives |
|---|---|
| `tiger ping [--model M] [--workers FILE]` | each LLM server: its model, its settings (think, sampling, context, answer limit), the context the model is loaded with now, whether it can think; then whether every server and the embedder are there (exit 2 when not) |
| `tiger templates [--search WORDS] [--folder F]` | the templates the agent may apply, or the closest to the keywords as `search_templates` gives them; the hidden ones named apart |
| `tiger template NAME` | one template: description, predicates read and defined, source, tests, code |
| `tiger expand FOLDER [-k K] [-o FILE]` | an encoding (default: the one kept) with its templates expanded: plain ASP for clingo |
| `tiger status FOLDER` | the command running, every encoding (step, outcome, instances right, templates, strategy), the rules that ground most |
| `tiger show FOLDER [-k K]` | problem.md, the instances with what they must give, an encoding and the report of its run |

Hidden templates: `HIDE_TEMPLATES` (names or glob patterns, comma-separated: `@dumbo/*Latin*,@lib/reachability`) and
the folder's `.hide_templates` (one per line; the benchmark writes it from `hide_templates` in a problem's
`meta.yaml`) name templates the agent neither finds (search, PLAN) nor applies (an encoding or a clingo call that
applies one does not run: "the template ... is hidden in this problem: write what it does instead"). None by default.

The LLM server: with `PROVIDER_BASE_URL` not set, the local Ollama (`http://localhost:11434`), when it answers; when it does not, the command stops and says so. An external Ollama server is `PROVIDER_BASE_URL` (its URL, without `/v1`) and `PROVIDER_API_KEY` (sent as a Bearer key); an OpenAI-compatible endpoint is `PROVIDER=openai` with its `/v1` URL. The agent works the same way on both: the answers are streamed, and
the reasoning stops at `THINK_LIMIT` tokens or at the first rule it drafts. An OpenAI-compatible server has to send the reasoning apart
from the answer (`reasoning_content` or `reasoning`; vLLM: `--reasoning-parser`): one that hides it cannot be stopped. A server that
refuses `top_k`, `chat_template_kwargs` (reasoning off) or `stream_options` is asked again without them, and the log says so. With `PROVIDER=openai`,
`EMBED_URL` must name an Ollama server. `.env.example` shows the three, and every other variable with its default. Before it starts, every command checks the servers: each LLM server must answer and have its model (`MODEL_NAME`), and the server of the template search (`EMBED_URL`, default the LLM's) its embedder (`EMBED_MODEL`); when one lacks, tigerASP does not start and says what is missing.

**Instances that are not ASP facts.** `tiger convert FOLDER`, given before `tiger solve`, takes the instances as the statement describes them (`instances/NAME.in`, and
`NAME.out`, one valid output, when known). The model alone proposes the predicates and writes the conversions in Python; they run in a process of their own (few modules, no
files, limits of time and memory) and their errors go back to the model, up to 4 times. Then it writes the facts (`NAME.lp`), the known outputs as atoms (`NAME.possible`), `conversion.py` (its `answer` turns
the atoms of a solution into the output of the statement) and, at the end of `problem.md`, the predicates. This is the only Python the model writes: the agent writes only ASP. The benchmark does not use it.

A folder needs `problem.md` and the instances in `instances/` (`*.lp`, with `.expected` when known, or `.possible`, one valid output among many). `tiger bench -p PROBLEM` makes one from a benchmark problem, and solves it.

## Benchmark

```bash
tiger bench --list                                   # the problems of both sets, and the configurations
tiger bench -p hashi -c agent --label smoke          # one problem
tiger bench -p hashi --minutes 30 --n-step 2         # up to 2 attempts of 30 minutes
tiger bench --workers workers.json --label test      # every problem of the test set
tiger bench --workers workers.json --label validazione \
  -p aquarium,area_fifty_won,campus_fence,city_lifelines,difference_game,discrete_tomography,exercise_grid,fence_for_fans,gates_to_truth,leaper_tours,masyu,nine_cells,remote_lights,shingoki,stitches,street_builder,tapa,tile_them_all
```

Without `--problems` the bench runs the test set; problems of the validation set run when they are named.

In `beer_jugs` the sequence must be a longest one (`optimum.txt`): the contest accepted any valid sequence, also the empty one, so its
scores from before 2026-12-26 cannot be compared.

Every run gets a folder with the problem text, the example and the seen instances; the hidden instances score it at
the end. `workers.example.json` shows the workers file (each server is an Ollama, or any compatible API with `"provider": "openai"`; a token written `"$LAIA_API_KEY"` is read from the
environment). Results go to `results/bench/<time>-<label>/`: `summary.md`, `runs.jsonl`, and the folder of every run. Each run folder has `usage.jsonl`: one record per LLM call, tool and run of code,
tagged with its piece of code and step. `summary.md` ends with "Statistics": tokens read and generated, the largest
prompt against the context window, the seconds of each step, and the portions told to DIAGNOSE. Never run two benchmarks on
the same server: they slow each other down and the times are no longer comparable.

### Ablations

```bash
python benchmarks/tools/ablation.py run      # 11 configurations x 6 problems x 5 rounds, 30 minutes a run; the same command on more GPUs shares the work
python benchmarks/tools/ablation.py status   # the results so far, each ablation against the full version, with the 95% margin
python benchmarks/tools/ablation.py effects  # what each part changes on each problem, and how the runs fail there
```

`full` is compared with four versions, each without one part: `no_planning` (`PLANNING=off`: no ANALYZE and no PLAN), `no_templates` (`TEMPLATES=off`: no
library), `no_hints` (`AST_HINTS=off`: none of what the framework finds in the code of an error, a wrong answer or a heavy grounding) and
`no_trials` (`TRIALS=off`: the programs the model tries are neither checked nor saved). Three more say what the
parts are worth together: `all_off` has the four switches off, and leaves the agent with its loop (WRITE, the run on the instances, DIAGNOSE) and clingo;
`model_only` has no agent (`tiger bench -c model`): one question with the problem and the same instances, one answer, which may take all the minutes
of the run; no tools, no syntax reminder, no corrections; `model_syntax` is the same with the clingo reminder the agent has, and tells what knowing the syntax is worth from what the loop is.
A part that another one makes up for shows only in `all_off`.

Three more take the loop apart, with the minutes of the agent: the question of `model_syntax` is asked until an encoding is right on the seen instances,
and the best one is kept. `retry`: independent answers, the model is told nothing; `fix_errors`: it reads the errors of clingo and corrects;
`fix_answers`: it reads the wrong results too. What is too slow is told only to the agent, which also has the tools.

`effects` gives, problem by problem, the points each part adds or takes (paired by round, with an exact sign-flip test, corrected for the number of cells),
whether a part changes anything on any problem, in how many runs of `full` each part did something, and how the instances end: right, wrong, too slow, no program that runs. A problem needs at least
6 rounds to show an effect: with 3 the test cannot give less than 0.25. What it suggests has to be confirmed on new seeds: rounds 11 to 30 are kept for that.

In a round every configuration does every
problem once with the same seed. The runs are a queue on the disk: workers can be added, stopped and killed at any time, and only the runs they were
at are made again. A run in which the server gave nothing is not counted, and is done again. One in which the model repeats itself until Ollama stops it counts as a failure. `--help` has the options.

On a cluster with SLURM, on the login node:

```bash
bash benchmarks/tools/slurm/setup.sh                       # once: a conda environment, Ollama without root, the models
python benchmarks/tools/ablation.py watch --workers 4      # in a tmux: up to 4 GPUs, each as soon as it is free
```

`watch` keeps the jobs (`benchmarks/tools/slurm/ablation.sbatch`) in the queue of SLURM and replaces those that are killed. A job has 10 cores (`--max-cpus 40`: no more than 40
in all, that is 4 jobs; `--cores 5`: 5 a job, which scores a run before it starts the next one, so the GPU waits) and
frees its GPU as soon as no run is left for it, and at the end `watch` cancels the jobs still waiting. To free everything before the end, stop `watch`
(Ctrl-C) and give `ablation.py stop`, with the same `--name`: only the runs at work are lost, and the next `watch` makes them again.

## Settings (`.env`)

| what | variables |
|---|---|
| LLM | `PROVIDER`, `MODEL_NAME` (`qwen3.8:27b`; this and `TEMPERATURE` are not read from agentic-asp-solver's `.env`), `PROVIDER_BASE_URL` (not set: the local Ollama, when it answers), `PROVIDER_API_KEY`, `TEMPERATURE`, `TOP_P`, `TOP_K` (not set: the sampling advised for the family of the model, `SAMPLING` in `core/llm.py`: qwen 0.6, 0.95, 20; gpt-oss 1.0, 1.0; any other model: that of its server), `SEED`, `THINK` (the reasoning of the turns of the agent; high), `THINK_APART` (the reasoning asked apart, without the JSON schema, then the answer under it; auto, the default: when a question at the start finds that the model does not reason under a schema; 1 always, 0 never), `THINK_ANALYZE` (reasoning in ANALYZE too; off, the default: that step answers at once), `NUM_CTX` (131072), `LLM_TIMEOUT`, `MAX_TOKENS` (tokens of an answer, reasoning included; 0, the default: no limit, only `LLM_TIMEOUT`), `THINK_LIMIT` (tokens of reasoning of a turn of WRITE and DIAGNOSE, then it answers; 8192, 0 no limit) |
| agent | `TOOL_CALLS` (tool turns per step, 24), `LOOK_RUNS` (runs of clingo in DIAGNOSE, 6), `TRIES` (programs run with clingo in a step that do no better, then the best one is its answer, 8), `MAX_ATTEMPTS` (failed attempts, then STOP; 0, the default: no limit, only the time), `TIME_LIMIT` (minutes of an attempt when `--minutes` is not given; 60, 0 none), `HIDE_TEMPLATES` (templates the agent neither sees nor applies; none) |
| template search | `EMBED_MODEL` (default `qwen3-embedding:8b`), `EMBED_URL` (default: the LLM's server), `TEMPLATE_SIMILAR` (0.6: the least cosine of a template proposed) |
| more | `ERROR_FIXES`, `TOOL_GROUND`, `TOOL_SOLVE`, `RESULT_CHARS`, `CAT_CHARS`, `LLM_STREAM`: in `.env.example`, with default and meaning |

## Tests

```bash
python -m pytest tests
```
