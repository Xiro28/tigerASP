# tiger (proposal)

An agent that works on a problem folder as Claude Code works on a repository: one session per node, in which the
model calls tools (write and edit a draft, run a part, read a template's documentation, add examples, decompose,
ask a human, done). A node is solved by an ASP program, which may apply templates, or
decomposed into subproblems (in `sub/<name>`, with the same layout), each solved in a session of its own first. A solved subproblem becomes a dumbo-asp template that its parent applies, and goes to the shared library
(`TIGER_LIBRARY`) for other trees.

The package is self-contained, next to the rest of the repository: it imports nothing from `core/`, `support/` or
`agent.py`.

## A problem folder

```
problem.md              text of the problem; front matter with its interface
                            ---
                            input: [node/1, edge/2]
                            output: [cycle/2]
                            ---
spec.md                 the problem said again by the agent (specify; problem.md stays the human's): vocabulary,
                        requirements R1, R2, ... each quoting problem.md, objective, readings chosen
examples/NAME.in.lp     input facts
examples/NAME.expect.yaml   what the solution must do on them (below)
holdout/                the same layout, never shown to the agent (below)
solution.lp             current candidate; may apply templates:
                            __apply_template__("@tiger/<name>", (template_pred, my_pred), ...)
                            __apply_template__("@dumbo/<name>", ...)    dumbo-asp's
                            __apply_template__("lib/<name>", ...)       the shared library (TIGER_LIBRARY)
attempts/NNN/           every code tried: solution.lp, result.json (each example), info.md (action, from, hint,
                        model, conversation, time, passed/total; the reason)
attempts.md             the log, for a human: one entry per attempt, decomposition, new examples
state.json              what tiger remembers (tiger/state.py): reviews done, the examples the
                        model wrote or that were kept against a solution, counterexamples, sharing, accepted attempts; written only
                        by tiger
conversations/          the LLM exchanges, as YAML: prompts, reasoning, tool calls and results, and how each
                        session ended; draft.lp, the draft (when it is not the solution); todo.yaml, the agent's to-do list (not in git)
memory.md               at the root: notes for every session of every node of the tree (as Claude Code's CLAUDE.md)
sub/<name>/             a subproblem, same layout (its own sub/ for its subproblems), with brief.md (what the
                        parent's session told it) and report.md (what its last session reported back)
```

A subproblem's template is named after the subproblem names from the root, without `sub/`: `sub/a/sub/b` is
`@tiger/a/b` (the root's is `@tiger`: every template name starts with `@`, as dumbo-asp's do, so that a name
is not written without it; a tree written before, with `tiger/...`, is read as `@tiger/...`). The template of a node is its `solution.lp`, with every predicate outside its input/output made local (`__name`).
Inside a template, map every predicate of an applied template explicitly, e.g.
`(reach, reached)`. Otherwise the predicate it defines keeps its global name.

`demo/mols` shows a split made and reused, though not one that is needed: three mutually orthogonal Latin squares. A Latin square (`sub/latin`) and the
orthogonality of two squares (`sub/orthogonal`) are general problems, each solved and tested once and applied
three times with different mappings (three squares, three pairs); the root only connects them. Every application
matters: without any one of the six, some example fails (three orthogonal squares of order 3 do not exist, so
`order3` needs all three pairs checked). dumbo-asp has `@dumbo/Latin Square`, which the root could apply instead of
`sub/latin`, and `@dumbo/Graeco-Latin squares` is two orthogonal squares; the demo hides them
(`hide_templates: ["@dumbo/*Latin*", "@dumbo/Sudoku"]`), so that the agent writes its own.
Run from its text and examples alone, the agent encodes it directly (twice in two runs, all examples and the
holdout passed): one Latin rule quantified over the squares and one orthogonality rule over the pairs `K < L` say it
in 9 rules, as readable as the split, which needs six template calls. An index over the copies gives the reuse a
template would.

`demo/nonogram` is a larger tree, split by hand for readability: rows and columns obey the
same rule, so that rule is one subproblem (`sub/line`: every line reads as its clue) applied twice, to the rows
and, through a transposition, to the columns; reading a line as runs is general too (`sub/line/sub/runs`, a
run-length encoding), so `line` applies it. No node has more than 5 rules, and nothing is written twice; a direct
encoding writes the run logic once for the rows and once for the columns. The expectations come from a separate
reference encoding (it places each block of each clue); the holdout has 10x10, 15x15 and 20x20 grids.
`@dumbo/runs in line` is `sub/line/runs`, so the demo hides it.
Run from its text and examples alone, the agent encodes it directly in 11 rules (all examples and the holdout
passed, and the four examples it added were right): rows and columns each get their own copy of the run rules,
side by side, and at that size the copies read as easily as the split. Splitting pays off only past what one
encoding gets right; neither demo reaches that.

`demo/hamiltonian` shows the mechanics on a small tree: the root applies `@tiger/guess` and `@tiger/connected` (in
`sub/guess`, `sub/connected`); the latter applies `@dumbo/reachable nodes`. The demo hides the templates that
would be the whole connectivity check (`@dumbo/connected graph`, strongly connected components, simple paths), not
reachability, a building block. As a decomposition it does not pay
off (one structure split into its guess and its checks, each applied once).

`demo/graeco_latin` is the benchmark's `graeco_latin` (`graeco_latin_scratch`: the examples are its example and
two instances, the holdout the other two) with no solution: dumbo-asp's `@dumbo/Graeco-Latin squares` is the whole
problem, and the agent solved it with that one call (and the mappings), so the demo hides it, with the other Latin
squares and Sudoku. The agent must write the program: a guess of a pair per cell, the clues, the two Latin squares
and the pairs used once (8 rules by hand).

`demo/exams` optimizes: `@tiger/schedule` (in `sub/schedule`) gives every exam a slot under the hard constraints, and
`@tiger/spread` (in `sub/spread`) has only a weak constraint, so its examples test a cost (`optimum`) and nothing
else. The examples of the root expect the optimal timetables (`optimum`, `all`, `models`, `cautious`, `rejects`
with a timetable that is valid but not optimal), and `holdout/week` is a larger instance. Try
`tiger status demo/exams`, `tiger check -r demo/exams`, `tiger expand demo/exams --show`.

## Templates shown to the agent

As Claude Code lists its skills, the session prompt has an **index** of the templates, not a ranking: every
dumbo-asp template by topic (graphs, closures, sets and counting, grids, Latin squares), name and one line; the
debugging and utility topics are left out (never a part of a solution), and so are the hidden templates. Then the
solved subproblems of the tree, and the shared library, whole while it has at most 5 templates. The index is about
1,200 tokens, and the same for every problem of a kind: no search on the problem's text decides what the model
sees (a word-overlap ranking on the whole text, used before, listed `Diagonal Latin Square` for slant because of
the word "diagonal", and left out `cycle detection`).

Searching is the model's: `find_templates` takes its own words for one part ("no cycle among the chosen edges")
and gives the best matches of dumbo-asp, the shared library (the only way to it once it is large) and the tree.
The search is by meaning (`tiger/semantic.py`): every template (name, topic, description, predicates) is embedded
by an embedding model of the server (`TIGER_EMBED_MODEL`, default `qwen3-embedding:8b`, through Ollama's
`/api/embed`), cached on disk (`~/.cache/tiger/embeddings`, once: some 15 s for the catalogue), and the query is
compared with them; the best two by words that meaning ranked lower are added. dumbo-asp's own search counts words
only ("rows and columns as lines" put `line of sight in grid` before `lines of grid`; "no two queens share a row"
found no template of groups). With no embedding model, or the server down, the search is by words.
`template` gives the documentation of one (what it does, the shape of each predicate, an example call; never its
rules), and `run` shows what it does with a mapping. The system prompt says when to apply one: when it does exactly
a part of the node, as the text means it; otherwise the model writes the rules. The skill `templates` shows how
to map and reshape. `tiger templates PATH` lists them all.

## Skills

Notes on ASP for kinds of problems, as Claude Code's skills are: `tiger/prompts/skills/NAME.md`, each with a
one-line `description` in its front matter. The session prompt lists them (name and description), and the `skill`
tool gives the whole note: `choices` (choice rules, bounds, counts per item, value and group), `grids` (neighbours,
lines, order along a line, points between cells), `reachability` (connectivity, cycles, closure, distances written
by hand), `planning` (steps, preconditions, effects, inertia, the shortest plan), `optimization` (weak constraints,
what is counted once, priorities), `templates` (mappings, changing the shape of the data, reading the output back,
applying one twice), `examples` (what each expectation tests, an input that only one constraint decides),
`debugging` (showing helpers, naming the constraint that rejects an answer set) and `grounding` (a timeout:
grounding or search, and what to change).

A model may not ask for a note it needs, so a skill may also name a symptom (`push`) that tiger detects itself:

| push | symptom | given |
|---|---|---|
| `timeout` | an example of the draft timed out | with the results of `write` or `edit` |
| `optimum` | an example expects an optimal cost | with the session prompt |
| `untested` | the solution passes every example also without some constraint | when a draft is recorded |
| `stuck` | the node fails the same way attempt after attempt | when a draft is recorded |

A pushed skill comes as a `<system-reminder>`, once a session (not at all if the model asked for it first). Errors
that have a fix of a line or two (`=<`, `not (...)`, an unsafe variable…) are not skills: the results give the fix
with the error (`checks.HINTS`). `TIGER_PROMPTS` replaces a skill with its own `skills/NAME.md`, adds one, or
leaves one out with an empty file.

## Hidden templates

To see whether the tool can reinvent a template, hide it: the root's `problem.md` lists names or glob patterns in
its front matter, for the whole tree.

```yaml
---
input: [node/1, edge/2]
output: [cycle/2]
hide_templates: ["@dumbo/reachable*", "lib/*"]
---
```

dumbo-asp's utilities (exact copy, collect arguments: one rule each, clearer written out) are hidden in every
tree. `TIGER_HIDE_TEMPLATES` adds patterns for one run (comma-separated). A hidden template is left out of the prompts
and of `tiger templates` (which lists the hidden ones apart), and it cannot be applied: the model may know
dumbo-asp's templates by heart, so applying one anyway, directly or through a subproblem or a library template, is
an error, which `write`, `edit` and `decompose` give back to the model. `tiger lint` warns about a
pattern that matches no template (a typo).

## Examples

An example is two files: `NAME.in.lp`, the input facts, which clingo can read directly, and `NAME.expect.yaml`,
its expectations, any of these:

```yaml
sat: true                       # there is an answer set (false: there is none)
models: 2                       # how many answer sets; or {min: 1, max: 10}
contains: ["cycle(1,2). cycle(2,1)."]   # each is the output of an answer set
rejects: ["cycle(1,1)."]        # none is the output of an answer set
all:                            # the outputs of the answer sets are exactly these (enumeration)
  - "cycle(1,2). cycle(2,1)."
optimum: 7                      # the optimal cost; [7, 2] with priority levels, highest first
brave: "cycle(1,2)."            # each atom is true in some answer set
cautious: "cycle(1,2)."         # ... in every answer set
never: "cycle(1,1)."            # ... in no answer set
judge: "judge.py c1"            # an external checker accepts every answer set (up to 2): a Python script (path
                                #   from the root of the tree) with its arguments, the output atoms on stdin, one
                                #   per line; exit code 0 accepts (tiger bench writes one for the contests' checkers)
timeout: 60                     # seconds per clingo call for this example (default 20)
```

- **Outputs** are answer sets projected on the output predicates, so `models` and `all` count distinct outputs.
  Answer sets that differ only in auxiliary atoms count once.
- **When the solution optimizes** (weak constraints, `#minimize`), every expectation refers to optimal answer
  sets. An expected output must be optimal, and a rejected one may still be an answer set that is not optimal.
- **A test reports every failing expectation**, with an answer set found when that helps, e.g. "missing: ...;
  not expected: ...".

## Holdout instances

`holdout/` has the same layout as `examples/`. `tiger check`, `tiger test`, `tiger status` and `tiger lint` include
it, reported apart. The agent never sees it: not in its prompts, not in the lint issues it is given, not in the
results of its attempts, which are always on `examples/` only. It tells a solution that generalizes from one that
only fits the examples it was written for.

## Lint

`tiger lint` finds mistakes that no test points at. `check` shows them too, before running the examples.

- **Errors:**
  - a malformed interface;
  - input facts of a predicate that is not an input, or expected atoms that are not outputs;
  - an example file that cannot be read;
  - a solution that defines its own input, or that does not parse or expand.
- **Warnings:**
  - a predicate used but never defined, or an output never defined;
  - a subproblem that is not applied;
  - an example file with no matching `.in.lp`, or an example with no expectations;
  - examples that cannot reject a solution that accepts too much.

## Constraints no example tests

When a node passes all its examples, `tiger check` removes each integrity constraint and weak constraint of its
solution in turn, and runs the examples again. A constraint whose removal no example notices is reported: either it
is not needed, or the examples are too weak to catch a solution without it. Only the solution's own statements are
removed, not the rules of the templates it applies. The result is kept in `attempts/NNN/mutants.json`, and computed
again only when the solution, the examples or the applied templates change.

The two cases are told apart only by the text, so the warning names both ("the other rules imply it, or no example
tests it"). In nono, of six such warnings, two were real gaps (a row or column with no clue: wrong answer sets
without it on 3×3 inputs) and four were implied by the counting of runs (no input of 668 told them apart). The
agent is told this in the reminder, with what a testing example looks like (sat false, all or models: a `rejects`
of an output that other rules reject too tests nothing), and after `add_examples` whether the examples it wrote
test the constraints it was told of: those tested now, and those that its new examples still pass without.

## Where the failure is (blame)

A node that applies solved subproblems and still misses an expected answer set is wrong in its own rules or in a
subproblem whose examples (written by the model) missed a mistake. `tiger/blame.py` tells which, with clingo: one
application at a time is replaced by a free choice of the subproblem's outputs (over the constants of the example
and the numbers up to the largest one). If the rest of the program can then give the expected answer set, and the
subproblem cannot give any output that works on the input the node gives it, the subproblem is to blame, and that
input with what the node needs is a **counterexample** in the subproblem's own predicates. If even with every
application free there is no answer set, the node's own rules are to blame. Only failures that miss an answer set
are looked at (a stub accepts more, so it cannot explain a program that accepts too much).

The agent sees it in "Where the failure is" and in a note when a draft is recorded; its tool `subproblem` writes it into the
subproblem as an example (`from_parent_<example>`, the model's, so it may be disputed there) and starts a session
there: the subproblem then fails and is fixed first, alone. The result is kept in `attempts/NNN/blame.json`. `tiger blame PATH` prints it.

## The transpiled program

`tiger expand PATH` gives the solution with every template expanded: plain ASP that
clingo reads with no tiger and no dumbo-asp around it. It is highlighted on a terminal and plain when piped or
written to a file:

```bash
tiger expand PATH --show | clingo - instance.lp 0    # --show: #show only the output predicates
tiger expand PATH -o encoding.lp
```

The expansion is the same text every time: dumbo-asp names the local predicates of each application with the
node's prefix and a counter (`__reached_tiger_5` at the root, `__runs_tiger_line_3` in `sub/line`), not with
random ids, and the expansions of different nodes have different local names.

## Templates in practice

- Only the templates a solution applies are expanded, also when they apply other templates. A broken
  subproblem that is not applied does not matter.
- Template errors name the subproblem and its file.
- Each application of a template pays its own costs. clingo counts a cost tuple only once, so dumbo-asp (from 0.5)
  adds the application's id to the tuple of every weak constraint and `#minimize` element of an application. This
  holds for two templates penalizing the same tuple, one template applied twice, and templates applied inside
  templates. The solution's own weak constraints are left as they are.
- To share a penalty between applications (count a tuple once), make it part of the interface: the subproblem
  derives it as an output, e.g. `penalty(X)`, and the parent writes one weak constraint on it,
  `:~ penalty(X). [1@1,X]`.
- A subproblem that applies a template must map that template's predicates in the call, e.g. `(reach, reached)`.
  Otherwise, once the subproblem is a template, it reads `__reach` while the applied template defines `reach`.
  `tiger lint` reports it as an error.
- Helper predicates are made local by name and arity: with `p/1` an input, a helper `p/2` becomes `__p/2`.

## Attempts

Every draft that does better than the best attempt, or passes every example (or a decomposition's program),
records an attempt. So does a `solution.lp` edited by hand: the next command that
looks at the node records it as `manual`. `solution.lp` is the best attempt. A new attempt replaces it only if
it is at least as good as every earlier one: the examples of the human passed first, then all the examples passed
(an example the model wrote may be wrong, so it never outweighs one of the human's). A hand-written solution stays
even when it is worse.
`restore` puts any attempt back. Everything in `attempts/` goes in git.

## Commands

`poetry install` installs the `tiger` command (`python -m tiger` works too). It needs Python 3.13 or later (dumbo-asp 0.5).

```bash
tiger init PATH --input node/1,edge/2 --output cycle/2
tiger sub PATH NAME --input ... --output ...   # a subproblem in PATH/sub/NAME
tiger status PATH          # tree: status of each node, examples passed
tiger show PATH [--expanded]
tiger check PATH [-r]      # lint, then the examples, in a table
tiger lint PATH [-r]       # interface, examples, solution, subproblems
tiger test PATH            # the same checks under pytest (also: pytest -p tiger.pytest_plugin PATH)
tiger templates PATH [--search WORDS]   # all of them; --search: the best matches (the agent's find_templates)
tiger template PATH NAME   # a template's documentation (the agent's template tool)
tiger skills [NAME]        # the skills, or one's whole note (the agent's skill tool)
tiger expand PATH [--show] [-o FILE]   # the transpiled program: plain ASP, templates expanded
tiger solution PATH [--template] [-o FILE]   # the solution as written, after the templates it applies (the
                           # subproblems', the library's); --template: the node's own code as its template
tiger attempts PATH        # the attempts: action, passed, which one is the solution
tiger restore PATH N       # attempt N becomes solution.lp again
tiger run PATH RULES.lp EXAMPLE|FACTS.lp   # some rules on one input: the first answer sets (the agent's run tool)
tiger blame PATH [--write] # where the failures of a node that applies subproblems are (no LLM); --write puts
                           # each counterexample into its subproblem (the agent's subproblem tool does it first)
tiger solve PATH [--hint TEXT] [--turns N] [--decompose auto|always|never]   # the agent: a session per node (below)
tiger decompose PATH [--split] [--hint TEXT]  # the agent splits the node into subproblems (--split: its program)
tiger ping                 # the LLM settings: the server answers and has the model
tiger library list|add|check   # the shared library (TIGER_LIBRARY)
tiger bench [-p sudoku,hashi] [-n 3] [--label L]   # on benchmarks/problems (below)
```

## The shared library

`TIGER_LIBRARY` names a folder of templates shared by every tree: each one is `<name>/template.lp` (applied as
`lib/<name>`) with the `problem.md` and the examples of the node it was solved in, and `origin.yaml`. `tiger solve`
adds every subproblem that is solved and reviewed (once per attempt; a newer attempt of the same node replaces it),
unless it applies a template of its own tree. The session prompt lists the whole library while it has at most 5
templates; beyond, `find_templates` searches it. `tiger library check` runs every template on its examples;
`hide_templates: ["lib/*"]` hides them in a tree, as it hides the tree's library. Without `TIGER_LIBRARY`, none.

## Benchmark

`tiger bench` makes a tree from each problem of `benchmarks/problems` (the same problems as `bench.py`, not its code)
and runs `tiger solve` on it, up to `--sessions` and `--minutes` (a session that runs out of turns is followed by a
new one, which starts from the folder); then it scores the holdout. The tree's examples are
the problem's example and its smallest and largest instance (as bench.py chooses its seen ones), its holdout the
other instances (an instance named `h_*` is never an example: they make the holdout larger, as the generated ones
of `graeco_latin` and `depot_placement`); an instance nothing scores is left out. Each expectation is the problem's criterion: the official
solution (`all` with it, or `sat: false`), the reference encoding's answer sets, or the contest's checker (`judge`).
A problem scored on its derby is left out. A problem's `meta.yaml` may list `hide_templates` (as in `problem.md`):
`graeco_latin_scratch` is `graeco_latin` without the dumbo-asp templates that are the whole problem.
`depot_placement` is made to be decomposed: towns within a distance along weighted roads is a part of its own, which
the rest applies twice (customers within reach of a depot, depots spread apart), under a budget.

```bash
tiger bench --list
tiger bench -p sudoku,hashi -n 3 --label smoke --turns 30
tiger bench --prompts my-prompts/ --label no-pitfalls    # an ablation: these prompt files replace tiger's
tiger bench --library results/shared --label reuse       # the runs share a library: later problems reuse
tiger bench -p depot_placement --decompose always         # every root is split (auto: the model decides)
tiger bench -p hashi --prepare trees/                    # only the trees
```

Results in `results/tiger-bench/<time>-<label>/`: `summary.md` (per run: holdout, examples, status, why it stopped,
**first pass** (the minutes until a solution first passed every example: tiger's attempts; Claude Code's
`solution.lp`, snapshotted every second while it runs: it rarely stops by itself), turns, nodes, depth, attempts by
action, tool calls, LLM calls and tokens, minutes), `runs.jsonl`, and the tree of every run. Claude Code's calls and
tokens come from the recording proxy, which sees every call (its stream has totals only when it ends by itself).

**Claude Code as a baseline** (`--agent claude-code`, or `--agent tiger,claude-code` for both on every problem): the
same tree, the same model on the same server, through its Anthropic-compatible API (Ollama 0.14 or later; the
server's key goes as `ANTHROPIC_AUTH_TOKEN`). Claude Code runs headless (`claude -p`) with a short prompt (the task,
the meaning of the expectations, `tiger check .` and `clingo`), on a copy of the tree in a temporary folder outside
the repository, without the holdout, with a configuration of its own (`CLAUDE_CONFIG_DIR`: no user settings,
memory, CLAUDE.md, plugins or MCP servers), in `dontAsk` mode: it may read and write in its folder and run `clingo`
and `tiger check` and commands that only read (`cat`, `ls`, `head`, `grep`, `diff`, ...), with a `scratch/` folder
for its own files; nothing else. Its budget is `--minutes` (this Claude Code has no limit on turns). Its
`solution.lp` is scored like tiger's, on the original examples (a change it made to them is reported, not counted);
its stream is kept in `claude-code.jsonl` (without its progress events), with its turns, tokens and tool calls. A
recording proxy (`tiger/proxy.py`) between Claude Code and the LLM server keeps its conversation in
`claude-code.yaml`, as tiger keeps its own: the calls (tokens, seconds), its system prompt, the tools it was offered
and every message, tool call and result. `TIGER_CLAUDE` names the command.

## The agent (LLM on Ollama, or an OpenAI-compatible endpoint)

```bash
tiger solve PATH [--hint TEXT] [--turns N] [--resume] [--decompose MODE]   # a session on the node (its subproblems
                                                        # not solved first)
tiger decompose PATH [--split]   # a session that splits the node (solved or not), then composes the subproblems
# solve, examples and chat show the work as Claude Code does. While the model works, a box (cleared when its answer
# comes; tiger bench has it too) says what it reads (the results it was sent, the size of the conversation), its
# reasoning or its text as they come. Then the reasoning as one line ("✻ thought for 12s"), the
# model's text, each tool call (● write  5 lines) with the first lines of its result (⎿), tiger's reminders (⚑),
# a session on a subproblem indented; -v/--verbose: the reasoning, the programs and the results in full
tiger chat PATH [--resume] [-v]   # work with the agent as in Claude Code: one conversation; its turn ends when
                                  # it answers with text (no tool), done or ask, and you write again. /help: /check,
                                  # /draft, /todo, /memory, /decompose [TEXT], /compact, /exit; Ctrl-C stops its
                                  # turn, not the chat
tiger examples PATH [--count N] [--hint TEXT]   # the agent writes examples from the text (its add_examples)
tiger draft PATH [--submit]                  # the draft a session left, with its results; --submit records it
tiger compact PATH                           # the last conversation summarized: --resume goes on from it
tiger todo PATH                              # the agent's to-do list for the node
tiger memory PATH [--add TEXT]               # the tree's memory.md: notes for every session
tiger ping                                   # the server answers and has the model
```

The agent works as Claude Code does (`tiger/session.py`): **one session per node**, a conversation in which the
model calls tools with native tool calls, a few sentences of reasoning before each, and sees each result before its
next step. It runs on [Pydantic AI](https://ai.pydantic.dev): a session is an agent whose dependencies are the node's
`Workbench` (`tiger/tools.py`), whose tools are offered step by step (plan until the node is planned, subproblem
once it is split), and whose run tiger drives one request at a time (`agent.iter`), to keep its own loop: the turns,
the deadline, the reminders, compaction, and the stream it watches for an answer that loops or reasons too long
(`tiger/llm.py`). A session on a subproblem runs inside the tool that starts it (`plan`, `decompose`,
`subproblem`), awaited as Claude Code awaits a subagent. A doubt is settled by running, not by reasoning: in one long answer, as earlier versions asked, the
model checked its program in its head, sometimes until it looped. The folder stays the only state: a session starts
from what the folder says, so a new session (or a human) goes on where the last one stopped.

- **What the session starts from** (`tiger/context.py`, `prompts/session.md`): a status line (no solution yet, or
  how many examples pass, and how many subproblems are solved); the problem and its interface; for a subproblem, its
  scope (a part of a problem it is not shown) and its brief; the examples (the model's marked as possibly wrong, the human's as facts); the subproblems with
  their status; the solution and its results; the best attempt when it is not the solution; the lint issues; the
  templates and the skills. Then, as one `<system-reminder>`, what tiger finds now (blame, stuck, untested
  constraints, the skills they call for) and the draft an earlier session left, when it is not the solution.
- **Stopping and resuming.** The draft is saved at every change (`conversations/draft.lp`), and the conversation
  at every turn, with how the session ended. A stopped session (Ctrl-C, a kill, a crash) loses nothing but the
  turn under way: `tiger solve` starts a new session from the draft, and `tiger solve --resume` goes on with the
  conversation itself: the last one written in the tree, when it did not end with `done` or `ask`. It is read
  again whole once (the server's KV cache does not survive), a tool call left without a result gets one ("not
  done"), and a reminder gives the draft's results now; the turns start again. `done` removes the draft. A
  conversation saved by tiger before Pydantic AI is read (by `tiger bench`, by a human) but not resumed: a new
  session starts from the folder.
- **Memory** (`tiger/memory.py`), as Claude Code's `CLAUDE.md`: `memory.md` at the root of the tree, in git, is in
  the prompt of every session of every node (its last 4,000 characters). A human writes there what holds for the
  whole problem (`tiger memory PATH --add TEXT`, or by hand); the model adds a dated note with `remember`.
- **Compaction**, as Claude Code's: when the last call used 75% of the context window, or an
  answer is cut by the window, the model summarizes the conversation (`prompts/compact.md`: what the node requires
  as it now understands it, what it tried and what each try showed, what is still wrong, what comes next; long
  texts are cut in the middle so that the request still fits). The conversation is saved as it was (ended
  `compacted`, with the summary), and the session goes on in the next file, which starts with the node as it is
  now, the summary, the draft's results and the to-do list. The turns go on counting. `tiger compact PATH` does it
  by hand to the last conversation of the tree, as `/compact` does, and `tiger solve --resume` goes on from it.
- **The tools** (`tiger/tools.py`; each returns what the model is told). The model works on a **draft**, as Claude
  Code works on a file: it writes it once and then edits it, sending only what changes (resending the whole program
  at every step cost most of the tokens). A draft that does better than the best attempt, or passes every example, is
  recorded as an attempt by tiger and becomes the solution: the model never records it itself (a `submit` step cost
  a turn and was often forgotten). The draft starts as the node's solution, or as the draft a session left.
  - `write`, `edit` (exact text, once in the draft): every change comes back with the draft's results on the
    examples, as a solution is tested (pass or fail, and for a failure the constraint that rejects the expected
    answer set, or what the rules force instead; for an error, the line and the fix; a template call that maps a
    predicate the template reads to one nothing defines with that arity: a mapping read backwards, or
    `p(((R,C),V))`, which is `p/1`; a recursive rule whose numbers grow without bound, `L = R+M` with nothing to
    bound `L`: its grounding never ends, so its examples are checked with a 3 s timeout); with no examples yet, that
    nothing tests the draft; `read` gives it with line
    numbers; `check` gives the draft's results again, as `tiger check` does (after `add_examples`);
  - **a node keeps the program its plan budgets** while it may be split: `write` and `edit` refuse a draft with more
    rules of its own (template calls do not count) than its plan's own steps take (3 a step, 2 for applying each
    subproblem, and 2), unless the change makes it no longer: a step that takes more was no elementary step, and the
    refusal asks to refine it (`plan` again: a part of more than 3 steps becomes a subproblem) or to apply a
    template. A node with no plan (a subproblem, written as one program first) has a cap instead:
    `TIGER_MAX_RULES` at the root (8), `TIGER_SUB_MAX_RULES` in a subproblem (20); past it, `plan` and `decompose`
    are offered. At the depth limit, or with `--decompose never`, any length;
  - `run`: the draft on one example (by name) or on facts, with rules added for that run only (or the rules alone):
    the first answer sets, restricted to the predicates in `show` (without it, all but those named `__x`); no answer
    set comes with the question whether the input has one at all, by the text; six runs in a row with no change to
    the draft or the examples bring a reminder to change course (a loop: 36 runs fitting a template on an input
    with no solution); five changes of the draft in a row that run and do no better than the best attempt bring a
    reminder to `decompose` (into parts stated alone, or the program split as it is), with the examples failing
    now; a draft that does not run is a mistake to fix, not a reason to change approach, and is not counted;
  - `template`: a template's documentation, never its rules; `find_templates`: a search with the model's words;
  - `skill`: a note on ASP for a kind of problem (see Skills above); tiger also gives one when it sees its symptom;
  - `todo`: the model's plan for the node, as Claude Code's TodoWrite: the whole list each time (pending,
    in_progress, done), kept in `conversations/todo.yaml`, shown to the next session while items are open,
    removed by `done`;
  - `remember`: a note appended to the tree's `memory.md`, which every later session of every node reads;
  - with a recorded draft, the result comes with **tiger's findings as `<system-reminder>` blocks**, as Claude
    Code's: constraints no example tests (once solved), the node stuck on
    the same failures, a blamed subproblem, a node that fails only examples it disputes;
  - `add_examples`: for a requirement no example tests, or to correct one of the model's (same name); the human's
    are never replaced. A new example that a solved node fails comes back with the solution's answer sets on it, to
    decide by the text. Examples are never forced: a node that passes all its examples is done;
  - `specify` (**the specification**, at the root, before `plan`): the problem said again, cleaned up, free of
    ASP, in `spec.md` (`tiger/spec.py`): the vocabulary (each predicate, its role, what an atom means; the node's
    inputs and outputs must be there), the requirements one plain sentence each, numbered R1, R2, ..., each with
    the words of `problem.md` it comes from (checked, case and punctuation aside, `...` joining pieces: a quote that
    is not there is refused), the objective and the readings chosen where the text is ambiguous (for a human to
    review). Contest texts are often tangled on purpose. A fresh root must be specified before it is planned. The
    requirements then drive the rest: each part of a `plan` `covers` some (every requirement in some part, no part
    without one: a domain or a grid is a step of the part that needs it). Two kinds of sentence are refused as
    requirements: that there is no answer when nothing fits (every ASP program does that), and the output's
    format (the vocabulary's); a subproblem's `problem.md` lists the
    requirements it covers, word for word; and `done` is refused while a requirement has no rule tagged with it in a
    comment (`% R3: ...`), in the node or in a subproblem that covers it;
  - `plan` (**planning, top down**): before the first draft of a node with no program, the model names its parts
    (concerns: a structure computed from the input, a guess, a transition from step S to S+1, a check, an
    objective) and refines each into steps, one sentence each and elementary: one ASP pattern (a choice, a rule
    deriving one predicate, a count, a constraint) or a template applied. The refinement decides the split, not a
    count of rules after the fact: a part of more than 3 steps is a subproblem (it needs an interface, and is
    written as `decompose` writes them, its steps in its `problem.md` as the parent sees them); the others are this
    node's own rules, one to-do item a step, and its budget of rules. Putting the parts together (the guess, the
    output, the rules across parts) is a part of the node, never a subproblem. The first `plan` or `decompose` of a
    session names, once, the templates that match each step (by meaning, two a step, only those with a similarity
    of 0.62 or more: a fitting one scores 0.65 and more, the rest of the catalogue below 0.6; by words without an
    embedding model) and that the session has not looked at (`template`, `find_templates`): a step a template does is applied, not written
    (`TIGER_TEMPLATE_CHECK=0`: not). `write` and `edit` are refused until the node is planned. The decomposition mode decides
    when (`--decompose`, `TIGER_DECOMPOSE`): `auto` (the default) plans every fresh node that may still be split
    (up to 4 levels), and the model decides; `always` plans the root, even with a program or a draft, and refuses one
    program there (unless it is split already); `never` offers neither `plan` nor `decompose`, and the system prompt
    says nothing of splitting. A session that goes on (`--resume`), or a node with a program or a draft, is not
    planned again (but by `always`, at the root);
  - `decompose`: subproblems in `sub/<name>`, each given by its name, text and interface; examples (up to 6) and
    code are optional: a subproblem without examples writes its own in its session, and the node's program can be
    written with `write` once its subproblems are solved. Each subproblem is checked on its own, and written when it
    is right: one with a mistake is reported and left out, the others are written (the arguments are Pydantic
    models, `tiger/arguments.py`: the schema the model is offered and the validation of each item). The node's
    program, when given, is checked too (it parses, applies only subproblems and each new one, and maps only their
    predicates), and recorded only when every subproblem was written; a subproblem that reads one of the parent's
    predicates gets the parent's lines on it (by the code's mapping, or by name). With
    `split_program`, it splits the current program as it is (**extract**): each part's rules are its first attempt,
    and the split is made in a copy of the tree first and must behave as the program on the node's examples (the
    same pass and fail), so the part that fails its own examples is where the program is
    wrong (all of it is written, or nothing); without it, a part's `code` is its first attempt. Each new subproblem is then **solved in a session of its own** (as Claude Code's Agent tool runs a
    subagent), and its outcome comes back as the tool's result, with the node's results now. A split does not
    replace a solution that passes every example of the human until, its subproblems solved, it does as well;
  - **Subproblems are subagents**, as Claude Code runs them, **isolated**: each in a session of its own, with its
    own conversation and context: its text, requirements, interface, examples and `brief.md`, and what its shared
    predicates hold (from the specification's vocabulary). Never the parent's text, conversation or other parts,
    and of the tree's memory only the human's notes and those of sessions on it or below it: it solves its task for
    any input of its interface, without knowing the larger problem. The parent briefs it (`brief` of each subproblem in `decompose`: a reading chosen,
    a pitfall, the shape the parent will give its input), and it reports back (`report` of `done`: the interface as
    solved, readings, limits; kept in `report.md`, shown with the subproblem in later sessions of the parent). The
    parent gets only the outcome: status, turns, the reason, how to apply it (`__apply_template__` with its
    interface) and the report. Sibling subproblems are solved at once, up to `TIGER_SUBAGENTS` (default 3; 1: one
    after the other), each with its own display, printed whole when its session ends (`display.Buffered`). A
    subproblem must read some input (one with none is not written); its predicates are its own, in the shape its
    concern needs, and the parent remaps them (a Latin square on `latin(R,C,V)`, applied to the projections
    `first(R,C,A) :- cell(R,C,A,_).` and `second(R,C,B) :- cell(R,C,_,B).`); two sibling checks on the same
    interface with alike texts are one subproblem, applied twice;
  - `subproblem`: a session on a subproblem again (a blamed one gets its counterexample first);
  - `ask`: a question for a human (`question.md`: what blocks it, the question, the evidence). With `tiger solve`
    at a terminal, it is put to the human at once (the live display paused; one question at a time, subagents
    included): the answer is the call's result, the question is logged as answered, and the session goes on; an
    empty answer leaves it waiting. Otherwise (`tiger bench`, no terminal) the session ends and the node waits:
    `tiger status` shows it; `tiger solve` at a terminal asks every waiting question first, or changing the text or
    the examples answers it, or `tiger solve --hint "..."` (the hint goes to the node that asked), or deleting the
    file. An answered question is removed; a human's answer is kept with its question in the node's `answers.md`,
    which every later session on the node reads. A node does not ask what a subproblem of it asks already.
    **Auto mode** (`tiger solve --auto`, or `TIGER_AUTO=1` for every command, `tiger bench` included): the model
    answers in place of the human, as a reviewer that sees the whole problem (the root's text and specification)
    and the node (text, interface, examples, program), with no tools: the decision by the text first, a reading
    chosen when the text does not decide. Its answers are marked "by the model (auto mode)" in `answers.md` and
    the log, to be reviewed; with no answer (an error), the node waits as without auto mode;
  - `done`: ends the session, refused unless the node passes its examples, or fails only examples the model wrote
    and kept against a solution that passes every example of the human (the attempt is then **accepted**); in a
    session of `tiger decompose`, also until it has split the node. That session opens with "Decompose this
    node", and refuses `write` and `edit` until the split is made (a hint naming the parts is the split to make).
- **Turns**: `--turns N` (or `TIGER_TURNS`, default 40) bounds the answers of the model in a session; the last but
  one says so. A session that ends with no `done` leaves everything in the folder for the next one.
- **Between sessions** tiger does by itself: subproblems not solved come first; a split kept aside is compared again
  once its subproblems are solved; solved subproblems go into the shared library, when there is one.
- **Conversations** are saved in `conversations/NNN-session.yaml` of the node, out of git
  (`conversations/.gitignore`), to be read: each prompt, reasoning, tool call and result as a block. They are
  Pydantic AI's messages (`format: 2`: `messages`, each request or response with its `parts`), after the calls
  (tokens, seconds, why each answer ended), the system prompt (`system`), and the answers stopped before they ended
  (`stopped`: cut, looping, out of time; or the summary of a compacted one), which are never sent back. Each attempt
  says which conversation wrote it. A hint is labelled by where it comes from: the user, or the session on the
  parent (the note of its `subproblem` call). (Older trees have other names and `.json` ones; both are read.)
- **Prompts** (`tiger/prompts/`: `system.md`, `session.md`) follow Claude Code's: the system prompt says how to
  work (act as soon as there is enough to act on, a draft soon, small edits, run instead of reasoning, reminders
  come from tiger), that every predicate outside the interface is local (tiger renames it `__name` in the template:
  helpers never clash), what clingo cannot report (what a constraint or an aggregate means) and how templates are
  applied; each tool's description says what it does, then notes on its use; syntax mistakes are said when
  they happen, with the line and the fix (`checks.hints`). The tools' descriptions say when to use each.
- **Two rules head the system prompt**: run, never simulate (every output comes from clingo, never from atoms
  worked out in the reasoning; to know what an output should be, what an example expects included, the model
  writes a **scratch encoding**, the text said as directly as it can, and runs it alone with `run`, `draft:
  false`), and divide and conquer (at the root, by concern; a subproblem is one short program, split only once a
  draft of it is refused as too long). They are enforced, not only said:
  - an answer that **computes ground atoms by hand** is stopped and asked again once, without reasoning, with a
    reminder to run the draft or a scratch encoding: `TIGER_TRACE_ATOMS` (default 12) of weight before any tool
    call, each new atom such as `cell(1,2)` counting 1 and each one the conversation showed (a result, an example's
    facts) a third (quoting is reading; going over an input atom by atom is tracing);
  - an answer that **talks at length before acting** (`TIGER_TALK`, 1500 characters before its first tool call;
    reasoning, with thinking on, counts a quarter) is stopped the same way, told to work as at a terminal: a
    sentence, then the call, and a run decides what a paragraph would argue;
  - `add_examples` names each example it does not write again (the human's, or one the solution passes), why, and
    the facts that stay: a model that runs the facts it gave thinks it runs that example;
  - the cap on a node's own rules; `decompose` offered to a subproblem only after a draft was refused as too long,
    or five changes did no better; a split refused for a subproblem with the interface of a sibling (one subproblem,
    applied twice with different mappings) or of a subproblem elsewhere in the tree (apply it); a program that is
    one call of one of its own subproblems refused (the split added nothing); a subproblem refused when it does
    not read the data it needs: a requirement it covers bounds a range by a value (N in "1..N") that only an input
    it does not read gives (`size/1`, by the specification's vocabulary). Its interface is its contract: input,
    the data it needs; output, what it produces or checks; every other predicate is its own.
- **ASP for a weak model**: the system prompt has a table from kinds of sentences to rules ("each X gets exactly
  one Y", "no two X share Y", "if P then Q" as a requirement versus a definition, exists, for all, reachability,
  sums, minimize, priorities) with the traps, and the mistakes clingo rejects with their fix (`=<`, `<>`, `//`,
  unsafe variables, `not (...)`, a disjunction in a body, aggregates as terms, ...). `tiger/tests/test_prompts.py`
  checks every one with clingo: each pattern and fix grounds, each mistake is rejected.
- **An answer cut at the token cap is asked again once**, without reasoning and with a reminder to call a tool
  (seen on slant: the first turn planned the whole program for 32,768 tokens and never acted); cut again, or cut
  by the context window, the session ends with an error. One caught repeating the same line is asked again once,
  with a penalty against repetition. Either stopped answer stays in the conversation file, not sent back.

Settings (environment or `.env`; `TIGER_*` first, then the names the rest of the repository uses):

| variable | default |
|---|---|
| `TIGER_PROVIDER` / `PROVIDER` | `ollama` (through its OpenAI-compatible API, Pydantic AI's `OllamaModel`), or `openai`: any OpenAI-compatible endpoint (vLLM, llama.cpp, OpenRouter, ...) with tool calls |
| `TIGER_MODEL` / `MODEL_NAME` | `gpt-oss:20b` |
| `TIGER_OLLAMA_URL` / `TIGER_BASE_URL` / `PROVIDER_BASE_URL` | `http://localhost:11434` (Ollama: without `/v1`; openai: with it) |
| `TIGER_OLLAMA_KEY` / `TIGER_API_KEY` / `PROVIDER_API_KEY` | none |
| `TIGER_THINK` / `THINK` | the model's (`true`, `false`, `low`, `medium`, `high`), sent as `reasoning_effort` (`false`: `none` on Ollama, `low` elsewhere) |
| `TIGER_PRESENCE_PENALTY` / `PRESENCE_PENALTY` | the model's; an answer caught repeating itself is asked again once with 1.5 |
| `TIGER_TEMPERATURE` / `TEMPERATURE` | 0.6 |
| `TIGER_TOP_P` / `TOP_P`, `TIGER_TOP_K` / `TOP_K` | the model's (Ollama's OpenAI-compatible API does not read `top_k`) |
| `TIGER_NUM_CTX` / `NUM_CTX` | the context window, for compaction: the one the server has the model loaded with, which a request cannot change (`OLLAMA_CONTEXT_LENGTH` sets it); when the model is not loaded, this, else 65536 |
| `TIGER_PARALLEL` | examples checked at once (default: 4, or fewer cores): an edit whose examples all time out waits one timeout, not one per example |
| `TIGER_MAX_TOKENS` / `MAX_TOKENS` | 32768 (reasoning included; 0: no cap) |
| `TIGER_THINK_TOKENS` / `THINK_TOKENS` | 8000: an answer that reasons this long with no text and no tool call is cut and asked again without reasoning, with a reminder to act (0: no budget). An answer still going when a bench run's time is up is stopped there |
| `TIGER_TRACE_ATOMS` | 12: the weight of ground atoms (new ones 1, those the conversation showed 1/3) in an answer before its first tool call at which it computes by hand: stopped, asked again once without reasoning, told to run the draft or a scratch encoding (0: off) |
| `TIGER_TALK` | 1500: the characters an answer writes before its first tool call (its reasoning, with thinking on, counts a quarter): past them it is stopped and asked again once without reasoning, told to work as at a terminal (a sentence, then the call; a run decides, not an argument) (0: off) |
| `TIGER_AUTO` | off: on (1), the questions of `ask` are answered by the model as a reviewer of the whole problem, not by a human (as `tiger solve --auto`) |
| `TIGER_SUBAGENTS` | 3: sessions on sibling subproblems at once (1: one after the other); the Ollama server serves them at once with `OLLAMA_NUM_PARALLEL` |
| `TIGER_MAX_RULES` | 8: the rules of the root's own draft (template calls not counted) while it is not planned; a planned node's budget is its plan's (3 rules a step of its own); a longer draft is refused, with a request to refine it (0: no cap, no budget) |
| `TIGER_TEMPLATE_CHECK` | on: the first `plan` or `decompose` of a session names the templates matching each step that the session has not looked at, once (0: not) |
| `TIGER_EMBED_MODEL` | `qwen3-embedding:8b`: the embedding model of the server for the template search by meaning (off: by words) |
| `TIGER_CACHE` | `~/.cache/tiger`: where the embeddings are kept |
| `TIGER_SUB_MAX_RULES` | 20: the same cap for a subproblem, which is one concern already: split again only when really long (with the root's 8, every level split again, down to parts of one rule) (0: no cap) |
| `TIGER_LLM_TIMEOUT` / `LLM_TIMEOUT` | 900 seconds |
| `TIGER_SEED` / `SEED` | none |
| `TIGER_TURNS` | 40: turns of a session |
| `TIGER_DECOMPOSE` | `auto`: a node with no program is planned first, and the model decides whether to split it; `always`: the root is split; `never`: no plan, no decompose |
| `TIGER_LIBRARY` | none: the folder of the shared library |
| `TIGER_PROMPTS` | none: a folder of prompts that replace tiger's, file by file (`system.md`, `session.md`, `skills/NAME.md`) |

## Tests of tiger itself

```bash
poetry install --with dev
poetry run pytest tiger/tests            # the tests of the tool (the agent's with a scripted LLM: no server needed)
poetry run pytest tiger/tests --cov      # with coverage of tiger/ (settings in pyproject.toml)
```
