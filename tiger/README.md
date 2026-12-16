# tiger (proposal)

A tool you call many times on a problem folder. Each step does one of two things on a node: solve it (an ASP
program, which may apply templates) or decompose it into subproblems (in `sub/<name>`, with the same layout),
which are addressed first, as separate tasks. A solved subproblem becomes a dumbo-asp template that its parent applies. If it is useful elsewhere, it can be
promoted to the library of the tree.

The package is self-contained, next to the rest of the repository: it imports nothing from `core/`, `support/` or
`agent.py`.

## A problem folder

```
problem.md              text of the problem; front matter with its interface
                            ---
                            input: [node/1, edge/2]
                            output: [cycle/2]
                            ---
examples/NAME.in.lp     input facts
examples/NAME.expect.yaml   what the solution must do on them (below)
holdout/                the same layout, never shown to the agent (below)
solution.lp             current candidate; may apply templates:
                            __apply_template__("tiger/<name>", (template_pred, my_pred), ...)
                            __apply_template__("@dumbo/<name>", ...)    dumbo-asp's
                            __apply_template__("lib/<name>", ...)       the library of the tree (library/<name>.lp)
attempts/NNN/           every code tried: solution.lp, result.json (each example), info.md (action, from, hint,
                        model, conversation, time, passed/total; the reason)
attempts.md             the log: one entry per attempt, decomposition, new examples
conversations/          the LLM exchanges (not in git)
sub/<name>/             a subproblem, same layout (its own sub/ for its subproblems)
```

A subproblem's template is named after the subproblem names from the root, without `sub/`: `sub/a/sub/b` is
`tiger/a/b`. The template of a node is its `solution.lp`, with every predicate outside its input/output made local (`__name`).
Inside a template, map every predicate of an applied template explicitly, e.g.
`(reach, reached)`. Otherwise the predicate it defines keeps its global name.

`demo/mols` shows a split made and reused, though not one that is needed: three mutually orthogonal Latin squares. A Latin square (`sub/latin`) and the
orthogonality of two squares (`sub/orthogonal`) are general problems, each solved and tested once and applied
three times with different mappings (three squares, three pairs); the root only connects them. Every application
matters: without any one of the six, some example fails (three orthogonal squares of order 3 do not exist, so
`order3` needs all three pairs checked). dumbo-asp has `@dumbo/Latin Square`, which the root could apply instead of
`sub/latin`; the demo writes its own to show a subproblem made and reused, and a fair test of the agent hides
dumbo-asp's (`hide_templates: ["@dumbo/*Latin*", "@dumbo/Sudoku"]`).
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
Run from its text and examples alone, the agent encodes it directly in 11 rules (all examples and the holdout
passed, and the four examples it added were right): rows and columns each get their own copy of the run rules,
side by side, and at that size the copies read as easily as the split. Splitting pays off only past what one
encoding gets right; neither demo reaches that.

`demo/hamiltonian` shows the mechanics on a small tree: the root applies `tiger/guess` and `tiger/connected` (in
`sub/guess`, `sub/connected`); the latter applies `@dumbo/reachable nodes`. As a decomposition it does not pay
off (one structure split into its guess and its checks, each applied once), and the decomposition prompt asks the agent to decline such a split.

`demo/exams` optimizes: `tiger/schedule` (in `sub/schedule`) gives every exam a slot under the hard constraints, and
`tiger/spread` (in `sub/spread`) has only a weak constraint, so its examples test a cost (`optimum`) and nothing
else. The examples of the root expect the optimal timetables (`optimum`, `all`, `models`, `cautious`, `rejects`
with a timetable that is valid but not optimal), and `holdout/week` is a larger instance. Try
`tiger status demo/exams`, `tiger check -r demo/exams`, `tiger expand demo/exams --show`.

## Templates shown to the agent

The prompts list dumbo-asp's templates that best match the node's problem text (dumbo-asp's catalogue search, about
2,500 characters: name, summary, interface, example call), then the templates of the tree (library, subproblems).
`tiger templates PATH` lists them all.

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
an error, which the fix loop and the decomposition's check give back to the model. `tiger lint` warns about a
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

## The transpiled program

`tiger expand PATH` (or `tiger transpile PATH`) gives the solution with every template expanded: plain ASP that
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

Every action that writes code records an attempt. So does a `solution.lp` edited by hand: the next command that
looks at the node records it as `manual`. `solution.lp` is the best attempt. A new attempt replaces it only if
it passes at least as many examples as every earlier one, but a hand-written solution stays even when it is worse.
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
tiger templates PATH [--search TEXT]
tiger template PATH [--alone] # its template, after those it applies (--alone: its own only)
tiger expand PATH [--show] [-o FILE]   # the transpiled program: plain ASP, templates expanded (also: transpile)
tiger promote PATH NAME    # node's template -> library/NAME.lp, applied as lib/NAME
tiger attempts PATH        # the attempts: action, passed, which one is the solution
tiger diff PATH A [B]      # attempt A against attempt B (default: solution.lp)
tiger restore PATH N       # attempt N becomes solution.lp again
```

## The agent (LLM on Ollama)

Each command does one action on one node and leaves everything in the folder. The next call starts from what is
there, whoever wrote it.

```bash
tiger step PATH [--steps N] [--hint TEXT]   # until solved, or a node asks a human (30 steps at most)
tiger decide PATH [--hint TEXT]             # what step would choose, and why, without doing it
tiger encode PATH [--hint TEXT]             # a solution from scratch
tiger refine PATH [--hint TEXT]             # change the solution to pass the failing examples
tiger compose PATH [--hint TEXT]            # a solution that applies the templates of the subproblems
tiger decompose PATH [--hint TEXT]          # subproblems in sub/<name>, each with problem.md and examples
tiger examples PATH [--hint TEXT]           # new examples, or the examples with errors written again
tiger ping                                  # the server answers and has the model
```

- **What the agent sees** (`tiger/context.py`): a status line (no solution yet, or how many examples pass, and
  how many subproblems are solved), so that the history below it is not taken for the present; the problem and its
  interface; the parent's text, for a
  subproblem; the examples; the subproblems with their status; the solution and its results; the best attempt
  when it is not the solution; the lint issues; the last entries of `attempts.md`; the templates it can apply.
- **Readability counts**: the system prompt asks for rules grouped under a comment, predicates named for what they
  mean, and each thing said once; the context gives the size of the current solution (rules, template calls,
  predicates), `tiger lint` warns about a solution of more than 30 rules, and the decomposition prompts count
  logic written twice (rows and columns) and long programs mixing concerns as reasons to split.
- **The prompts** are Markdown files in `tiger/prompts/`, one per action plus `system.md`.
- **`step`** on a node:
  - a subproblem that is not solved (or not reviewed) comes first: the step goes into it, with no LLM call;
  - otherwise the model chooses **solve** or **decompose** (or `examples`, to add or fix examples). Solve writes
    the program from scratch (`encode`), applying the subproblems' templates when there are some (`compose`), or
    fixes the current one, or writes it again when its approach is wrong (`refine`);
  - a node that passes all its examples for the first time gets one `examples` step against its text (no choice):
    an example for each requirement no example tests. It is logged as "Examples checked against the text";
  - a solved node with untested constraints offers `done` or `examples` once per attempt ("Reviewed attempt N");
    otherwise it is done (no LLM call). New examples meant for a constraint no example tested are run again
    without it: if they give the same results, they do not test it, and the model is asked once more, saying so;
  - examples the model wrote (all those of a subproblem, and those it added, logged in `attempts.md`) are shown to
    it as possibly wrong, and one the solution fails can be corrected (same name). The human's examples are shown
    as facts and never replaced;
  - **`ask`**: when the node is stuck, or an example was kept against the solution and still fails, the model may
    stop and ask a human. It writes `question.md` in the node: what blocks it (an example, the text, the
    interface, a part), a precise question, the evidence. `tiger step` stops there and prints it; `tiger status`
    shows the node as waiting. Changing the text or the examples answers it, or `tiger step --hint "..."` (the
    hint goes to the node that asked), or deleting the file. A large node is better decomposed before asking: a
    question on a small subproblem is quick to answer.
- **Code answers** have a short `thought` (the plan of the program) before the code: the reasoning is in the
  answer, kept in the conversation. Each program is recorded as an attempt. A program that does not run (clingo
  error, template error, lint error of the solution) is given back to the model to fix, up to `--fixes` times
  (default 2), with the line each error points at. Each fix is an attempt of its own.
- **`decompose`** splits the node into parts that can each be stated and tested alone (a structure computed from
  the input, a check, a general problem applied more than once), evenly, without repeating what the parent or a
  sibling does; a node that is one concern is declined, and `decompose` is not offered again until another
  attempt is made; a decline may come with the direct program, recorded as an `encode` attempt. A split comes with
  the node's program, which applies the subproblems' templates and adds the rules that connect them: it is
  recorded as the node's solution at once (the node is `decomposed` until the subproblems it applies are solved).
  Before writing anything it checks the subproblems (names, predicates, examples that parse and do not contradict
  themselves) and the code (it parses, applies only subproblems and each new one, and maps only their input and
  output predicates); when something is wrong, it asks again. Existing subproblems are kept.
- **`examples`** never replaces a correct example, only one with errors. When new examples contradict a solution
  that passed, the model is asked which is right.
- **A cut answer stops the action.** An answer that reaches the token cap or the context window is reported as an
  error and never asked again. Raise `TIGER_MAX_TOKENS` or `TIGER_NUM_CTX`, or lower the reasoning.
- **Conversations** are saved in `conversations/NNN-<action>.json` of the node, out of git (`conversations/.gitignore`
  and the repository's `.gitignore`). Each attempt says which conversation wrote it.

Settings (environment or `.env`; `TIGER_*` first, then the names the rest of the repository uses):

| variable | default |
|---|---|
| `TIGER_PROVIDER` / `PROVIDER` | `ollama`, the only one: tiger uses Ollama's native API (another is refused, saying so) |
| `TIGER_MODEL` / `MODEL_NAME` | `gpt-oss:20b` |
| `TIGER_OLLAMA_URL` / `PROVIDER_BASE_URL` | `http://localhost:11434` |
| `TIGER_OLLAMA_KEY` / `PROVIDER_API_KEY` | none |
| `TIGER_THINK` / `THINK` | the model's (`true`, `false`, `low`, `medium`, `high`) |
| `TIGER_THINK_<ACTION>` | `TIGER_THINK`, for one action: `DECIDE`, `ENCODE`, `REFINE`, `COMPOSE`, `DECOMPOSE`, `EXAMPLES`; `DECIDE` is `false` unless set |
| `TIGER_PRESENCE_PENALTY` / `PRESENCE_PENALTY` | the model's; an answer caught repeating itself is asked again once with 1.5 |
| `TIGER_TEMPERATURE` / `TEMPERATURE` | 0.6 |
| `TIGER_TOP_P` / `TOP_P`, `TIGER_TOP_K` / `TOP_K` | the model's |
| `TIGER_NUM_CTX` / `NUM_CTX` | 65536 |
| `TIGER_MAX_TOKENS` / `MAX_TOKENS` | 32768 (reasoning included; 0: no cap) |
| `TIGER_LLM_TIMEOUT` / `LLM_TIMEOUT` | 900 seconds |
| `TIGER_SEED` / `SEED` | none |

## Tests of tiger itself

```bash
poetry install --with dev
poetry run pytest tiger/tests            # the tests of the tool (the agent's with a scripted LLM: no server needed)
poetry run pytest tiger/tests --cov      # with coverage of tiger/ (settings in pyproject.toml)
```
