# tigerASP

tigerASP writes ASP encodings for clingo from the text of a combinatorial problem. Version 4 (branch `main`; the first v4 in branch `v4`) is version 3 on a state machine, where the difficulty of the plan decides direct or decomposed, and the best encoding is kept; version 3 (branch `v3`) is **one agent** in one loop (`agent.py`): an LLM with tools that works in the folder of a problem, every message a JSON call with the step it wants next. The folder is its only state. Version 2, the same steps without the loop, is in branch `v2`; version 1, the fixed pipeline of decomposer, writers and composer, in branch `v1`.

The implementation, step by step with real excerpts, is [docs/pipeline.md](docs/pipeline.md); the same in Italian, for the web page, is [docs/come_funziona.md](docs/come_funziona.md).

```
ANALYZE ─► PLAN × 3 ─► vote {"best"} ─► vote {"difficulty": 1..5} ─► from DECOMPOSE_FROM=4: B at once
               │
               └─► below: A: direct encoding ─► run on the instances ─► correct: DONE
               │ clingo error: fixed at once (ERROR_FIXES=3 in a row), not an attempt
               │ wrong: attempt F<n> ─► DEBUG or GROUND: another direct encoding, told "Attempts done: N. List of failures: - F1: ..."
               │        └─ after DIRECT_ATTEMPTS=3: DECOMPOSE
           └─► B: decomposer + checker (v1) ─► subtasks/ ─► the agent chooses which to implement
                  each one: tests (library or template_test_generator) ─► code ─► template tiger/S<k> + measurements
                  the decomposer also wires them (rename + adapters, as in v1), checked in code before any code
                  final encoding: the wiring at its head (adapters + template calls), the agent writes the rest
                  wrong: blamed on a subtask (ground rules by origin, else the agent's JSON choice) ─► reimplemented
                         from its last code, with the run and a test of its own for the case its tests miss
                  does not run: no subtask blamed, the final encoding is written again
                  after MAX_ATTEMPTS=5: STOP, with the best encoding (most seen instances right, direct or final)
```

The moves are two tables run by a small state machine (`core/fsm.py`): what the model may name in a conversation
(`MOVES`) and where the code goes after a run (`AFTER_RUN`: WRITE, FIX, DEBUG, GROUND, or an end, DONE, DECOMPOSE,
STOP). The direct encoding, the final encoding and a subtask run on it; only what a failed attempt does differs.

Each message of the agent is one JSON object under a schema the server enforces as a grammar: a tool call,
`{"tool": "cat", "next_step": "ANALYZE", "path": ...}`, or the answer, `{"tool": "answer", "next_step": ..., "strategy":
..., "code": ...}` (the server's own tool calls are not used). `next_step` is the step the model wants next: ANALYZE,
PLAN, WRITE, FIX, DEBUG, GROUND, DONE. A tool call moves the conversation to its step; the run of an answer's code
corrects it (does not run: FIX; right: DONE; wrong: DEBUG or GROUND, an attempt; after DIRECT_ATTEMPTS wrong direct
encodings, DECOMPOSE). The task of a step holds its procedure (no skills, no `read_skill`). In ANALYZE the model reads (commands only, no `think`,
next_step ANALYZE or PLAN) and moves to PLAN when it wants; from that one analysis `PLANS` (3) plans are written, each
with its seed and each different from the one before it (it sees it), and a vote (`{"best": N}`) chooses the one written in `notes/<where>.md`. The direct encoding is always
written first unless a vote on the difficulty of the plan (`{"difficulty": 1..5}`) reaches `DECOMPOSE_FROM` (4): then it decomposes at once. Every conversation on the code has its own seed (the seed + the number of the
earlier ones), so every fix is sampled anew. Then the history is reset to the task and the
plan; the code steps on the same piece (WRITE, FIX, DEBUG, GROUND) share one compact history (the system prompt once,
then each finished step's subject and code, without its instructions and tool calls), until a new plan. PLAN sees the
templates its searches found and the `PLAN_TEMPLATES` (8) closest to the problem, not the whole library. Never back to ANALYZE (the schema of each turn has only the steps that
can follow; DEBUG and GROUND only after a failed attempt).
The text fields of a message have no length bound (the system prompt only asks to be brief); every LLM call is at most `MAX_TOKENS` (8192) tokens, reasoning included (a cut `think` returns the end of its reasoning). The failures stay in the task until the new plan. The
decomposer starts from the direct plan and its failures; then the decomposition is the plan of the final encoding.
A subtask never defines what it reads (a state: `state/3` in, `next/3` out). A test the agent says is wrong
(`wrong_test`) is checked again by the template test generator.

## Code

| file | role |
|---|---|
| `cli.py` | the command line, `tiger COMMAND` (typer and rich): the agent's commands, bench, chat, debugger, and ping, templates, template, expand, status, show (below) |
| `run.py` | the agent's commands on a folder (solve, decompose, code, run), the settings they share, the check of the servers |
| `bench.py` | the benchmark: a folder per problem (problem text, example, 2 seen instances), `solve`, scoring on every instance |
| `chat.py` | the console in the terminal (curses), in two panes: commands on the left (`cd`/`ls` through the folders, the agent's commands on the folder you are in, `cmd` for the shell, `set`/`load`/`env` for the environment variables), on the right what the agent does |
| `debugger.py`, `debugger.html` | the web page (it only shows): run graph, history, live view, "Come funziona" |
| `agent.py` | the loop: the classes of the tool calls (with `next_step`), decide (the task of a step), the execution of a call (`cat`, `grep`, `echo`, `clingo`, `search_templates`, `think`), the loop of a step, the tables of the moves and the state machine of the code (direct and final), the correction by the runs, the best encoding kept, the hidden templates left out |
| `core/decomposition.py` | DECOMPOSE: decomposer and checker, the choice of the subtasks, their tests and implementation, the final encoding, the blame |
| `core/folder.py` | the problem folder: its layout, encodings, runs, failures, votes, subtasks, templates, conversations, history |
| `support/runner.py` | runs an encoding on the instances, checks the answers, counts the ground rules by origin and by rule of the encoding (AST, with lines); when it is UNSAT but must have answer sets, the constraints without which it has one, and what each lacks (the atoms it needs never derived, what their rules read) |
| `support/progress.py` | the progress events of a run (the page) |
| `core/templater.py` | the template of a subtask; expansion of `__apply_template__` calls, one by one, with the origin of every predicate |
| `core/vote.py` | the vote on the plans: the number of the best, asked N times with a JSON schema |
| `core/fsm.py` | the state machine: states with an action and the states they may go to; a move elsewhere is an error |
| `support/heat.py` | the heat of an encoding: how many times each part changed in the encodings of its phase before it (AST) |
| `support/stats.py` | the statistics of a run of the benchmark: tokens read and generated, context pressure, seconds per step, direct or decomposed, subtasks done again |
| `support/workers.py` | the LLM servers and the strategy (`multi-problem`, `subtasks`) from a JSON file |
| `core/decomposer.py` | the decomposer and its checker (from v1, with renaming, adapters and reuse) and the check of the wiring |
| `core/template_test_generator.py` | the tests of a subtask (the template designer of v1) |
| `core/validate.py`, `core/asp.py` | clingo checks and runs with limits |
| `core/llm.py`, `core/conversation.py` | LLM calls (Ollama or OpenAI-compatible, structured output); the native tool turns of the decomposer and the test generator |
| `core/template_search.py`, `core/library/` | the library of templates (dumbo-asp's, `@dumbo/`; the supplementary ones from ASP textbooks, `@lib/`: modules, and composite patterns made of them), its search by embeddings, the hidden templates (`HIDE_TEMPLATES`, `.hide_templates`) |
| `core/prompts/<role>/` | the prompts: `agent/`, `decomposer/`, `decomposer_checker/`, `template_test_generator/`, `clingo.md` |

## The problem folder

```
problem.md, instances/<name>.lp, .expected  the inputs (never written by the agent)
notes/<where>.md                            the plan of each piece of code (direct, S1, final), written by the agent
encodings/encoding_K.lp, encoding_K.json    the encodings, numbered from 1, and what each tried
runs/encoding_K.json                        per instance: outcome, seconds, ground rules, by origin, the heaviest rules of the encoding and of its templates (line in templates/S<k>.lp); unsat: the constraints that make it UNSAT, with what they lack
runs/encoding_K.lp                          the program that ran: the encoding with its templates expanded as they were then
kept.json                                   {"encoding": K}: the encoding the round ends with after 5 failed final encodings
failures.json                               [{"id": "F1", "phase", "encoding", "subtask", "text"}]
votes/vote_K.json                           {"answers": [...], "p": 0.667, "decision": true, ...}
subtasks/                                   decomposition.json, S1.json, ..., chosen.json
templates/                                  S1.lp (the template), S1.tests.yaml, S1.json (test results, measurements)
conversations/NNN_step.json                 every conversation (not shown to the agent)
history.jsonl, live.jsonl, running.json     commands and actions, LLM progress, the running command (for the page)
.hide_templates                             templates the agent neither sees nor applies, one per line (not shown to the agent)
```

## Install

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
tiger status results/agent/<folder>          # every encoding and how it ran, the decomposition
```

The commands that look and check, without the agent:

| command | what it gives |
|---|---|
| `tiger ping [--model M] [--workers FILE]` | each LLM server: its model, its settings (think, ADAPTIVE, sampling, context, answer limit), the context the model is loaded with now, whether it can think; then whether every server and the embedder are there (exit 2 when not) |
| `tiger templates [--search WORDS] [--folder F]` | the templates the agent may apply, or the closest to the keywords as `search_templates` gives them; the hidden ones named apart |
| `tiger template NAME` | one template: description, predicates read and defined, source, tests, code |
| `tiger expand FOLDER [-k K] [-o FILE]` | an encoding (default: the one kept) with its templates expanded: plain ASP for clingo |
| `tiger status FOLDER` | the command running, every encoding (phase, step, outcome, instances right, templates, strategy), the decomposition |
| `tiger show FOLDER [-k K]` | problem.md, the instances with what they must give, an encoding and the report of its run |

Hidden templates: `HIDE_TEMPLATES` (names or glob patterns, comma-separated: `@dumbo/*Latin*,@lib/reachability`) and
the folder's `.hide_templates` (one per line; the benchmark writes it from `hide_templates` in a problem's
`meta.yaml`) name templates the agent neither finds (search, PLAN) nor applies (an encoding or a clingo call that
applies one does not run: "the template ... is hidden in this problem: write what it does instead"). None by default.

The LLM server: with `PROVIDER_BASE_URL` not set, the local Ollama (`http://localhost:11434`), when it answers; when it does not, the command stops and says so. An external Ollama server is `PROVIDER_BASE_URL` (its URL, without `/v1`) and `PROVIDER_API_KEY` (sent as a Bearer key); an OpenAI-compatible endpoint is `PROVIDER=openai` with its `/v1` URL. `.env.example` shows the three, and every other variable with its default. Before it starts, the console and every command check the servers: each LLM server must answer and have its model (`MODEL_NAME`), and the server of the template search (`EMBED_URL`, default the LLM's) its embedder (`EMBED_MODEL`); when one lacks, tigerASP does not start and says what is missing.

A folder needs `problem.md` and the instances in `instances/` (`*.lp`, with `.expected` when known). The console makes one from a benchmark problem with `new PROBLEM`.

## Console

```bash
tiger chat [FOLDER] [--workers FILE] [--votes N] [--model NAME]   # starts in FOLDER, else where it is launched
```

The screen has two panes. Every line stays on one row; what does not fit is cut.

- **Left: the console.**
  - `cd`, `ls`, `pwd` move through the folders as in a shell. `ls` marks a problem's folder with ★ and its status.
  - `solve`, `decompose`, `code` and `run [K]` run `tiger solve` (and so on) on the folder you are in, in the background, so you can keep typing. `stop` or Ctrl-C stops the command.
  - `cmd COMMAND` runs a shell command there, with its output in the console.
  - `problem_list` lists the benchmark problems, and `new PROBLEM` makes a folder from one of them and goes there; for a problem not in the list, `cd` into its folder (one with problem.md). The console says so when it starts.
  - `set NAME=VALUE`, `load FILE` (the variables of an env file) and `unset NAME` choose the environment variables of the commands of the session. `env [TEXT]` lists every variable the agent reads, with its value now and where it comes from (set, the file loaded, environment, `.env`, default); secrets are hidden.
  - `help` opens on the whole screen, from the top, as `man` does (↑ ↓ PgUp PgDn space to move, q to close): the commands and keys, then every environment variable that changes the framework, read from the code: `NAME=default  meaning`, one per line. Keys: Tab completes, ↑ ↓ go through the commands typed, PgUp/PgDn scroll the console, Shift-PgUp/PgDn or Alt-↑/↓ scroll the log.
- **Right: the log.** The steps, tools, votes, encodings and runs of the folder of the command running, else of the folder you are in; a benchmark's run folder can be followed too. Its header says the state of the state machine (`direct: WRITE`); under it, when the pane is wide and tall enough, the state machine is drawn: the state now highlighted, the ones its piece of code (direct, final, a subtask) went through in green. The bottom line says what the LLM is doing now. When a command ends, its report appears here.
- **Ending.** `quit` or Ctrl-D ends the console; a command running goes on in the background.

## Benchmark

```bash
tiger bench -p hashi -c agent --label smoke        # one problem, the agent
tiger bench -n 3 --workers workers.json
tiger bench --list
```

The current benchmarks: gpt-oss:120b on laia-1 with its advised sampling (the code defaults are Qwen's), and qwen3.5:122b with `THINK=low` on laia-3's own Ollama (`PROVIDER_BASE_URL=http://127.0.0.1:11430`):

```bash
MODEL_NAME=gpt-oss:120b TEMPERATURE=1.0 TOP_P=1.0 TOP_K=0 tiger bench -c agent --label v2-gptoss120 \
  -p ball_sort,buttons_and_scissors,centered_door,crazy_frog,slant,strawberry_vanilla,hot_pots,minizinc_derby,water_sort
```

`workers.example.json` shows the workers file. A token written `"$LAIA_API_KEY"` is read from the environment. Results go to `results/bench/<time>-<label>/`: `summary.md`, `runs.jsonl`, and the folder of every run, which the page opens like any other. Each run folder has `usage.jsonl`: one record per LLM call, tool and run of code, tagged with its piece of code and step. `summary.md` ends with "Statistics": tokens read and generated, the largest prompt against the context window, the seconds of each step, direct or decomposed, and the subtasks done again. Never run two benchmarks on the same server: they slow each other down and the times are no longer comparable.

## Web page

```bash
tiger debugger               # http://0.0.0.0:8502, token WEB_TOKEN
```

- The page only shows: commands are given from the console (`tiger chat`).
- The option bar chooses the collection (single runs or a benchmark) and the run, and shows the benchmark's summary.
- The graph shows what the agent did in order: problem, analysis, encodings, votes, decomposition, and the subtasks under it, with dashed lines to the encodings that apply their template. A click opens a node: code, its heatmap (how many times each part changed in the encodings of its phase before it, through the AST), per-instance run with ground rules by origin, attempts, conversations.
- The left column is the live history of commands and actions, with what the LLM is doing now.

## Settings (`.env`)

| what | variables |
|---|---|
| LLM | `PROVIDER`, `MODEL_NAME`, `PROVIDER_BASE_URL` (not set: the local Ollama, when it answers), `PROVIDER_API_KEY`, `TEMPERATURE` (0.6), `TOP_P` (0.95), `TOP_K` (20), `SEED`, `THINK` (the agent reasons only with its `think` tool), `VOTE_THINK` (low: the votes reason briefly; false: not at all), `NUM_CTX` (131072), `LLM_TIMEOUT`, `MAX_TOKENS` (tokens of an answer, reasoning included, 8192; 0: no limit) |
| agent | `TOOL_CALLS` (tool turns per step, 12), `PLAN_TEMPLATES` (templates closest to the problem shown in PLAN, 8), `PLANS` (plans from one analysis, 3), `DIRECT_ATTEMPTS` (direct attempts before decomposing, 3), `DECOMPOSE_FROM` (difficulty of the plan that decomposes at once, 4; 6: never), `DECOMPOSE` (off: never decomposes, STOP after the direct attempts), `ADAPTIVE` (on: every turn reasons at `THINK`, without `MAX_TOKENS`, no `think` tool; ANALYZE and PLAN read only, in plain words, no ASP in the system prompt), `CLINGO_RULES` (on: a clingo error comes with the rules of the clingo reminder it breaks; off: the reminder of the system prompt only), `CLINGO_RULES_CLOSE` (the least cosine of a rule given by the embedder, 0.65), `MAX_ATTEMPTS` (attempts of a subtask and of the final encoding, 5), `HIDE_TEMPLATES` (templates the agent neither sees nor applies; none), `DECOMPOSER_REVIEWS` (checker rounds, 3), `DECOMPOSER_RETRIES` (3) |
| template search | `EMBED_MODEL` (default `qwen3-embedding:8b`), `EMBED_URL` (default: the LLM's server) |
| more | `ERROR_FIXES`, `TOOL_GROUND`, `TOOL_SOLVE`, `RESULT_CHARS`, `CAT_CHARS`, `CONVERSATION`, `LLM_STREAM`: the console's `help` lists them all, with default and meaning |
| page | `WEB_TOKEN` |

## Tests

```bash
python -m pytest tests
```
