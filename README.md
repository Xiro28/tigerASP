# tigerASP

ASP generation in three stages: plan (decomposer and its checker), build the pieces (template designer, writers) and
compose (run on the examples, the composer's LLM, fixes). Code with no LLM does the checks of a piece, the template search, the
templater and the runs with clingo. Three names that are easy to mix up: the **checks of a piece** (`check_subtask`,
clingo on one subtask's code), the **run on the examples** (`check_program`, clingo on the whole program) and
the **composer** (one agent: its LLM reviews the whole program and fixes its wiring). The whole picture, with an example: `architecture.svg`.

```
problem ─► decomposer ⇄ search_templates (keywords ─► the closest templates of the library)
              │
              ▼
         K neutral subtasks (goal, description, in, visible, rename, adapters[, templates])
              ▲              │
              │    checker (its own history): each subtask alone with the problem, then the whole
              └─ corrected ◄─┘ (OK: go on)
                           │
         tests of each subtask: its template's (dumbo-asp, core/library/tests.yaml), else the template designer's
                           │
         for each subtask: writer (templates named, or from nothing) ⇄ run_code (checks + tests) ─► <how> + ASP
                           │
     assemble (tiger/Sk applied with its renaming) ─► deterministic validator (clingo on every instance ─► composer (LLM) ─► OK: program
        ▲         with its official solution, + the problem's example)   │ ▲ │ problems
        │                         the composer rewires (tool rewire:    ┘ │ │ (WRONG naming none: FAILED)
        │                         assembled and run again at once)        │ │
        └──── the writer of the subtask fixes it, in its own conversation ◄─┘ (naming a subtask, also WRONG)
```

Neutral subtasks: every subtask is a generic pattern with its own interface (in: edge/2, start/1; out: reach/1), written
without knowing the problem nor the other subtasks, so that it can be reused as a template in other programs. It
becomes the template `tiger/Sk`, and the assembler applies it renaming its in/visible onto the problem's predicates:
`__apply_template__("tiger/S2", (edge, link), (reach, visited))`. The renaming, written by the decomposer
(`"rename": {"edge": "link", "reach": "visited"}`), is the whole connection: two subtasks meet where a "visible" and
an "in" are renamed onto the same predicate. Where an input of the instance has another form, an adapter rule
reshapes it (`"adapters": "link(A,B) :- road(A,B,_)."`). The program is made only of templates. The decomposer's
answer is rejected (and asked again) when an in/visible is not renamed, two subtasks define the same predicate, an
output of the problem is defined by none, a name is used with two arities, or an adapter defines what a subtask
defines.

Folders: the commands are in the top folder (`run.py`, `bench.py`, `debugger.py` with the web page `debugger.html`,
`bench_openclaude.py`); the roles of the pipeline in `core/`, with their prompts in `core/prompts/` and the
library of templates in `core/library/`; the benchmark problems in `benchmarks/`; the outputs in `results/`.

Two switches (in `solve()` of `core/pipeline.py`; templates can be turned off only by the `scratch` configuration of `bench.py`):

| switch | on | off |
|---|---|---|
| templates (always; off only in the `scratch` configuration of `bench.py`) | the decomposer searches the library with the tool `search_templates` (keywords -> the closest templates, by embeddings) and names one or more for the subtasks they fit; the agent applies them; a subtask without any is written from nothing | no templates |
| MCP (`--mcp`; off by default) | each agent also runs its code with the MCP solver | each agent runs its code only with `run_code` |

- **Decomposer** (`core/decomposer.py`): the LLM splits the problem into independent subtasks, each with
  goal, description, in and out (no tests: see the template designer; never how to write it: the writer decides);
  it also gives the output predicates and the example of the problem. With templates (`core/prompts/decomposer/templates.md`) it never sees the whole catalogue: it
  works in a conversation with the tool `search_templates` (`core/template_search.py`, a small RAG): it gives keywords
  of the piece it needs ("graph, reachability, acyclic"), they are embedded by the embedding model of the Ollama server
  (`EMBED_MODEL`, default `qwen3-embedding:8b`, chosen in `studies/embedder.md`; `EMBED_URL`, default the LLM's server) and the 8
  templates closest to them (cosine with the embedding of name, description and predicates of each template) come back
  in the catalogue's format; it may then name one or more of them for a subtask (`"templates": [...]`); a name outside
  the library is dropped. The checker's correction of the whole has the same tool. Then the checker checks the decomposition, in a conversation
  of its own with a history (so it remembers its evaluations): first each subtask alone
  (`core/prompts/decomposer_checker/system.md`: one call with only the problem and that subtask, so that no other text influences
  it; OK or its issues), then the whole (`core/prompts/decomposer_checker/whole.md`, sent with the decomposer's system prompt so a
  correction keeps its format): with the history of those evaluations it first reconsiders each one with the whole
  in view, checks coverage and interface, and only then answers OK or the whole corrected decomposition, which
  replaces the previous one (kept when the correction cannot be read) and is checked again in the next round; at
  most `DECOMPOSER_REVIEWS` rounds (default 3, 0: no check). The outcome is in `decomposer.txt` (`review: OK`,
  `corrected -> OK`, ...); every evaluation is in `llm_calls.txt`.
- **Agent** (`core/agent.py`, `core/prompts/writer/system.md`): writes the ASP code of one subtask; it decides how, and its
  answer says how its code works in `<how>` (saved in the subtask and in `agents.txt`, for debugging). With the
  templates named by the decomposer it applies them with dumbo-asp: one `__apply_template__("@dumbo/<name>", ...)`
  per template, with the renaming, and adapter rules over local `__` predicates (also from one template to
  another); `Template.expand_program` of dumbo-asp expands them; its errors are fixed in the renamings and the
  adapters. Otherwise it writes the code from nothing, with plain helper names (`__` is only for templates). It works alone, in one conversation across its attempts (the
  reasoning of earlier turns is dropped): after each attempt it gets the checks and the test, analyzes them itself
  and stops when they pass. Its conversation is kept for the whole run: when the composer later finds problems in its
  subtask, it continues it.
- **Templater** (`core/templater.py`, no LLM): the code of every subtask that passes its checks becomes a
  stateless dumbo-asp template (`__template__("tiger/<id>")`, its helpers made local `__name`, no `__static_`),
  saved in `templates/<id>.lp`; the code of the subtask is its expansion, where dumbo-asp gives every `__name` a
  UUID. A subtask that applied a library template puts its `__apply_template__("@dumbo/...")` call and adapters in
  its template, expanded the same way (nested). Everything goes through dumbo-asp: `core/dumbo.py` overrides the
  checks of its parser, which takes only rules with a plain atom in the head, so that directives (`#minimize`,
  `:~`, `#show`, ...), comparisons in the head, pools `p(1;2)` and classical negation `-p` go into the template and
  are renamed by dumbo-asp like the rest. That the parser accepts a statement does not show that it is
  transformed right: `tests/test_pipeline.py` `FORMS` checks, for each supported kind of statement (choice with bounds,
  pools, classical negation, disjunction, conditional literals and aggregates, `#const`, weak constraints and
  `#minimize`, `#show` of a helper), that the expanded template has the answer sets of the writer's code (the
  optimal ones when it optimizes). Tested with clingo 5.8.2 and dumbo-asp 0.3.17. What dumbo-asp still
  cannot expand is an error that goes back to the writer; there is no second way.
- **Tools of an agent** (`core/conversation.py`): each attempt of an agent is a conversation with tool calling.
  Every agent has the local tool `run_code` (`core/agent.py`): while it writes, it runs on its code what decides
  whether the code is accepted (the checks of a piece and the test of the subtask; never the instances) and fixes it
  before answering (`core/prompts/writer/run.md`); its answer goes through the same run once more.
  With `--mcp` it also gets a new `mcp-solver-asp` server (stdio; `MCP_SOLVER_COMMAND`, `MCP_SOLVER_ARGS` as in agentic-asp-solver).
  Its model already holds the code of the earlier subtasks that passed (no instance facts); the agent adds
  its code (`add_item`, `replace_item`, `delete_item`, `get_model`, `solve_model`), runs it and
  then answers with its code (`core/prompts/writer/mcp.md`). With MCP an agent that applies templates
  also has the local tool `expand_template` (dumbo-asp), to run the expanded code. At most `TOOL_CALLS` turns with tool calls per attempt.
- **Checks** (`core/validate.py`): clingo, no LLM. On the code of an agent (inside `run_code`): it
  parses, defines its "visible", reads from outside only its "in" (its own helpers and its visible, recursion
  included, it reads freely), writes no instance facts, keeps in the tuple of every `#sum` element and weak
  constraint the variables of its condition, grounds without warnings; the errors go back to the agent. The tuple
  rule is a **coding convention** of tigerASP, not a correctness check: equal tuples count once
  (`#sum{ S : score(I,T,S) }` adds two equal scores once), and the LLMs drop the identifying variables far more often
  than they mean to merge tuples; a subtask that really means to count a value once per X writes a helper predicate
  over X and sums over it. When they pass, the tests of the subtask run (`run_test`) and the agent gets their result.
- **Tests of a subtask** (`core/pipeline.py` `designer_step`, written to `template_designer.txt`): a subtask that
  applies ONE library template gets its tests: those dumbo-asp made with its templates
  (https://github.com/alviano/dumbo-asp/tree/main/tests/dumbo_asp/templates), copied as they are into
  `core/library/tests.yaml`, and those written for tigerASP for the others; read by `core/library.py` on the
  template's own predicates and run renamed as the writer's `__apply_template__` call renames them
  (`core/validate.py` `on_subtask`; a test whose predicates the call does not rename onto the subtask's in/visible,
  e.g. those an adapter connects, is not run). The **template designer** writes the tests of every other subtask:
  one written from nothing, and one that combines several templates (new code: the tests of one template would
  fail where another one restricts its answer sets); 2-3 tests
  (`core/template_designer.py`, `core/prompts/template_designer/system.md`), before its writer: made-up facts of its "in" and,
  on its "visible", `exactly`, `contains`, `count` or `unsat` (the checks of the dumbo-asp tests), or `answers`: all
  its answer sets, the optimal ones when it optimizes (for a subtask that guesses). The code of the subtask becomes
  a template and its tests are kept with it.
- **Run on the examples** (`core/validate.py` `check_program`, `core/composer.py` `check`; clingo, no LLM): the
  assembled program runs on the examples the framework sees: the example of the problem text (the decomposer's is
  kept only when its facts are written in the problem) and, in the benchmark, `SEEN` (2) instances of the problem,
  the smallest and the largest (`bench.py` `seen_instances`, `test_examples`), with their official solution, the
  contest's checker, or nothing. The other instances are **hidden**: never shown, never run by the framework, only
  scored at the end. On each example the program must run, have an answer set (or none, when expected), and the
  expected output must be one of its answer sets (with the same cost when it optimizes): this is a **witness check**,
  not an equivalence check (other wrong answer sets may exist, a valid one may be missing). The expected output is
  imposed by integrity constraints (`expected_constraints`: `:- not a.` for its atoms, and no other atom of the
  output predicates), never added as facts, so it gives no support to the program's rules. A grounding over
  `EXAMPLE_GROUND` (30 s, in a child process) is an error: the program does not scale. Its errors, numbered by
  example, go to the composer's LLM. It cannot overrule them: an error of this run left at the end makes the
  run fail, whatever it answered.
- **Composer** (`core/composer.py`): one agent: Assemble → Run with clingo → its LLM checks and rewires → Assemble ...
  - Assemble (code): the template of every accepted subtask, in order (the `__` predicates keep the UUID dumbo-asp
    gave them, the composer renames nothing), `#defined` for the
    inputs, `#show` for the output.
  - Its LLM (`core/prompts/composer/system.md`, the same LLM as the other roles; formerly called Validate): always, even when clingo finds no
    error, it gets the problem, the program (templates folded into their calls) and its run, and checks that it
    makes sense: it runs, it is not empty, every output is defined, every rule of the problem is there, the pieces
    connect, the output is plausible. It keeps its conversation across the rounds. It has clingo as tools
    (`run_clingo`: any code alone; `run_program`: the composed program on facts it chooses;
    `core/prompts/composer/tools.md`) and reports only problems it showed with them, with the facts of the case; when it
    runs out of tool calls without a verdict it is asked once more, without tools. It answers OK, the problems
    (each with its subtask), or WRONG with the reasons, each with its subtask, when the program is wrong beyond
    connections and small mistakes.
  - It fixes the wiring itself (since v53; until v52 a second LLM role, the shallow fixer, did it from the
    "S2 wiring" lines of Validate): it writes the changed wirings, the call that applies a template with its renaming and its
    adapters, in `<wiring id="S2">` blocks, with its tool `rewire` during its turn (the program is assembled and run
    again at once and it gets the new run) or in its answer (applied after it; it checks the program again in its next
    round). The code of a subtask is never in reach. A wiring with more than `SMALL` (6) renamings and adapter rules
    changed is a rewrite and is rejected, as is one that breaks the connections (`connection_issues`); a change that
    breaks a program that passed the examples is undone.
  - Back to the writers (`agent.fix`): the problems that name a subtask, also with WRONG, go to the writer of that
    subtask, which continues its own conversation (it remembers what it wrote), fixes its code and runs its checks
    and test again; a fix that fails the checks is not taken. The program is assembled, run on the instances and
    validated again.
  - A WRONG that names no subtask, or one still there at the last round, makes the run fail; a round in which
    nothing was done for its problems (no subtask named, no wiring written) ends the composer. At most
    `COMPOSER_ATTEMPTS` rounds of fixes. Which subtask a problem belongs to is the composer's judgement (and, for a run
    too slow, a heuristic: the subtasks with a choice rule), not a proof.
- **Size of a subtask** (`core/pipeline.py` `size_check`, `SIZED`, default on): once its test passes, a writer's code
  is also grounded on the largest instance (by the length of its facts), with the subtasks that give its inputs
  (`upstream`; the same code is measured once); when
  that takes more than 30 s, the writer gets the ground rules of its code counted by clingo (never the instance) and
  rewrites them, but only when one predicate of its code makes at least `BIG` (100000) ground rules in 10 s (else
  what grounds too much is not its code); at the last attempt the code is kept, as when its test fails.
- **Statistics of clingo** (`core/asp.py` `stats_text`): when the solving of a run on an example is stopped (UNKNOWN,
  or no optimum proven), its errors, the composer's runs and the decomposer's rounds get clingo's statistics (rules,
  atoms, recursive components, variables, constraints, choices, conflicts): a program too large or a search too hard.
- **Too big or too slow: specific** (`core/agent.py` `go_specific`, `core/composer.py` `too_big`, `too_slow`): the
  composed program gets `SOLVE_EXAMPLE` (120) s of solving on each example. When the code of a subtask grounds too
  much (on the largest instance, or on an example), or the solving on an example is stopped (the line goes to the
  subtasks with a choice rule), its template is set aside and it is written again for this problem only
  (`core/prompts/writer/specific.md`); at the last round of the composer such a line gives one more round.
- **At most two tries at the size** (`core/decomposer.py` `TOO_BIG_TRIES`, `Subtask.stuck`): once clingo measured the
  code of a subtask too big twice (by the size check of its writer, or on an example), its writer is not asked again:
  its code is kept, the composer stops when only such subtasks are left, and the decomposer rethinks them first.
- **Writers in parallel** (`core/pipeline.py` `in_parallel`, `WRITERS` = 2): two writers at the same time, each on a
  subtask whose upstream subtasks (`needs`: those whose visible is one of its in or is read by its adapters) are
  written. For the two to share a GPU, the Ollama server needs `OLLAMA_NUM_PARALLEL=2`. Cycles (S1 reads what S2
  defines and S2 what S1 defines): when no subtask is ready and no writer is at work, the first one left starts.
- **State of a subtask** (`core/pipeline.py` `state_of`, in `agents.txt`, `result.json` `subtask_states`, `runs.jsonl`):
  `passed` (its checks and its tests passed), `untested` (its checks passed but no test was run on it: none was
  written, or those of its library template could not be renamed onto it), `kept: tests fail` and `kept: too big`
  (its code is in the program although it did not pass: its writer ran out of attempts, or clingo measured it too big
  too often), `rejected` (no code passed its checks: it is left out, and the run fails, never VERIFIED). A run is
  **accepted** (`runs.jsonl`) only when it is VERIFIED and no subtask is kept or rejected. For each subtask the tests
  run and those not run, with why, are recorded; and whether it was written for this problem only (`specific`: its
  writer saw the problem text) or as a neutral piece. A saved template is a **candidate** for reuse: nothing here
  shows that it works in another problem.
- **Costs of different subtasks** (`core/templater.py` `tagged`): the tuple of every weak constraint and
  `#minimize`/`#maximize` element of a subtask gets the id of its template (`[1@1,X]` becomes `[1@1,X,s3]`), so the
  penalties of two subtasks add up even when their tuples are equal (clingo counts equal tuples once); inside one
  subtask nothing changes. A reuse applies the same template, with the same tag.
- **Back to the decomposer, only for what failed** (`core/pipeline.py` `solve`, `failing_of`; `core/decomposer.py`
  `redecompose`): when the composer ends with errors, the next round decomposes again only the failing subtasks (named
  by the composer, measured too big by clingo: "S2: on an example the grounding takes more than 30 s ...", or left out),
  each as a problem of its own (`core/prompts/decomposer/subproblem.md`: its goal and description, its in given as
  facts, its visible as the output, and `failed.md`: why its code failed), in a new conversation with the same system
  prompt and checker. Its new subtasks (new ids) take its place on its interface: what they rename onto its in/visible
  is renamed onto what it was renamed onto, a predicate between them that the rest of the program uses gets
  `name_<id>`, its adapters go with the first one. The other subtasks are kept with their code, their writers'
  conversations and templates: they are not written again. When no subtask is named (the wiring failed), the
  decomposer's own conversation goes on with the errors (`core/prompts/decomposer/again.md`) and the whole is
  decomposed again. Up to `ROUNDS` rounds in all (default 3).
- **Conversations** (`core/conversation.py` `converse`, `talk`, `kept`): every role (decomposer, checker, template
  designer, writers, composer) keeps of its conversation only its first message (the task: the
  problem, the subtask, the program) and its last turn (the last message sent, with its tool calls and the answer),
  sent as messages, never as a summary; the turns between are dropped (`CONVERSATION=last`, the default since v51;
  `CONVERSATION=all` keeps every turn, as until v50). The checker of the decomposition gets its evaluations of the
  single subtasks at the head of the message of the check of the whole. A writer keeps less (since v52): inside a
  turn only its last `run_code` and its result (the code it tried before is dropped, `latest_call`), and between
  turns its subtask, the last message it got and its last answer, without the tool calls (`written`). Most of the
  tokens of a run were the writers' earlier tries sent again with every later call. With `WRITER_THINK=plan` (default
  `all`, since v53) a writer reasons only at the first call of each turn (its task, what the checks found, the composer's
  problems: the strategy) and its calls after a tool result go without reasoning (`planned`): it writes and fixes code
  from the strategy it inferred. gpt-oss cannot turn reasoning off.
- **Local predicates**: no prompt ever mentions `__`. The writer names its helpers as it likes; the templater makes
  every predicate that is not an in or a visible local (`__name`), both in code written from nothing and in code that
  applies library templates (the new names of its renamings and its adapters). The last round is the result; the outputs of the failed ones are kept
  under `round<k>/`, and their decompositions (subtasks with code, tests, errors; why the round failed; its
  program) in `earlier_rounds` of `live.json` and `result.json`: the debugger draws them above the current graph.

Every LLM role is a plain function that reads its prompt with `prompt(role, part, **fill)` (`core/llm.py`) and
asks with `call()`, which records the exchange (with tools the agent asks with `talk()` of `core/conversation.py`,
which records the tool calls too): `decompose()` (`core/decomposer.py`), `design()` (`core/template_designer.py`),
`write()` (`core/agent.py`), `compose()` (`core/composer.py`).

### Prompts: one folder per role

Each role has a folder in `core/prompts/`; each file is one text, sent as it is (`core/llm.py` `prompt(role, file)`).
`system.md` is the role's system prompt; the other files are its messages or pieces of it. In a text, `{name}`
becomes `name.md` of the same folder when the caller turns it on (else nothing), a value the caller gives
(`{problem}`, `{errors}`), or `core/prompts/clingo.md` for `{clingo}`.

```
core/prompts/
  clingo.md                  clingo reminder, inserted at {clingo}
  decomposer/                core/decomposer.py
    system.md                splits the problem into subtasks
    templates.md             + how to find templates with search_templates
    again.md                 message: a new decomposition after a failed program (no subtask named)
    subproblem.md            message: a failing subtask as a problem of its own (next round)
    failed.md                + why the code written for it failed
  decomposer_checker/        core/decomposer.py checked
    system.md                checks one subtask alone
    whole.md                 message: the check of the whole decomposition
  template_designer/         core/template_designer.py
    system.md                writes the tests of a subtask
  writer/                    core/agent.py
    system.md                writes the code of a subtask and its <how>
    own.md                   + written from nothing
    templates.md             + applies library templates
    run.md                   + tool run_code
    mcp.md                   + MCP solver tools
    specific.md              message: write it again for this problem only
  composer/                  core/composer.py validate
    system.md                judges the composed program and fixes its wiring
    tools.md                 + with run_clingo, run_program, rewire
```

The library: `core/library/templates.yaml` (`core/library.py`), the descriptions and code of the dumbo-asp templates (from `core/library/build.py`), and
`core/library/tests.yaml`, the dumbo-asp tests of 15 of them, for the search of the decomposer and to show the template to the agent; the expansion is done by dumbo-asp
itself (`pip install dumbo-asp`).

## Run

```bash
cp .env.example .env      # or reuse agentic-asp-solver/.env (used when tigerASP/.env is missing)
python run.py benchmarks/problems/graeco_latin/problem.md   # templates found by the decomposer, run_code
python run.py problem.md --mcp
```

Output in `results/<problem>/`: `decomposer.txt`, `agents.txt`, `templates/<id>.lp`, `program.lp`,
`composer.txt`, `llm_calls.txt` (every message sent to the LLM and its raw answer, with the tool calls),
`result.json`.

## Benchmark

```bash
python bench.py                                    # all problems x all configurations, once
python bench.py -p sudoku -c scratch,template -n 3 # some problems and configurations, 3 runs each
python bench.py --mcp                              # the tigerASP agents also with the MCP solver
python bench.py -j 4 --endpoint laia               # 4 runs in parallel on LAIA
python bench.py --list
```

The study runs in a screen session, on one Ollama server (never two benchmarks on the same server: they slow each
other down and the times are no longer comparable):

```bash
screen -dmS bench_vN bash -c 'PROVIDER=ollama PROVIDER_BASE_URL=http://127.0.0.1:11432 MODEL_NAME=qwen3.8:27b THINK=true \
  NUM_CTX=131072 LLM_TIMEOUT=3600 python bench.py --base-url http://127.0.0.1:11432 \
  -p centered_door,hot_pots,minizinc_derby,reversible_ledger -c template 2>&1 | tee results/bench/last_vN.out'
```

`bench_openclaude.py` runs OpenClaude (an agentic coding CLI) on the same problems with the same model, scored the
same way.

Configurations:

| configuration | what |
|---|---|
| `baseline` | agentic-asp-solver, main branch, unchanged (`core/baseline.py`; clone in `../agentic-asp-solver-main`, or `AGENTIC_DIR`) |
| `baseline_clingo` | the same, with `core/prompts/clingo.md` after its solver prompt |
| `scratch` | tigerASP: decomposition, every subtask written from nothing |
| `template` | tigerASP: decomposition with the templates named by the decomposer, the other subtasks written from nothing |

- The tigerASP agents run their code with `run_code`, with the MCP solver too with `--mcp`.
- The LLM cache (`LLM_CACHE`, one SQLite file, one row per call) holds every call, the turns of the conversations with the MCP solver too, with the
  tokens and the seconds it took. Code expanded by dumbo-asp has new random UUIDs at every run, so the messages
  that hold it are asked again. A run that takes answers from the cache (`cached_calls` in `runs.jsonl`) replays an
  earlier one in part: it is not an independent trial. For independent runs set `LLM_CACHE=off`.
- For each problem and run the decomposer (with its checker) is called once for `scratch` and once, with the
  template search, for `template`.
- The baseline gets the same model, temperature, reasoning (`THINK`), server and context size (`NUM_CTX`:
  agentic-asp-solver does not set it, so `core/baseline_main.py` gives it to its Ollama client; until v49 the
  baseline ran with the server's default context, which with Ollama 0.40.11 is the model's maximum, 262144 tokens,
  twice tigerASP's: measured on laia-1 and laia-3 on 2026-12-01; the audit assumed a smaller one). The git revision of its clone is recorded with every run
  (`baseline_revision`, now `5178fcd`). It counts tokens and tool calls, not LLM calls.
- Problems (`benchmarks/problems/`): diagonal Latin square, Graeco-Latin square, Sudoku, each with a
  fixed input/output format, an example, a reference encoding and hidden instances (unique solution or
  unsatisfiable; `benchmarks/make_instances.py` rebuilds them).
- How an instance is scored depends on the problem (`criterion` in `runs.jsonl`, `bench.py` `CRITERIA`); the
  criteria measure different things and `summary.md` gives the correct instances per criterion:

  | criterion | correct when | problems |
  |---|---|---|
  | `reference` | the program's answer sets, projected on the output (`clingo --project`), are all and only those of the reference encoding (up to `SCORE_MODELS`, 1000: beyond, the instance is **inconclusive** and not correct) | sudoku, latin_diagonal, graeco_latin |
  | `official` | the program has exactly one answer set, equal to the official solution on the output (or none when it is UNSAT) | centered_door, hot_pots, reversible_ledger |
  | `checker` | the first answer set, in the contest's format, is accepted by the contest's checker: a valid solution (the others are not checked; for fortress and beer_jugs the optimum is not required, and beer_jugs accepts the empty sequence) | the 11 LPCP problems with many solutions |
  | `derby` | every answer set is an order with the entertainment of the official solution | minizinc_derby |

- These are **development** results: tigerASP was built looking at the scores of these instances, hidden ones
  included (hidden from the framework, not from its developers). A final evaluation needs a frozen version (code,
  prompts, library, settings) on instances or problems never used while building it.
- `centered_door` and `hot_pots` use the instances of the LPCP contest 2026 (`benchmarks/import_lpcp.py`): each
  `instances/c<k>.lp` has its official solution in `c<k>.expected` (unique), scored in place of the reference
  (hot_pots has no `reference.lp`; the generated centered_door instances are kept in `instances_generated/`).
- `reversible_ledger` (problem-4, without instance 5: its answer does not fit in clingo's 32-bit integers) and
  `minizinc_derby` (problem-5, without instance 4: its official solution is incomplete) come from the same contest.
  The Derby has many optimal orders: an instance is correct when every answer set is an order with the
  entertainment of the official solution (`score: derby` in its `meta.yaml`).
- 11 more LPCP problems have many solutions and no official ones (2021 problems 1-5: crazy_frog, buttons_and_scissors,
  pipes, ball_sort, water_sort; 2022 problems 1-5: fortress, beer_jugs, hashi, robeep, slant; 2026 problem 2:
  strawberry_vanilla). Each is scored by the contest's checker (`score: checker`): every answer set is written in the
  contest's output format by the `convert.py` of the problem and passed to its `checker.py` (or `check.py`) with the
  contest's input (`instances/c<k>.in`). `benchmarks/import_lpcp_checked.py` writes the instances. The checker of
  robeep imports sympy. fortress and beer_jugs are optimization problems where the contest accepts any valid answer:
  so does the checker (beer_jugs accepts even the empty sequence).
- Output in `results/bench/<time>/`: `summary.md` (correct instances per configuration and problem;
  subtasks passed, first try, templates applied, attempts, composer fixes, cost),
  `runs.jsonl`, `bench.log`, and every run in `<problem>/run<k>/<config>/`.

To show the results in the browser: `python debugger.py` (port 8502 on 0.0.0.0, login with `WEB_TOKEN` from the
`.env`). The page is `debugger.html`, served with its API by `debugger.py`: it shows the subtasks of a run as a
graph (instance inputs -> subtasks -> output, edges labelled with the predicates). Click a subtask for its panel:
Panoramica (goal, description, how its writer says its code works, its interface: each in/visible with the problem's
predicate it is renamed onto, marked as an input or output of the problem or with the subtasks it comes from or goes
to), Codice, Test, LLM, Storia (its events; those of an earlier round are kept apart, "(giro k)"), Job and Problema
(the problem text, also for the input/output nodes and the decomposer, and from the Problema button of the run); the
clicked node is moved where the panel does not cover it; the panel opens only for the node clicked. Nodes can be
dragged (kept in the browser, per run; Riordina puts them back). A run going on is drawn the same way, its subtasks
with their state (queued, running) from its events. Right-click a node to:
- rewrite it **specific** to the problem: the writer gets the problem text and the problem's predicate names, and is
  told not to write a reusable piece (`core/prompts/writer/specific.md`), to see whether neutral subtasks cost
  correctness; right-click the background to rewrite **every** subtask that way;
- rewrite it with its fields (goal, how, in/visible, test, renaming) or the LLM settings changed, or with code written
  in the page (no LLM);
- run its test (facts and expected result can be changed), see what it gives inside the program on an instance
  (`#show` on its visible), and get clingo's statistics (`--stats=2`, explained) with the ground rules made by each subtask.
A rewrite is a job in the background (`results/debug/jobs/<time>-<kind>-<subtask>/`): it works on a copy of the run
and scores the new program on every instance, next to the score of the run, with a diff of the code and the clingo
statistics of both programs. The Benchmark tab lists the problems (text, instances, scores in every benchmark) and
starts `bench.py` (refused while another benchmark uses the same Ollama server; log in `results/debug/bench/`). The
run list is split by framework (tigerASP template, from nothing; the baseline has no graph), each problem with its last
run in that framework. Several benchmarks can run at once on different servers (`debugger.running_benches`: the
bench.py processes, the folder whose bench.log each one holds, its servers and frameworks): the Benchmark tab shows
each of them. A run going on is in the run list, on top, "in corso", from its decomposition on (its decomposition
counts as part of the run: `debugger.run_of`), and its graph is the same as every run's, read again while it runs:
the pipeline (Problema, Decomposer, Template designer, Composer, Esito: the final state, the score on every
instance) with their state, then the subtasks as they come.
`scripts/meet.py` lets two template benchmarks on other servers (one in reverse problem order) meet in the
middle: the one that starts a problem the other already started is stopped.
What runs now is shown live, refreshed every 3 s: the roles send events (`core/progress.py`: a component starts or
ends, a writer's attempt, each LLM turn and how long it is waited for, each tool call and what it gave, the rounds of
the composer, each instance scored) that a benchmark writes to `results/bench/<time>/progress.jsonl` and a job to its
folder. The page shows one lane per run (its components with their state, the one running now, its last events),
the running job's subtask pulsing on the graph, and what runs now in the top bar. The events only observe: the runs
do the same with or without them.

Note: the library contains Latin Square, Sudoku and Graeco-Latin templates on purpose: on these problems they check
whether the decomposer maps a problem directly onto the template that solves it. Their scores measure that mapping,
not the building of a new program, and are reported apart from the others.

## Settings (`.env`)

| what | variables |
|---|---|
| LLM | `PROVIDER`, `MODEL_NAME`, `PROVIDER_BASE_URL`, `PROVIDER_API_KEY`, `TEMPERATURE`, `NUM_CTX` (0: not sent, the server's default: with Ollama 0.40.11 the model's maximum, 262144), `LLM_TIMEOUT`, `MAX_TOKENS`, `THINK` |
| retries | `DECOMPOSER_RETRIES`, `DECOMPOSER_REVIEWS` (rounds of the checker of the decomposition, 0: none), `ATTEMPTS` (agent, per subtask), `COMPOSER_ATTEMPTS` |
| cache | `LLM_CACHE` (SQLite file of the saved answers, default `cache/llm.sqlite`, table `calls`; `off`: no cache) |
| template search | `EMBED_MODEL` (default: `qwen3-embedding:8b`; a `nomic-embed-text` model also works), `EMBED_URL` (default: the LLM's server) |
| MCP solver | `MCP_SOLVER_COMMAND`, `MCP_SOLVER_ARGS` (as in agentic-asp-solver), `TOOL_CALLS` (turns with tool calls per attempt, default 12) |
| baseline | `AGENTIC_DIR` (default `../agentic-asp-solver-main`), `AGENTIC_PYTHON` (default `../agentic-asp-solver/.venv/bin/python`), `MAX_ITERATIONS` |

Later: group k subtasks that together match a template before giving them to the agents.

## Tests

```bash
python -m pytest tests
```
