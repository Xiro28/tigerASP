# tigerASP

tigerASP writes ASP encodings for clingo from the text of a combinatorial problem and a few instances. One LLM agent
works in the folder of the problem, driven by a small state machine; every run of its code on the seen instances
decides the next step. The design, its corrections and the results are in [docs/v6.md](docs/v6.md); the
implementation step by step, with real excerpts, in [docs/pipeline.md](docs/pipeline.md) (in Italian, for the web
page: [docs/come_funziona.md](docs/come_funziona.md)).

```
ANALYZE ─► PLAN (the problem in plain words) ─► WRITE ─► run on the instances
   correct: DONE
   clingo error: WRITE again (ERROR_FIXES=3 in a row), not an attempt
   wrong or too slow: attempt F<n> ─► DIAGNOSE (the cause, the rules to change) ─► WRITE (only those rules)
   after MAX_ATTEMPTS=10: STOP, with the best encoding (most seen instances right)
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

Older versions are in branches: `v1` (the fixed pipeline of decomposer, writers and composer), `v2` (the same steps
without the loop), `v3` (one agent in one loop), `v4` (the first state machine), `v4c` (tag `v4c-freeze`).

## Repository

| folder | what it holds |
|---|---|
| `benchmarks/test/` | the 18 problems used while building tigerASP |
| `benchmarks/validazione/` | 18 problems never used while building it (LPCP 2020, 2023, 2024, 2025); its README says how they were made and checked |
| `benchmarks/tools/` | the scripts that built the test set (`test/`); the import of the examples' answers from the LPCP statements (`import_examples.py`); the reference encodings of the validation set and the scripts that check it (`validazione/`) |
| `core/`, `support/`, the files at the top | the code (below) |
| `docs/` | the documentation |
| `tests/` | the tests |
| `results/` | the runs (not in git) |

## Code

| file | role |
|---|---|
| `cli.py` | the command line, `tiger COMMAND` (typer and rich): the agent's commands, bench, chat, debugger, and ping, templates, template, expand, status, show (below) |
| `run.py` | the agent's commands on a folder (solve, code, run), the settings they share, the check of the servers |
| `bench.py` | the benchmark: a folder per problem (problem text, example, 2 seen instances), `solve`, scoring on every instance |
| `screen.py`, `support/blocks.py`, `support/panels.py`, `support/highlight.py` | the screen of `tiger solve` and `tiger code` at a terminal (Textual, from Alviano's tiger): the work as it happens, the panels, the box for the notes to the model; its blocks, its panels, the colours of ASP |
| `chat.py` | the console in the terminal (curses), in two panes: commands on the left (`cd`/`ls` through the folders, the agent's commands on the folder you are in, `cmd` for the shell, `set`/`load`/`env` for the environment variables), on the right what the agent does |
| `debugger.py`, `debugger.html` | the web page (it only shows): run graph, history, live view, "Come funziona" |
| `baseline.py` | the model alone, one question and one answer: what the agent is measured against (`tiger bench -c baseline`) |
| `benchmarks/tools/campaign.py` | many benchmarks on many GPUs from one queue, up to a deadline; it goes on from where it was stopped |
| `agent.py` | the loop: the classes of the tool calls (with `next_step`), decide (the task of a step), the execution of a call (`cat`, `grep`, `echo`, `search_parts`, `clingo`, `search_templates`), the loop of a step, the tables of the moves and the state machine of the code, the correction by the runs, the best encoding kept, the hidden templates left out |
| `core/portions.py` | the rules of an encoding that ground most, with what they read and what the rest needs of them: told to GROUND |
| `core/folder.py` | the problem folder: its layout, encodings, runs, failures, portions, conversations, history |
| `support/runner.py` | runs an encoding on the instances, checks the answers, counts the ground rules by origin and by rule of the encoding (AST, with lines); when it is UNSAT but must have answer sets, the constraints without which it has one, and what each lacks (the atoms it needs never derived, what their rules read) |
| `core/blame.py` | how a constraint comes to be violated, from its atoms back to the choices, in a few lines, without the LLM: DEBUG reads it |
| `core/explosion.py` | where a grounding that was stopped grows, from the heaviest predicate back to what its rule reads, without the LLM: GROUND reads it |
| `core/shrink.py` | how to write again the rules that ground too much, from their form (AST), without the LLM: GROUND reads it |
| `support/progress.py` | the progress events of a run (the page) |
| `core/templater.py` | expansion of `__apply_template__` calls of the library, one by one, with the origin of every predicate |
| `core/causes.py` | why some code gives nothing or does not run, from its AST and the atoms of its grounding, without the LLM: lowercase names written for variables, conditions no atom matches, predicates without rules or never true, unsafe variables |
| `core/syntax.py` | why clingo refuses a rule (syntax error), from its words, without the LLM: what it has that clingo has not, and how to write it |
| `core/cnl.py` | each rule of an encoding in words (controlled natural language), from the parsed code, without the LLM: DEBUG reads it, with the same sentences as `clingo.md` |
| `core/fsm.py` | the state machine: states with an action and the states they may go to; a move elsewhere is an error |
| `support/heat.py` | the heat of an encoding: how many times each part changed in the encodings of its phase before it (AST) |
| `support/stats.py` | the statistics of a run of the benchmark: tokens read and generated, context pressure, seconds per step, the portions told to GROUND |
| `support/workers.py` | the LLM servers (one problem per worker at a time) from a JSON file |
| `core/validate.py`, `core/asp.py` | clingo checks and runs with limits |
| `core/llm.py` | LLM calls (Ollama or OpenAI-compatible, structured output) |
| `core/template_search.py`, `core/library/` | the library of templates (dumbo-asp's, `@dumbo/`; the supplementary ones from ASP textbooks, `@lib/`: modules, and composite patterns made of them), what each does in plain words for PLAN (`plain.yaml`), its search by embeddings and by words, the hidden templates (`HIDE_TEMPLATES`, `.hide_templates`) |
| `core/prompts/` | the prompts: `agent/`, `clingo.md` (with `CNL=on`; `clingo_plain.md` without, the default) |

## The problem folder

```
problem.md, instances/<name>.lp, .expected  the inputs (never written by the agent); .possible: one valid output among many
notes/direct.md                             the plan, written by the agent
encodings/encoding_K.lp, encoding_K.json    the encodings, numbered from 1, and what each tried
runs/encoding_K.json                        per instance: outcome, seconds, ground rules, by origin, the heaviest rules of the encoding (with their lines); unsat: the constraints that make it UNSAT, with what they lack and how they come to be violated; explosion: where a stopped grounding grows
runs/encoding_K.lp                          the program that ran: the encoding with its templates expanded as they were then
kept.json                                   {"encoding": K}: the encoding the round ends with (the best)
failures.json                               [{"id": "F1", "phase", "encoding", "text"}]
portions/P<n>.json                          the rules that ground most: encoding, instances, heaviest rules, lines, code, inputs, outputs
conversations/NNN_step.json                 every conversation (not shown to the agent)
history.jsonl, live.jsonl, running.json     commands and actions, LLM progress, the running command (for the page)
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
cp .env.example .env      # or reuse agentic-asp-solver/.env (used when tigerASP/.env is missing)
tiger ping                                   # the LLM servers: model, context loaded, thinking, the embedder
tiger solve results/agent/<folder>
tiger run results/agent/<folder> --encoding-n 2
tiger status results/agent/<folder>          # every encoding and how it ran, the rules that ground most
```

At a terminal `tiger solve` and `tiger code` open **the screen**: each step with its work under it, the reasoning as it
comes, every tool call and every encoding on a line coloured by how it came back (a click, or `e` for all, shows it whole).
What you write in the box at the bottom reaches the model at its next turn. Keys: `x` instances, `s` steps, `p` plan,
`f` files, `m` time, `l` calls, `t` tokens, `?` all of them; ctrl+c stops before the next turn, twice at once. When the
round ends, `q` leaves and prints the record on the terminal. `--plain`, or an output that is not a terminal (bench, the
console), gives the log instead; with the screen the log goes to the folder's `terminal.log`.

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

The LLM server: with `PROVIDER_BASE_URL` not set, the local Ollama (`http://localhost:11434`), when it answers; when it does not, the command stops and says so. An external Ollama server is `PROVIDER_BASE_URL` (its URL, without `/v1`) and `PROVIDER_API_KEY` (sent as a Bearer key); an OpenAI-compatible endpoint is `PROVIDER=openai` with its `/v1` URL. `.env.example` shows the three, and every other variable with its default. Before it starts, the console and every command check the servers: each LLM server must answer and have its model (`MODEL_NAME`), and the server of the template search (`EMBED_URL`, default the LLM's) its embedder (`EMBED_MODEL`); when one lacks, tigerASP does not start and says what is missing.

A folder needs `problem.md` and the instances in `instances/` (`*.lp`, with `.expected` when known, or `.possible`, one valid output among many). The console makes one from a benchmark problem with `new PROBLEM`.

## Console

```bash
tiger chat [FOLDER] [--workers FILE] [--model NAME]   # starts in FOLDER, else where it is launched
```

The screen has two panes. Every line stays on one row; what does not fit is cut.

- **Left: the console.**
  - `cd`, `ls`, `pwd` move through the folders as in a shell. `ls` marks a problem's folder with ★ and its status.
  - `solve`, `code` and `run [K]` run `tiger solve` (and so on) on the folder you are in, in the background, so you can keep typing. `stop` or Ctrl-C stops the command.
  - `cmd COMMAND` runs a shell command there, with its output in the console.
  - `problem_list` lists the benchmark problems, and `new PROBLEM` makes a folder from one of them and goes there; for a problem not in the list, `cd` into its folder (one with problem.md). The console says so when it starts.
  - `set NAME=VALUE`, `load FILE` (the variables of an env file) and `unset NAME` choose the environment variables of the commands of the session. `env [TEXT]` lists every variable the agent reads, with its value now and where it comes from (set, the file loaded, environment, `.env`, default); secrets are hidden.
  - `help` opens on the whole screen, from the top, as `man` does (↑ ↓ PgUp PgDn space to move, q to close): the commands and keys, then every environment variable that changes the framework, read from the code: `NAME=default  meaning`, one per line. Keys: Tab completes, ↑ ↓ go through the commands typed, PgUp/PgDn scroll the console, Shift-PgUp/PgDn or Alt-↑/↓ scroll the log.
- **Right: the log.** The steps, tools, encodings, portions and runs of the folder of the command running, else of the folder you are in; a benchmark's run folder can be followed too. Its header says the state of the state machine (`direct: WRITE`); under it, when the pane is wide and tall enough, the state machine is drawn: the state now highlighted, the ones the encoding went through in green. The bottom line says what the LLM is doing now. When a command ends, its report appears here.
- **Ending.** `quit` or Ctrl-D ends the console; a command running goes on in the background.

## Benchmark

```bash
tiger bench --list                                   # the problems of both sets, and the configurations
tiger bench -p hashi -c agent --label smoke          # one problem
tiger bench --workers workers.json --label test      # every problem of the test set
tiger bench --workers workers.json --label validazione \
  -p aquarium,area_fifty_won,campus_fence,city_lifelines,difference_game,discrete_tomography,exercise_grid,fence_for_fans,gates_to_truth,leaper_tours,masyu,nine_cells,remote_lights,shingoki,stitches,street_builder,tapa,tile_them_all
```

Without `--problems` the bench runs the test set; problems of the validation set run when they are named. The runs of
docs/v6.md used `THINK=low TEMPERATURE=0.6 SEED=0 MAX_ATTEMPTS=10` with `--model qwen3.8:27b` (and `ADAPTIVE=on`, now the
only behaviour: the flag is gone).

Every run gets a folder with the problem text, the example and the seen instances; the hidden instances score it at
the end. `workers.example.json` shows the workers file (a token written `"$LAIA_API_KEY"` is read from the
environment). Results go to `results/bench/<time>-<label>/`: `summary.md`, `runs.jsonl`, and the folder of every run,
which the page opens like any other. Each run folder has `usage.jsonl`: one record per LLM call, tool and run of code,
tagged with its piece of code and step. `summary.md` ends with "Statistics": tokens read and generated, the largest
prompt against the context window, the seconds of each step, and the portions told to GROUND. Never run two benchmarks on
the same server: they slow each other down and the times are no longer comparable.

## Web page

```bash
tiger debugger               # http://0.0.0.0:8502, token WEB_TOKEN
```

- The page only shows: commands are given from the console (`tiger chat`).
- The option bar chooses the collection (single runs or a benchmark) and the run, and shows the benchmark's summary.
- The graph shows what the agent did in order: problem, encodings and the portions told to GROUND (folders of older versions also show their votes, decomposition and subtasks). A click opens a node: code, its heatmap (how many times each part changed in the encodings of its phase before it, through the AST), per-instance run with ground rules by origin, attempts, conversations.
- The left column is the live history of commands and actions, with what the LLM is doing now.

## Settings (`.env`)

| what | variables |
|---|---|
| LLM | `PROVIDER`, `MODEL_NAME`, `PROVIDER_BASE_URL` (not set: the local Ollama, when it answers), `PROVIDER_API_KEY`, `TEMPERATURE` (0.6), `TOP_P` (0.95), `TOP_K` (20), `SEED`, `THINK` (the reasoning of every turn of the agent; high), `NUM_CTX` (131072), `LLM_TIMEOUT`, `MAX_TOKENS` (tokens of an answer, reasoning included; 0, the default: no limit, only `LLM_TIMEOUT`), `THINK_LIMIT` (tokens of reasoning of a turn of WRITE, DEBUG and GROUND, then it answers; 8192, 0 no limit) |
| agent | `TOOL_CALLS` (tool turns per step, 24), `LOOK_RUNS` (runs of clingo in DIAGNOSE, 6), `TRIES` (programs run with clingo in a step that do no better, then the best one is its answer, 8), `MAX_ATTEMPTS` (failed attempts, then STOP, 10), `TIME_LIMIT` (minutes on a problem: the step in progress answers at once, then STOP; 60, 0 none), `HIDE_TEMPLATES` (templates the agent neither sees nor applies; none) |
| template search | `EMBED_MODEL` (default `qwen3-embedding:8b`), `EMBED_URL` (default: the LLM's server), `TEMPLATE_SIMILAR` (0.6: the least cosine of a template proposed) |
| more | `ERROR_FIXES`, `TOOL_GROUND`, `TOOL_SOLVE`, `RESULT_CHARS`, `CAT_CHARS`, `LLM_STREAM`: the console's `help` lists them all, with default and meaning |
| page | `WEB_TOKEN` |

## Tests

```bash
python -m pytest tests
```
