# tiger

A coding agent for answer set programming (clingo 5.8). It works on a problem folder as Claude Code works on a
repository: a session per node of a problem tree, in which the model calls tools (write and edit a draft, run it,
look up templates, add examples, decompose, ask a human, done). A node is solved by an ASP program that passes its
examples. A node may be split into subproblems (`sub/<name>`, same layout), each solved in a session of its own. A
solved subproblem becomes a dumbo-asp template that its parent applies. It also goes to the shared library
(`TIGER_LIBRARY`) for other trees.

The package is self-contained: it imports nothing from `core/`, `support/` or `agent.py`.

## The approach

**The model decides how to work; tiger checks what can be checked, and says it.** Every check is computed with
clingo, not guessed from the model's words:

- every change of the draft comes back with its results on every example (pass/fail; for a failure, the constraints
  that reject the expected answer set, with a note on an aggregate that pools a variable it should count per value,
  or what the rules force instead; for an error, the line and its fix; for a timeout, whether grounding or the
  search did not end);
- a template call that maps a predicate the template does not have, or leaves an input of it unmapped and
  undefined, is pointed out (the template would get nothing);
- `compare` runs the draft against an independent encoding of the text on inputs a generator makes;
- once a node passes, tiger removes each constraint in turn and reports those that no example tests (mutants);
- when a node that applies subproblems fails, `blame` finds whether a subproblem or the node's own rules are wrong,
  with a counterexample in the subproblem's predicates;
- lint finds mistakes no test points at (interface, examples that cannot reject anything, unread outputs, ...).

Findings come back with the tools' results as `<system-reminder>` blocks, as Claude Code's do. They inform the
model and do not block it. Only a few things are refused: `done` while the examples fail, and actions that would
corrupt the tree (a hidden template, a malformed subproblem, a human's example overwritten).

**Two rules head the system prompt** (`prompts/system.md`):

1. *Run, never simulate.* clingo computes every output. To know what an output should be, the model writes a
   **scratch encoding** (the text said as directly as it can) and runs it alone. An answer that computes ground atoms
   by hand (`TIGER_TRACE_ATOMS`) or talks at length before acting (`TIGER_TALK`) is stopped and asked again.
2. *Reuse, and split when it pays.* Logic needed twice (rows and columns, two days) is written once and applied
   twice: one subproblem when it is hard to get right (a line against a run-length clue), a template of the program
   (`__template__("NAME"). ... __end__.`) when it is a few easy rules. Otherwise a node is one program while it
   stays short. When it has parts that can be stated and tested alone and are hard to get right (a general problem
   inside, a transition, a hard check), `decompose` makes each a subproblem. A step that a template already does is
   applied, not written again.

A node with no program is planned first (`plan`, `TIGER_PLAN`): its parts, the logic it needs more than once and
how that is written once, and whether to split it; `write` and `edit` are refused until then. Without this step (on
nono), the model wrote the rows' rules, then a copy for the columns, and never thought of one line check applied
twice. The plan's logic needed twice is kept (`state.json`): while the node is not split, a stall (5 changes in a row
that run and do no better, or 10 that do no better, those that do not run included) asks to make it a subproblem,
and a round that stalls ends with that request for the next round, not with a block delegated.

Decomposition is a tool, not a procedure. With `--decompose auto` (the default) it is offered at the root, and in a
subproblem once changes of it keep failing (5 in a row with no improvement). With `always` the root is split before
anything is written. With `never` nothing is split. Below `TIGER_SPLIT_LEVELS` (2) no node is split.

## A problem folder

```
problem.md              text of the problem; front matter with its interface
                            ---
                            input: [node/1, edge/2]
                            output: [cycle/2]
                            hide_templates: ["@dumbo/reachable*"]     (optional, root only)
                            clingo: [--opt-strategy=usc]              (optional: clingo's search options)
                            ---
examples/NAME.in.lp     input facts
examples/NAME.expect.yaml   what the solution must do on them (below)
holdout/                the same layout, never shown to the agent
solution.lp             current candidate; may apply templates:
                            __apply_template__("@tiger/<name>", (template_pred, my_pred), ...)   a subproblem
                            __apply_template__("@dumbo/<name>", ...)    dumbo-asp's
                            __apply_template__("lib/<name>", ...)       the shared library
sub/<name>/             a subproblem, same layout
_tiger/                 what tiger writes, apart from solution.lp:
  question.md             a question waiting for a human
  answer.md               the human's answers, read by later sessions
  memory.md               at the root: notes read by every session (as Claude Code's CLAUDE.md); `tiger memory`
  spec.md                 optional, the agent's: the problem said again (vocabulary, requirements R1, R2, ... each
                          quoting problem.md, objective, readings chosen); problem.md stays the human's
  .trace/                 tiger's working files:
    attempts/NNN/           every program recorded: solution.lp, result.json, info.md
    attempts.md             the log, for a human (`tiger show`)
    state.json              what tiger remembers (reviews, examples the model wrote, counterexamples, ...)
    conversations/          the sessions (YAML), the draft, the to-do list (out of git)
    oracle/                 compare's independent encoding and generator
    brief.md, report.md     of a subproblem: from the parent, and to the parent
```

**clingo's options.** A program may ask for clingo's search options in a line of its own,
`%! clingo: --opt-strategy=usc` (the model is told when, in the optimization skill: an optimum slow to prove).
`clingo:` in the front matter of problem.md gives a default (the node's, else the root's, for the whole tree), and
`TIGER_CLINGO` one for every run (a benchmark round with `--opt-strategy=usc`, say); a later one of an option replaces
an earlier one: the environment, then problem.md, then the program. They run wherever tiger runs clingo (examples,
holdout, judge, `run`, `tiger check`). Only options of the search are taken (`--opt-strategy`, `--opt-usc-shrink`,
`--configuration`, `--heuristic`, restarts, deletion, `--seed`, ...); those that change what tiger checks
(`--models`, `--enum-mode`, `--project`, `--opt-mode`, `--const`, `--parallel-mode`, limits, output) are refused, and
lint says so (an error: a program that asks for one is not written).

**dumbo-asp's test blocks.** `__test__("name"). ... __end_test__.` in a solution.lp: facts and dumbo-asp's
expectations (`__expect__(sat)`, `__expect_model__(...)`, `__expect_true__(...)`, ...), run by `tiger check` with the
program's rules (a row `test NAME`), never part of the program clingo runs on an input. The other way, `tiger solution
PATH --tests` (with `--template`: the node's template) writes the examples as test blocks, in each template and of the
program, for a file that dumbo-asp tests on its own; the library keeps a template with its examples so. Every
expectation has a dumbo-asp one (`contains`/`rejects` and the answer sets of `all` are `__expect_answer_set__` /
`__expect_no_answer_set__`, a `timeout` is `__timeout__`); only a judge is left out, with a `%` line saying so. An input
of more than 20,000 characters is read with `__input_file__`, relative to the node's folder. Test blocks run in
dumbo-asp's worker processes, in parallel, each stopped at its timeout (dumbo-asp 0.11).
The holdout is never exported (tiger/testblocks.py).

A tree written before `_tiger/` (with those files at the top of each node) is moved into it by `tiger migrate PATH`
(`--dry-run` to see what would move); a file whose new place is taken stays where it is, and is said so.

A subproblem's template is named after its path from the root without `sub/`: `sub/a/sub/b` is `@tiger/a/b`. Its
rules are its `solution.lp`, with every predicate outside its interface made local (`__name`). A template applied
inside a subproblem must have each of its predicates mapped explicitly (lint checks it).

Demos: `demo/mols` (a Latin square and orthogonality, each solved once and applied three times), `demo/nonogram`
(one line check applied to rows and to columns), `demo/hamiltonian` (guess and check as two subproblems),
`demo/graeco_latin`, `demo/exams` (optimization). Try `tiger status demo/exams`, `tiger check -r demo/exams`,
`tiger solution demo/exams --expand --show`.

## Examples

`NAME.in.lp` holds the input facts. `NAME.expect.yaml` holds any of these expectations:

```yaml
sat: true                       # there is an answer set (false: none)
models: 2                       # how many; or {min: 1, max: 10}
contains: ["cycle(1,2). cycle(2,1)."]   # each is the output of an answer set
rejects: ["cycle(1,1)."]        # none is
all: ["cycle(1,2). cycle(2,1)."]        # the outputs are exactly these
optimum: 7                      # the optimal cost; [7, 2] with priority levels, highest first
brave: "cycle(1,2)."            # each atom true in some answer set
cautious: "cycle(1,2)."         # ... in every one
never: "cycle(1,1)."            # ... in none
judge: "judge.py c1"            # an external checker (stdin: output atoms; exit 0 accepts)
timeout: 60                     # seconds per clingo call (default 20)
```

Outputs are answer sets projected on the output predicates. With weak constraints, every expectation refers to the
optimal answer sets. The human's examples count first. An example the model wrote may be wrong: the model may
correct it, or keep it as disputed when the solution passes every example of the human (the attempt is then
**accepted**). The model's examples stay small and basic, one thing each on the smallest input that shows it: one of
more than `TIGER_EXAMPLE_FACTS` (15) input facts, or of more than 4 answer sets listed or counted, is left out (a
wrong example costs more than a missing one). `holdout/` is checked by `tiger check`, `tiger test` and `tiger status`, reported apart, and never
shown to the agent.

## Templates and skills

The session prompt has an **index** of the templates: dumbo-asp's by topic (one line each, utilities left out), the
tree's solved subproblems, and the shared library while it is small. `find_templates` searches them by meaning
(`tiger/semantic.py`: an embedding model of the server, `TIGER_EMBED_MODEL`, cached in `TIGER_CACHE`; by words
without one). `template` gives one's documentation (never its rules). `run` with `draft: false` shows what it does
with a mapping. `tiger templates PATH [NAME] [--search WORDS]` does the same at the terminal; the list is by topic
(dumbo-asp's, then `shared library` and `this tree`), each template with its interface (in -> out), what it does
and the nodes that apply it, a family (one template per arity) in one row, its guaranteed variant marked:
`--topics` counts them, `--topic TEXT`, `--source dumbo|lib|tree` and `--used` filter, `--hidden` adds the hidden
ones, `--json` gives all that is known of each (meanings of the predicates, example call, description).

**Hidden templates** (`hide_templates` in the root's front matter, or `TIGER_HIDE_TEMPLATES`) are left out of the
prompts and cannot be applied. They test whether the agent can write what a template does.

**Skills** (`prompts/skills/NAME.md`) are notes on ASP for kinds of problems: choices, grids, reachability, planning,
optimization, templates, examples, debugging, grounding, decomposition. The prompt lists them, and `skill` gives
one. tiger also pushes one once a session when it sees its symptom: a timeout (grounding), an optimum to meet, an
untested constraint, a node stuck on the same failures.

## The agent

`tiger solve PATH` runs a session on each node that needs one: subproblems not solved first, then the node.
Sessions run on [Pydantic AI](https://ai.pydantic.dev), and tiger drives the loop one request at a time
(`tiger/llm.py`, `tiger/session.py`). That way it controls turns, the deadline, reminders, compaction, and a stream
watched for answers that loop or reason too long. The folder is the only state: a new session (or a human) goes on
from what the folder says.

**The session prompt** (`tiger/context.py`, `prompts/session.md`) has: a status line, the problem and its interface,
the examples (the model's marked as possibly wrong), the subproblems with their status and reports, the solution and
its results, lint issues, the templates and skills, the memory, a waiting draft, and the to-do list.

**The tools** (`tiger/tools.py`; each returns what the model is told):

| tool | what it does |
|---|---|
| `plan` | on a node with no program, before its first draft: its parts (they become the to-do list), the logic needed more than once and how it is written once (a template of the program, or one subproblem applied twice), and whether to split it (then `decompose` comes next) |
| `write`, `edit` | the whole draft, or an exact piece of it; the draft's results on every example come back. A draft that does better than every attempt, or passes every example, is recorded as an attempt and becomes the solution |
| `read`, `check` | the draft with line numbers; its results again (after `add_examples`) |
| `run` | the draft (or rules alone, `draft: false`) plus rules of the moment, on an example by name or on facts: up to 3 answer sets, restricted to `show`, saying whether there are more. With no answer set, it names the draft's constraints that reject the input. The same reading call made twice in a row, with nothing in between, is not run again |
| `compare` | the draft against an independent encoding, on up to 30 small inputs from a generator (both ASP, kept in `_tiger/.trace/oracle/`); the inputs where they differ, smallest first. A generator that makes fewer than 5 inputs is said to be little evidence; the facts every compared input had are named. Where the examples say what an answer must be and not which ones there are (contains, judge, sat), a program agrees when the encoding accepts each of its answers (it may find fewer) |
| `template`, `find_templates`, `skill` | documentation, search, notes |
| `add_examples` | examples, for a requirement none tests or to correct one of the model's; the human's are never replaced |
| `specify` | optional, at the root: `_tiger/spec.md` (vocabulary, requirements quoting the text, readings). Once written, `done` wants a rule tagged with each requirement (`% R2: ...`) |
| `todo`, `remember` | the model's to-do list (as TodoWrite); a note in `_tiger/memory.md` for later sessions |
| `decompose` | subproblems by name, text and interface (examples, brief and code optional); each solved in a session of its own (siblings in parallel, `TIGER_SUBAGENTS`), its outcome returned. With `split_program`, the current program is split as it is, and the split must behave as the program on the examples |
| `delegate` | one block of the draft (its rules, copied) to a subagent, while the session goes on: the interface is inferred (what the block defines and the rest reads is output, what it reads and does not define is input, the rest private); the subproblem starts from the block's rules, with regression examples (the block's input and output on each example the draft passes) and the parent's failures in its text. When it ends, its call replaces the block if the draft passes at least as many examples with it; else the block stays. Refused for a block tangled with the rest (more than 8 shared predicates), defined partly outside it, doing nothing the rest reads, or only checking helpers that other rules of the draft derive (those rules may be what is wrong) |
| `subproblem` | a session on a subproblem again (a blamed one gets its counterexample first) |
| `interface` | in a subproblem: inputs it needs and was not given (the parent is told) |
| `ask` | a question for the human: answered at once at a terminal (`solve`, `chat`), with a proposed answer from the model as a reviewer of the whole problem: Enter accepts it (recorded as the model's proposal, accepted), an answer of your own replaces it, `wait` leaves the node waiting (`TIGER_PROPOSE=0`: no proposal); otherwise the node waits. In auto mode (`--auto`, `TIGER_AUTO=1`) the model answers as a reviewer that sees the whole problem, marked as such |
| `done` | ends the session; refused unless the node passes its examples, or fails only examples the model wrote while it passes every example of the human (those are then kept as disputed, and the attempt accepted). Once each, it asks for an input the session ran that tells an untested constraint apart, for a comparison (`TIGER_COMPARE`), and at the root for a review of the tree (`TIGER_REVIEW`) |

**Subproblems are isolated subagents.** Each sees its own text, interface, examples, the parent's brief, and the
meaning of its shared predicates. It does not see the parent's conversation or the other parts. It reports back
(`report` of `done`, kept in `_tiger/.trace/report.md`). Its predicates are its own; the parent remaps them with
`__apply_template__`. A split is refused when two subproblems have the same interface and say the same thing (one
subproblem, applied twice), or when one has the interface of a node already in the tree (apply that one). A node
that is done **sets aside** subproblems it no longer applies (kept in `sub/`, recorded in `state.json`).

**Rounds.** A session is a round. It ends when it stalls: 8 changes of the draft in a row that do no better than
the best attempt (`TIGER_ROUND`), or the same call made 4 times in a row (a write that leaves the program as it was,
or an edit of comments alone, counts). The next round, up to `TIGER_ROUNDS` on a node, starts with a fresh context
from the best attempt (the last round's draft set aside), with how the last round ended and a summary of the
attempts. A round waits at its end for the subagents of the blocks it delegated, and their calls go in when they
help, so the next round starts from them.

**Stopping, resuming, compaction.** The draft is saved at every change and the conversation at every turn.
While `tiger solve` works at a terminal, the box at the bottom of its screen takes a note for the model, as
`/btw TEXT` does in `tiger chat`: it reads it with its next turn, without stopping (one written as it calls done
keeps the session going). Enter sends; alt+enter starts a new line.
`tiger solve` after a stop starts a new session from the draft. `--resume` goes on with the conversation itself,
shown first, however it ended (after done or ask too, on a solved node as well: the session is told how it ended).
When a call uses 75% of the context window, the model summarizes the conversation (`prompts/compact.md`) and the
session goes on from the summary (`--resume --compact` does it by hand). An answer cut at the token cap, or caught
repeating itself, is asked again once.

**Between sessions** tiger solves the subproblems that are not solved first, compares a split kept aside once its
parts are solved, and adds solved subproblems to the shared library.

## Attempts

Every recorded program is an attempt (`_tiger/.trace/attempts/NNN/`). `solution.lp` is the best: the human's examples passed
first, then all examples. A `solution.lp` edited by hand is recorded as `manual` and stays even when it is worse.
`tiger attempts PATH --restore N` puts an attempt back.

## Checks without an LLM

- **Lint** (`tiger check --lint`, and before every `check`): a malformed interface; facts or expected atoms outside
  the interface; a solution that defines its input or does not expand; examples that cannot reject a solution that
  accepts too much; an applied subproblem none of whose outputs is read; a rule commented out "for now"; an
  undefined predicate; a subproblem not applied.
- **Untested constraints** (`tiger/mutants.py`): once a node passes, each of its own constraints is removed in turn.
  Those no example notices are either implied by the other rules or untested. Only the text tells which.
- **Blame** (`tiger/blame.py`, `tiger blame PATH [--write]`): one application at a time is replaced by a free choice
  of the subproblem's outputs. If the rest can then give the expected answer set and the subproblem cannot, the
  subproblem is to blame, with a counterexample in its own predicates.
- **The transpiled program**: `tiger solution PATH --expand [--show]` gives plain ASP with every template expanded,
  deterministic (local names carry the node's prefix and a counter): `... | clingo - instance.lp 0`.

## Commands

`poetry install` installs `tiger` (or `python -m tiger`); Python 3.13+.

```bash
tiger init PATH --input node/1,edge/2 --output cycle/2   # a problem
tiger init PATH --text TEXT.md --examples DIR [--output ...]   # a problem from its text and examples (checked first)
tiger sub PATH NAME --input ... --output ...              # a subproblem
tiger migrate PATH [--dry-run]                            # a tree of the layout before _tiger/, moved into it
tiger status PATH | show PATH | solution PATH [--expand | --tests [--template]] | attempts PATH [--restore N] | draft PATH [--submit]
tiger templates PATH [NAME] [--search WORDS] [--topic T] [--topics] [--source S] [--used] [--json] | skills [NAME] | memory PATH [--add TEXT]
tiger check PATH [-r] [--lint] | test PATH | run PATH RULES.lp EXAMPLE|FACTS.lp | blame PATH [--write]
tiger solve PATH [--hint TEXT] [--turns N] [--decompose auto|always|never] [--split] [--resume [--compact]] [--auto] [-v]
tiger chat PATH [--resume]       # one conversation; /help, /check, /draft, /todo, /memory, /decompose, /compact
tiger examples PATH [--count N]  # the agent writes examples from the text
tiger replay CONVERSATION [--all] [--as-is]   # a saved session's tool calls made again by tiger as it is now
tiger ping | library list|add|check | bench ...
```

Programs are coloured as ASP with dumbo-asp's constructs (`tiger show`, `solution`, `draft`, the live session:
tiger/highlight.py), with the categories of dumbo-asp's own grammar for editors. To see `solution.lp` and the
examples the same way in an editor, install the **dumbo-asp** extension in VS Code (`code --install-extension
dumbo-asp.dumbo-asp`), or add the bundle `editors/dumbo-asp.tmbundle` of the dumbo-asp repository to PyCharm
(*Settings → Editor → TextMate Bundles*); both apply to `.lp` files.


`tiger replay` tries a change to tiger's rules on real sessions before a benchmark. It makes every tool call of a
saved session again on a copy of the tree, and prints the calls whose answer changed (exit code 1 when some did).

## Benchmark

`tiger bench` makes a tree from each problem of `benchmarks/problems` and runs `tiger solve` on it, up to
`--sessions` and `--minutes`. Then it scores the holdout. The examples are the problem's example and its smallest
and largest instances; the holdout is the others. Expectations come from the problem's criterion: the official
solution, the reference encoding's answer sets, or the contest's checker (`judge`). The `*_scratch` problems hide the
dumbo-asp templates that are the whole problem. `--library` shares a library across the problems of a run. `--generated-templates` makes tiger's generated templates visible (hidden by default): the six it registers in dumbo-asp's core from `generated.template.asp`, written from logic sessions wrote again and again (tree centroids, an undirected forest, cells enclosed in a grid, no repeated state, a running total, rectangular regions); a round with and one without tells whether they help.
`--agent claude-code` runs Claude Code headless on the same tree and LLM server as a baseline (`tiger/proxy.py`
records its conversation); `--agent claude-asp` runs it with tiger's plugin and CLAUDE.md, `--agent kilo` runs Kilo
with tiger's MCP server and AGENTS.md (below). They find the judge outside their folder (`TIGER_JUDGE_ROOT`): they
cannot read the checker's code, as tiger's agent cannot. On the LLM server, Claude Code is told how to call its tools
(`--append-system-prompt`: a small model wrote them as text, which ended its turn), and one that stops with examples
failing is asked again in its session, up to 5 times.

```bash
tiger bench --list
tiger bench -p sudoku_scratch,hashi -n 3 --minutes 20 --label smoke
tiger bench --prompts my-prompts/ --label ablation     # prompt files replacing tiger's
```

Results go to `results/tiger-bench/<time>-<label>/`: `summary.md` (holdout, examples, status, minutes to the first
pass, turns, nodes, attempts, tool calls, templates, tokens), `runs.jsonl`, and every tree. `runs.jsonl` records the
template use of each run (`tiger/template_use.py`): `templates` (the library's, the program's own and the subproblems'
applied in the final programs, with how many times; `defined`; `reused`, the own ones applied twice or more in a
program; `step_lines`, the `% step: ... -> TEMPLATE` lines) and `template_tools` (calls of `find_templates` and
`template`; `errors`, the tool failed; `missing`, no template of that name, or a hidden one).

## Claude Code

`tiger/claude_code.py` lets Claude Code be the agent and tiger the checks. `tiger claude plugin DIR` writes a plugin
(then `claude --plugin-dir DIR`):

- skills: tiger's (`prompts/skills`), as `tiger-asp:NAME`, with tiger's tool names said as commands (`tiger run`,
  `tiger templates --search`);
- a PostToolUse hook (`tiger hook post-edit`): after each Write or Edit of a node's `solution.lp`, its results on
  every example come back to the model, as tiger's `write` and `edit` give them (errors with their fixes, the
  constraints that reject an expected answer set, timeouts, template calls that read nothing, untested constraints
  once all pass, the skill a symptom calls for);
- a Stop hook (`tiger hook stop`): stopping is refused while an example fails (5 times at most in a session).

`tiger claude guide PATH --write` writes `CLAUDE.md` into a problem folder: tiger's system prompt for Claude Code
(`tiger/claude/CLAUDE.md`). On a local model through Ollama, a reasoning budget (`thinking.budget_tokens`) is not
kept, but `max_tokens` is: `tiger bench --agent claude-asp` sets `CLAUDE_CODE_MAX_OUTPUT_TOKENS` to
`TIGER_CLAUDE_MAX_OUTPUT` (8000), so that a monologue is cut, as `TIGER_THINK_TOKENS` cuts tiger's.

## MCP and Kilo

`tiger mcp PATH` is tiger as an MCP server on stdio (`tiger/mcp_server.py`), for the problem folder PATH, so that any
agent that speaks MCP gets tiger's checks: `write_solution` and `edit_solution` answer with the results on every
example (what the Claude Code hook gives), `check`, `run` (some rules on one input), `find_templates`, `template`
and `skill`.

The server keeps in the folder what a tiger session keeps, so that tiger's commands show an MCP agent's work: each
`solution.lp` written or checked is an attempt (`tiger attempts`, `attempts.md`), its action the tool that wrote it
(`write_solution`, `edit_solution`) and its model the client as it named itself (`kilo 7.10.0`); every call and its
answer go in `_tiger/.trace/conversations/mcp-TIME-PID.yaml`, in tiger's conversation format, saved after each call
(`ended: closed` when the client went away). It is not named `NNN-session.yaml`: `--resume` goes on with tiger's own
sessions only. The server sees the agent's calls, not its text. `tiger bench` brings the attempts, `attempts.md` and
these files back from the agent's copy of the tree.

`tiger bench --agent kilo` runs Kilo (`kilo run`, headless) on that server, with its own configuration in a
temporary home: the LLM server's OpenAI-compatible API, Kilo's editing tools denied (`solution.lp` is written through
tiger's tools), a shell for clingo and commands that only read, and `AGENTS.md` (`claude_code.guide`, MCP variant).
A run that stops with time left (an answer cut at `TIGER_CLAUDE_MAX_OUTPUT`, examples failing) is asked to go on in
the same session, 5 times at most. `TIGER_KILO` names the kilo command (default: `kilo` on the PATH).

`tiger solve PATH --agent kilo` (`tiger/kilo.py`) has Kilo work on the node instead of tiger's own loop, shown as
a tiger session on the screen (or as lines with `--plain`): a turn per step, its text, each tool call with its result.
Kilo is configured as `tiger bench --agent kilo` configures it, in the node's folder; tiger's guide reaches it as an
instruction file of its configuration, so no `AGENTS.md` is written there. What you write in the box stops the step
and goes to Kilo in the same session; Ctrl-C stops it; a run that stops with examples failing is asked again, 5 times
at most. Its events are kept as `_tiger/.trace/conversations/kilo-TIME.jsonl`, next to the MCP server's record. No
`--resume`, `--decompose` or `--turns` with it.

## Settings

Environment or `.env`; `TIGER_*` first, then the names the rest of the repository uses.

| variable | default |
|---|---|
| `TIGER_PROVIDER` / `PROVIDER` | `ollama` (its OpenAI-compatible API, and `/api` for the rest), or `openai`: OpenAI itself, or any OpenAI-compatible endpoint with tool calls (vLLM, an Ollama server's `/v1`, ...). Default: `openai` when the URL ends with `/v1`, else `ollama`. On OpenAI itself, `TIGER_THINK` goes to Pydantic AI's `thinking`: the model's profile picks its `reasoning_effort` and drops what a reasoning model refuses (temperature, top_p); `top_k` is not sent |
| `TIGER_MODEL` / `MODEL_NAME` | `gpt-oss:20b` |
| `TIGER_OLLAMA_URL` / `TIGER_BASE_URL` / `PROVIDER_BASE_URL` | `http://localhost:11434`; with `openai`, `https://api.openai.com/v1` |
| `TIGER_OLLAMA_KEY` / `TIGER_API_KEY` / `PROVIDER_API_KEY` / `OPENAI_API_KEY` (openai only) | none |
| `TIGER_THINK` / `THINK` | the model's (`true`, `false`, `low`, `medium`, `high`) |
| `TIGER_TEMPERATURE`, `TIGER_TOP_P`, `TIGER_TOP_K`, `TIGER_PRESENCE_PENALTY`, `TIGER_SEED` | 0.6, the model's |
| `TIGER_NUM_CTX` / `NUM_CTX` | the context window the server has the model loaded with (else this, else 65536); for compaction |
| `TIGER_MAX_TOKENS` | 32768: an answer's tokens (0: no cap) |
| `TIGER_THINK_TOKENS` | 8000: reasoning with no text or call, then the answer is cut and asked again (0: off) |
| `TIGER_CLINGO` | none: clingo's search options for every run (`--opt-strategy=usc`); recorded by `tiger bench` |
| `TIGER_PROVIDER=claude-code` | Claude Code as tiger's model, on its own login (tiger/claude_backend.py): tiger keeps its loop, each turn is a `claude -p` run whose only tools are the session's, served over MCP by the tiger process |
| `TIGER_CLAUDE_MODEL` | Claude Code's default: the model of `TIGER_PROVIDER=claude-code`, and of `tiger bench --claude-login` (opus, sonnet, haiku, a full name) |
| `TIGER_CLAUDE_STEPS` | 40: tool-calling steps of one Claude Code turn, at most |
| `TIGER_CLAUDE_EFFORT` | none: Claude Code's effort level for `TIGER_PROVIDER=claude-code` |
| `TIGER_CLAUDE_LOGIN` | off (`tiger bench --claude-login`): the agents claude-code and claude-asp on Claude Code's own login and models, not on the LLM server (no recording proxy) |
| `TIGER_TRACE_ATOMS` | 12: ground atoms computed by hand before a tool call, then stopped (0: off) |
| `TIGER_TALK` | 1500: characters before the first tool call, then stopped (0: off) |
| `TIGER_LLM_TIMEOUT` | 900 seconds |
| `TIGER_TURNS` | 40: turns of a session |
| `TIGER_ROUND`, `TIGER_ROUNDS` | 8: changes in a row that do no better before a round ends (0: never); 4: rounds on a node in one run |
| `TIGER_DECOMPOSE` | `auto`, `always` or `never` |
| `TIGER_SPLIT_LEVELS` | 2: the levels whose nodes may be split |
| `TIGER_SUBAGENTS` | 3: sibling subproblems solved at once |
| `TIGER_PARALLEL` | 4: examples checked at once |
| `TIGER_PLAN` | on: a node with no program is planned before its first draft (0: off) |
| `TIGER_EXAMPLE_FACTS` | 15: input facts at most in an example the model writes |
| `TIGER_COMPARE`, `TIGER_REVIEW` | on: `done` asks once for a comparison, and at the root for a review (0: off) |
| `TIGER_PROPOSE` | on: at a terminal, a question comes with a proposed answer (0: off) |
| `TIGER_AUTO` | off: questions answered by the model as a reviewer |
| `TIGER_EMBED_MODEL`, `TIGER_CACHE` | `qwen3-embedding:8b` (on OpenAI itself `text-embedding-3-small`; with `openai`, through `/v1/embeddings`), `~/.cache/tiger` |
| `TIGER_LIBRARY` | none: the shared library's folder |
| `TIGER_PROMPTS` | none: a folder of prompts replacing tiger's, file by file |
| `TIGER_HIDE_TEMPLATES` | none: template patterns hidden for one run |
| `TIGER_GENERATED_TEMPLATES` | off: tiger's generated templates (`generated.template.asp`, proposed to dumbo-asp as `@dumbo/...`) visible |

## Tests

```bash
poetry run pytest tiger/tests          # the agent's tests use a scripted LLM: no server needed
poetry run pytest tiger/tests --cov
```
