# tiger

Tools for a coding agent that writes answer set programs (clingo 5.8), and the benchmark that measures whether they
help. The agent is [Kilo](https://kilo.ai); tiger is an MCP server it calls. The core is a **judge**: every change of the
program is run on the examples, and the answer says what is wrong.

The package is self-contained: it imports nothing from `core/`, `support/` or `agent.py`.

## A problem folder

    problem.md              front matter (title, input and output predicates), then the text
    examples/NAME.in.lp     the facts of an instance
    examples/NAME.expect.yaml   what its answer sets must be: sat, models, contains, rejects, all, optimum, brave,
                            cautious, never, judge; timeout (tiger/checks.py)
    judge.py, .judge/       the problem's checker, when it has one
    holdout/                the hidden instances, in the same form: never copied where an agent can read
    solution.lp             the program
    scratch/                the agent's drafts and small inputs
    _tiger/                 what tiger records: every version of the program, every call

## The tools

| Tool | What it answers |
|---|---|
| `write_solution`, `edit_solution` | the results on every example, within about 10 seconds each: the constraints that reject the expected answer set, the line of an error, grounding or search for a timeout |
| `run` | the first answer sets on an example or on facts of the agent's own, with rules added if any |
| `judge` | the verdict and the seconds on an input of the agent's own or on the examples, for `solution.lp` or a draft |
| `submit` | the verdicts on hidden instances, as in a contest (only when the benchmark gives them) |
| `find_templates`, `template` | dumbo-asp's templates: a search by meaning, and the documentation of one |
| `skill` | a note on a kind of problem or a symptom (`prompts/skills/`) |

- `judge` and `submit` answer within 10 seconds with the verdicts known by then; the others are added to the answers of
  the next calls. A change of `solution.lp` ends its judging.
- The agent's shell has clingo, commands that read, and python3 to write inputs. With templates on, that `clingo` expands
  the templates of a draft first.
- What tiger finds in a program by itself (a template's input that nothing defines, a rule that has no end, ...) comes
  with the results as a `<system-reminder>`.
- `prompts/guide.md` is the agent's guide (AGENTS.md). Text between `<!-- with templates -->` marks is only for an agent
  that has them (`texts.py`).

## Commands

    tiger mcp FOLDER                     the tools, as an MCP server on stdio
    tiger check FOLDER                   solution.lp on every example, and on the hidden instances if there are any
    tiger run FOLDER FILE INPUT          the answer sets of FILE on an example or a file of facts
    tiger templates FOLDER [NAME] [--search WORDS]
    tiger bench -p NAMES --agent kilo    the benchmark

For Kilo, in `kilo.jsonc`:

    "mcp": {"tiger": {"type": "local", "command": ["tiger", "mcp", "FOLDER"], "enabled": true, "timeout": 600000}}

## The benchmark

`tiger bench` runs Kilo on copies of the problems of `benchmarks/problems` (or `--set FOLDER`), without the hidden
instances, and scores the last program on them. The arms:

| Arm | Options |
|---|---|
| A: clingo, and `submit` as a command | `--agent kilo-bare` |
| B: tiger without templates | `--agent kilo --no-templates` |
| C: tiger | `--agent kilo` |

The shell is the same in every arm. `--submit` lets the agent submit on half of the hidden instances; the other half
scores. `--isolated` keeps the agent in its own folder (Landlock, Linux). Results go to
`results/tiger-bench/TIME-LABEL/`: `runs.jsonl`, `summary.md`, and the folder of every run.

An instance counts when the answer is right and clingo finishes within 180 seconds. A run whose last program fails an
example is scored on its last program that passed them all, in every arm.

## Settings

Environment variables, or `.env`.

| Variable | Meaning |
|---|---|
| `TIGER_MODEL`, `TIGER_PROVIDER`, `TIGER_BASE_URL`, `TIGER_API_KEY`, `TIGER_NUM_CTX` | the model and its server (`ollama` or `openai`) |
| `TIGER_KILO` | the kilo command |
| `TIGER_MAX_OUTPUT` | tokens of one answer of the agent (8000; 0: 32000) |
| `TIGER_TEMPLATES=off`, `TIGER_SUBMIT=1`, `TIGER_ISOLATED=1` | the benchmark's options, as variables |
| `TIGER_HIDE_TEMPLATES` | names or patterns of templates to hide, comma-separated |
| `TIGER_EMBED_MODEL`, `TIGER_EMBED_URL`, `TIGER_EMBED_KEY` | the model of the search by meaning (`off`: by words) |
| `TIGER_CACHE` | where its vectors are kept (`~/.cache/tiger`) |
| `TIGER_PROMPTS` | a folder of texts that replace those of `prompts/`, file by file |
| `TIGER_CLINGO` | clingo options for every run |

## The code

| File | What it does |
|---|---|
| `mcp_server.py`, `results.py`, `running.py`, `judging.py`, `submit.py` | the tools |
| `checks.py`, `asp.py` | an example checked; clingo in a process of its own, with a limit |
| `templates.py`, `context.py`, `semantic.py`, `drafts.py` | templates: expanded, described, searched, used in drafts |
| `mistakes.py`, `lint.py`, `debug.py`, `skills.py` | what tiger finds or says by itself |
| `node.py`, `attempts.py`, `state.py` | the folder and its record |
| `bench.py`, `isolated.py`, `template_use.py` | the benchmark |

## Tests

    python -m pytest -q tiger/tests
