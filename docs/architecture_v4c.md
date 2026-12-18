# tigerASP v4c: architecture and implementation

*Frozen version: git tag `v4c-freeze` (branch `v4c`), 15 December 2026.*

tigerASP writes Answer Set Programming (ASP) encodings for clingo from a natural-language problem statement. It gets
the problem text and a few instances, and returns an encoding whose answer sets solve every instance of the problem,
hidden ones included. One LLM agent does the work, inside a folder that holds the problem. This document describes the
frozen version, how one problem is solved, and the implementation parameters.

The frozen version is the code of the v4c benchmark (12 December 2026, 93/126 instances) plus two additions, each with
a switch and both on, and one removal:

- **Clingo rules in FIX** (`CLINGO_RULES`): a clingo error comes with the rules of the clingo reminder it breaks (§8).
- **Supplementary templates** (`LIBRARY_SUPPLEMENTARY`): 47 templates of common ASP patterns from textbooks, next to
  dumbo-asp's 30 (§7).
- **No length bound on text fields**: the 2048-character `maxLength` of v4c was never applied by the server and was
  removed, with the line of the system prompt about it (§4.1).

---

## 1. Overview

```
problem text + visible instances
          │
          ▼
   ANALYZE ──► PLAN ×3 ──► vote: best plan ──► vote: difficulty (1-5)
                                                  │
                     ┌──────────── < 5 ───────────┴──────────── = 5 ────────┐
                     ▼                                                       ▼
          A: direct encoding                                  B: decomposition
      WRITE → run → FIX / DEBUG / GROUND               decomposer + checker → wiring check
          │                                            choose subtasks → tests → implement
          │  3 wrong encodings ─────────────────────►  → one template per subtask
          ▼                                            → final encoding (wiring fixed by the code)
        DONE                                           → run → blame a subtask → repair
                                                                │
                                                                ▼
                                                 DONE, or STOP with the best encoding
```

The system rests on three ideas:

1. **One agent on a state machine.** The agent goes through steps: analyse, plan, write, fix, debug, reduce the
   grounding. The model proposes the next step in every message; a deterministic state machine accepts it or
   overrides it. The run of the code decides every move that matters: right or wrong, whether a failure is an attempt,
   when to decompose or stop.
2. **Two branches.** An easy problem is encoded in one piece. A hard one is split into subtasks; each is implemented
   and unit-tested alone, then frozen into an ASP template. The final encoding applies the templates through a wiring
   that the code checks.
3. **Feedback from execution.** Every encoding runs with clingo on the visible instances. The agent gets the failures
   with structural diagnostics: the ground rules of each rule and template, the constraints that make an instance
   UNSAT, the atoms a violated constraint needs and never gets.

---

## 2. Design principles

- **The folder is the only memory.** Every step starts a new conversation whose first message lists the folder's
  files. Information passes between steps only through files, the agent's notes included. Prompts stay short, and
  every run can be inspected and replayed.
- **The model gives content, the code acts.** Tools take only content (a path, a text, keywords, a program); the
  framework runs the commands.
- **Decisions are structured.** Every message is one JSON object under a JSON schema that the server enforces as a
  decoding grammar. No choice is parsed from prose: best plan, difficulty, subtasks to implement, subtask to blame.
- **An error is not a failure.** A clingo error (syntax, unsafe variable, grounding limit) is fixed at once and does
  not count. An encoding that runs and gives wrong answers is an attempt, and later steps see the list of attempts.
- **Templates are tested code, never rewritten.** A library template, or a subtask's template whose tests pass, is
  applied as it is. When its interface does not fit, the agent adapts the input with rules around the application.
- **The decomposer wires, the code checks.** The decomposition says how every subtask connects to the problem's
  predicates and to the other subtasks; the code verifies it before any code is written.

---

## 3. Components

| component | role | reasoning |
|---|---|---|
| Agent | analyses, plans, writes and repairs code, chooses the subtasks, blames a subtask | none in its turns; it reasons by calling the `think` tool |
| Voters | best of 3 plans; difficulty of the chosen plan | low |
| Decomposer | subtasks with interfaces and wiring; may search the template library | low (`THINK`) |
| Decomposition checker | reviews each subtask, then the whole; may return a corrected decomposition | low |
| Test generator | unit tests of a subtask from its description; re-checks a disputed test | low |
| Template library | 30 dumbo-asp templates + 47 supplementary ones; searched by embeddings | – |
| Template engine | expands template applications into plain ASP with local names (dumbo-asp) | – |
| Runner | runs clingo on the instances, compares with the expected outputs, computes the diagnostics | – |
| State machine | the legal moves between steps; runs the action of each state | – |

All LLM roles use one model: qwen3.8:27b (open weights), served by Ollama through its native API, one GPU per run.
The embedder of the template search and of the clingo rules is qwen3-embedding:8b.

---

## 4. The agent loop

### 4.1 Messages as JSON under a grammar

The agent does not use the server's native tool calling. Every turn is sent with a JSON schema as its response
format: a union (`anyOf`) of one object per tool and one for the answer.

```json
{"tool": "clingo", "next_step": "WRITE", "code": "...", "instance": "instances/example.lp"}
{"tool": "answer", "next_step": "DONE", "strategy": "one line", "code": "the whole encoding"}
```

- **Every message names its next step** (`next_step`). The schema of each turn lists only the steps that may follow
  the current one (§5).
- **Text fields have no length bound**; a message is bounded by `MAX_TOKENS` (8192 tokens, reasoning included). The
  v4c run still had `maxLength` 2048 on every field and a line of the system prompt saying that a longer field is
  cut, but the bound never applied: Ollama 0.40.11 applies `maxLength` only up to 2000 and silently ignores larger
  values (on qwen3.8:27b a bound of 2000 gives 2000 characters, 2001 and 2048 give 6,411), and where it does apply,
  the string ends in garbage. In v4c 20 of 138 codes were over 2048 characters (at most 3,972), none cut. Both were
  removed from the frozen version.
- **Tools**: `ls`, `cat`, `grep`, `echo` (write a note or a test file), `time` (grounding and solving time of an
  encoding), `clingo` (run code or a file on an instance: 30 s grounding, 30 s solving, 3 answer sets of at most 80
  atoms shown), `search_templates` (8 closest library templates), `think`.
- **The think tool.** The model calls `think` with a question. The framework makes one call with reasoning on (at
  `THINK`, low), no tools, no schema, on the conversation so far plus the question, asking to end with conclusions
  (and the whole code when the question is about code). The result is the text of the conclusions; when the 8192-token
  limit cuts the reasoning before them, the end of the reasoning. The reasoning itself is never sent again. `think` is
  not available in ANALYZE.
- **Limits.** After 12 tool calls in a step the schema allows only the answer. A tool result is cut at 6000
  characters (`cat` gives files up to 20000).
- **Repeated calls are not run.** A call identical to an earlier one in the step, with no file written since, gets
  a note that its result is unchanged.
- **Malformed calls.** Up to 3 stray characters are removed from arguments the server could not read; an answer with
  no code counts as an error ("your answer has no code") and the step is asked again with another seed.

### 4.2 Procedures

Each code step carries in its task a fixed procedure for its kind of work, never for a type of problem:

- **write**: from the text to rules: input, output, choices, derived predicates, conditions, optimization, `#show`,
  check with the `clingo` tool before answering;
- **templates**: applying a template, renaming its predicates, converting arguments around it;
- **fix**: the usual clingo messages, each with a wrong line and its rewrite (taken from real failures, each checked
  with clingo);
- **debug**: from the smallest wrong instance to the rule at fault;
- **ground**: from the heaviest rules of the run to a smaller grounding.

### 4.3 Sampling

One temperature everywhere: 0.6, top-p 0.95, top-k 20 (the model's advised sampling with reasoning). Every
conversation on a piece of code has its own seed: the base seed plus the number of earlier conversations on that
piece, so every fix is a fresh sample. Turns inside one conversation keep the seed. Context window 131072 tokens;
every call at most 8192 generated tokens, reasoning included.

---

## 5. Steps and the state machine

A *piece of code* is the direct encoding, one subtask, or the final encoding. All run on the same machine.

| step | purpose | entered when | attempt? |
|---|---|---|---|
| ANALYZE | read the problem and the instances; tool calls only | no plan yet | no |
| PLAN | write the plan (input, output, choices, derived predicates, constraints, templates) | the model moves here, or after 12 calls | no |
| WRITE | write the code from the plan | after the plan; after an answer with no code | no |
| FIX | fix a clingo or template error, changing only what it needs | the code does not run | no (3 in a row, then it counts as a failure) |
| DEBUG | find the rule at fault from the smallest wrong instance | wrong answers, failing tests, a blamed subtask | yes |
| GROUND | make the grounding smaller | an instance too large or too slow | yes |
| DONE / STOP | right / out of attempts | – | – |

**Two levels of moves.**

- **Inside a conversation the model moves**, within a table. DEBUG and GROUND are offered only after a failed
  attempt (otherwise the model "debugged" code that was never wrong):

  | current step | the model may name |
  |---|---|
  | ANALYZE | ANALYZE, PLAN |
  | PLAN | PLAN (its answer ends it; no way back) |
  | code step, no failure yet | WRITE, FIX, DONE |
  | code step after a failure | WRITE, FIX, DEBUG, GROUND, DONE |

- **After an answer the code moves.** The code of the answer is saved and run; the run decides the next state,
  whatever `next_step` said: not running → FIX; right → DONE; wrong → an attempt, then DEBUG (GROUND when an instance
  is too large or too slow); after 3 wrong direct encodings → DECOMPOSE; after 5 wrong final encodings → STOP.

The machine is two transition tables (what the model may name; where the code may go after the plan and after a run).
A move outside them raises an error instead of changing state silently. The direct encoding, a subtask and the final
encoding differ only in what a failed attempt is: wrong instances, failing tests, a failure blamed on a subtask.

---

## 6. Planning and routing

**One analysis, three plans.** ANALYZE runs once. From its end, 3 plans are written in separate conversations with
seeds s, s+1, s+2. Each plan after the first sees the previous one and is asked for a different approach (another
representation of the choice or the state, another way to derive or check it): under a grammar the seed alone gave
nearly identical plans.

**The plan sees the whole library.** The PLAN message lists every template (name, description, predicates read and
defined, and for a composite its modules): 77 templates, about 5,100 tokens. It also says how to adapt a template
whose arguments differ. A plan can so give a piece of the problem to a tested template, in the direct encoding too.

**Vote on the best plan.** 3 voters, with their own system prompt, no tools and low reasoning, read the task and the
numbered plans; each answers `{"best": k}` (seed of the LLM + k). Majority wins; a tie goes to the lower number.

**Vote on the difficulty.** 3 voters rate the chosen plan of the whole problem, `{"difficulty": 1..5}`. The scale
describes what the plan contains, not the model's confidence:

| level | the plan contains |
|---|---|
| 1 | one choice and a few conditions, each on its own |
| 2 | one or two choices, values from simple aggregates or recursion, conditions that do not interact |
| 3 | several choices or derived values that the conditions combine, or an optimum |
| 4 | a state that changes over a sequence of steps, or several parts that must agree |
| 5 | several such parts together: a state over steps with counts, reachability or an optimum depending on it |

The majority level wins, the lower on a tie. From `DECOMPOSE_FROM` the problem is decomposed at once; below, the
direct encoding is written. The runs use `DECOMPOSE_FROM=5` (the code default is 4). An earlier design asked whether
the model could write the problem directly: it nearly always said yes.

The chosen plan is saved as a note. The conversation is then reset: every later step on that code starts from the
system prompt, the file list, the task and the plan. A new plan clears the list of failures shown.

---

## 7. Templates

### 7.1 The library

- **dumbo-asp** (30 templates, `@dumbo/<name>`): closures, reachability, orderings, set and graph properties, some
  puzzles, each with dumbo-asp's tests.
- **Supplementary** (47 templates, `@lib/<name>`): common modelling patterns written in the generate-define-test
  style of their sources, each citing it (Potassco guide, *Answer Set Solving in Practice*, Lifschitz's *Answer Set
  Programming*, the primer of Eiter, Ianni and Krennwallner, Gebser and Schaub in AI Magazine). They are taken from
  textbooks, not from the benchmark problems, so that the library stays general.
  - **35 modules**, each doing one thing: one choice, one derived predicate, one condition or one optimization (e.g.
    `at most one successor and one predecessor`, `single first node`, `reachability`, `every node reached`,
    `inertia`, `goal at the horizon`, `sum within capacity`).
  - **12 composites** that apply their modules, with the predicates passed between modules made local: distinct
    values, bijection, bounded subset, order with precedences, Hamiltonian cycle and path, STRIPS transition, STRIPS
    reaching the goal at some time, knapsack, bin packing, minimum set cover, no overlap on one resource. Example:

    ```
    - name: hamiltonian path
      code: |
        __apply_template__("@lib/at most one successor and one predecessor", (node, node), (link, link), (next, path)).
        __apply_template__("@lib/single first node", (node, node), (next, path), (first, first)).
        __apply_template__("@lib/reachability", (start, first), (link, path), (reach, __reach)).
        __apply_template__("@lib/every node reached", (node, node), (reach, __reach)).
    ```

    A problem that needs a pattern without one of its conditions applies only the modules it needs (a path that need
    not visit every node: the first two modules on the chosen nodes). Reason: with single-block templates the model
    found the right template and did not apply it when one condition did not fit.
  - **Tests**: 71 hand-written cases (facts and all expected answer sets, the optimal ones when optimizing); every
    module has its own, and the composites run the tests of the earlier single-block patterns.

### 7.2 Applying a template

A template is applied with dumbo-asp's `__apply_template__("name", (template_pred, my_pred), ...)`. Its rules are
copied with those predicates renamed; its other predicates stay local to that application, with fresh names. The
framework expands every application separately and records the origin of every predicate (which subtask, which
library template, the encoding, the instance). A supplementary template is defined in the program that applies it,
after the modules it applies, each once, so dumbo-asp expands it in one pass; a subtask's template may itself apply
supplementary ones. The system prompt states that the code of a template is never copied or rewritten: it is adapted
with rules around the call.

### 7.3 Search

`search_templates` embeds the keywords (qwen3-embedding:8b, with its query instruction) and returns the 8 templates
whose catalogue line is closest by cosine, named as they are applied (`@dumbo/...`, `@lib/...`), with the rules to
adapt their arguments. The template embeddings are computed once per server, model and library.

---

## 8. Clingo errors

The system prompt contains a clingo reminder: what forms clingo accepts and what keeps the grounding small. The
reminder is a list of 17 named rules (`- Names: ...`, `- Bodies: ...`, `- Safety: ...`; grounding: `Variables`,
`Recursion`, `Totals`, ...), each with correct forms and the forms from other languages it forbids.

**The rules an error breaks.** In FIX, under the error, the step gets the rules of the reminder that the error breaks:

```
Your encoding encodings/encoding_13.lp does not run:
line 13: error: syntax error, unexpected (
The rules of clingo it breaks (from the clingo reminder in the system prompt):
- Names: a predicate or a constant starts with a lowercase letter; a variable starts with an uppercase letter and
  never takes arguments:
    ns(N) :- N = #count{ V : node(V) }.     (never Ns(N): clingo reads Ns as a variable)
```

1. **Patterns first.** 11 patterns of the usual mistakes are matched on the lines the error names (comments removed)
   or on the error text: an uppercase name before `(`, `=<` or `==`, `//` or `min(`, a parenthesised group of literals
   in a body, an aggregate inside arithmetic or as a head, a bare variable in a choice condition, `unsafe`, prose
   instead of code.
2. **Embedder otherwise.** When no pattern matches, the error and its lines are embedded and compared with the rules;
   at most 2 rules with cosine ≥ 0.65 are given.
3. Errors that are not clingo's (no code, the wiring, dumbo-asp) get none. The fix of a subtask that cannot be used
   gets them the same way.

Measured offline on 462 clingo errors of earlier v4 runs: 459 got their rules from the patterns, 1 from the embedder,
2 none. Reason: in one grid of runs, 99 of 205 encodings did not run, 57 for forms of other languages, several of them
already forbidden by the reminder; one run wrote `Ns(N) :- ...` in 13 encodings in a row.

**Other help in FIX.** Clingo's error positions in the expanded program are mapped back to lines of the agent's
encoding, or to the template application that contains them. When the same error in the same rule appeared in
earlier encodings of the phase, the fix is told how many and which (the same unsafe rule had come back in 10 of 18
encodings). After 3 fixes in a row the error counts as a failed attempt.

---

## 9. Branch A: the direct encoding

1. **WRITE.** The agent writes the encoding following the plan, checks it with the `clingo` tool, and answers with
   `strategy` and `code`.
2. **Run.** The framework expands the templates and runs the encoding on every visible instance (30 s grounding, 120 s
   solving), enumerating up to 3 answer sets, or the optimal ones when the encoding optimizes. The answers are
   compared with the expected outputs, projected on the output predicates.
3. **Outcome.** Not running: FIX (§8). Wrong: a failure record, e.g. "encoding 3, \<strategy\> → wrong, 1/3 instances;
   on i1 the expected output is not an answer set ...", then DEBUG or GROUND with the last encoding, its run and every
   failure since the plan. Right: DONE.
4. After 3 wrong direct encodings the problem is decomposed; the decomposer gets the direct plan and its failures.

---

## 10. Branch B: decomposition into tested templates

### 10.1 Decomposition and wiring

The decomposer returns the output predicates and a list of subtasks:

```
{"goal": "what it guarantees, in one sentence",
 "description": "meaning and range of every argument, as the instance gives them",
 "in": "predicates it reads, name/arity",
 "visible": "predicates it defines, name/arity",
 "templates": "library templates that implement it (optional)",
 "rename": {"in/visible name": "problem predicate it is applied on"},
 "adapters": "rules giving an in from the instance or from another subtask"}
```

- **Reuse**: a subtask may reuse another's pattern with its own wiring (`{"reuse": "S1", "rename": ..., "adapters": ...}`).
- **State over time**: a subtask never defines what it reads; a state is read with one predicate and defined with
  another, joined by an adapter (`state(K+1,X,V) :- next(K,X,V)`).
- **Argument ranges**: the description gives each argument as the instance gives it (the range, the first index, the
  constants), and the test generator uses exactly those values.
- **Wiring check, in code**, before any code is written. A decomposition with issues is asked again, up to 3 times:
  every `in`/`visible` renamed onto a predicate name; no two subtasks define the same predicate; adapters parse, run
  in clingo and redefine neither a subtask nor the instance; every `in` is given by the instance, a subtask or an
  adapter; every output is defined; every predicate has one arity. Subtasks still with issues leave the fixed wiring:
  the final encoding's task lists them, with the wanted wiring and the issues.
- **Review**: a checker reviews the decomposition in up to 3 rounds, first each subtask alone, then the whole with
  those judgements, and may return a corrected decomposition (checked again).

### 10.2 Choosing what to implement

The agent sees the decomposition and the failed direct attempts and answers `{"implement": [...]}`, restricted to the
existing ids. A piece too small to test (one constraint) is left to the final encoding. The task states the cost: each
subtask costs tests and at least one implementation.

### 10.3 Tests, code, template

- **Tests.** A subtask that applies exactly one library template inherits its tests. Otherwise the test generator
  writes tests from the subtask's description alone: facts over `in` and *all* expected answer sets projected on
  `visible`.
- **Implementation.** The subtask runs on the same state machine (ANALYZE, PLAN with the vote, WRITE, ...), with the
  tests in place of instances. Its code must parse, read only its `in` and define its `visible` (interface check),
  pass every test (up to 50 answer sets compared as a set, 10 s per test), and ground within limits.
- **Disputed tests.** The agent may say a test is wrong (`wrong_test`, with a reason on its facts). The test generator
  re-checks that test with reasoning, and corrects the tests or keeps them with an explanation.
- **Template.** When the tests pass, the code becomes a template `tiger/S<k>`: `in`/`visible` are its interface, every
  other predicate is local. Test results and timings are stored with it.
- **Parallelism.** With several LLM servers (`subtasks` strategy) the chosen subtasks are implemented in parallel, one
  server each.

### 10.4 The final encoding

- **The framework writes the wiring** at the head of every final encoding: for each subtask, its adapters and the
  application of its template with the decomposer's renaming; only templates whose tests pass. The agent writes the
  rest: the subtasks without a template, the glue, the `#show`.
- **The wiring cannot be redefined.** A final encoding whose own rules define a predicate the wiring defines is an
  error to fix. Without this, the model re-solved the whole problem beside the templates.

### 10.5 Blame and repair

A final encoding that runs with wrong answers has its failure assigned to one subtask. The assignment rests on the
abstract syntax tree (AST) of the program, from clingo's own parser (`clingo.ast`), which links every predicate, and
so every ground rule, to the piece of code it comes from:

- **Origin of every predicate.** Each template application of the encoding is expanded alone by dumbo-asp. The
  expanded rules are parsed into their AST, and every predicate in a rule head is given the origin of that
  application: the subtask `Sk`, or the library template. The encoding's own rules (everything but the applications)
  are parsed the same way and get the origin "encoding"; predicates given only as facts of the instance get
  "instance". Since dumbo-asp gives the local predicates of each application fresh names, no two origins share one.
- **Ground rules per origin.** The expanded program is grounded with clingo's text output (`--text`). Every ground
  rule is keyed by the predicate of its head; a ground constraint, which has no head, by its first local predicate
  (`__name`, which only a template defines), else its first predicate. The counts per predicate are summed per origin.
- **Rules of the encoding, with lines.** The AST of the encoding's own rules keys every rule by the predicates it
  defines (or, for a constraint, those it reads), with its line. The ground counts then name the 5 rules of the
  encoding, and the 5 of the templates, that ground the most, each with its line in the encoding or in `templates/Sk.lp`.
- **Constraints, from the AST.** The constraints are the AST rules whose head is `#false`. The UNSAT analysis (§11)
  removes them one at a time and reports those without which an answer set exists, again with their line and origin.

From these the failure is assigned:

1. **By statistics**: on the instances too large or too slow, the ground rules per origin are summed; when one
   subtask makes at least half of them, that subtask is blamed, with no LLM call.
2. **By the agent** otherwise: it reads the encoding, the run report (ground rules per origin, the heaviest rules with
   their lines, the UNSAT constraints and what they lack) and the list of applied subtasks, and answers
   `{"subtask": "Sk" | "none"}` (`none`: the encoding's own rules). An answer naming no applied subtask counts as
   `none`.

A blamed subtask is told that its tests pass, so the failing case is one they miss: it writes that case as a new test
from the failing run, then fixes its code (DEBUG or GROUND, from its last code) until all its tests pass. Then a new
final encoding is written. After 5 wrong final encodings the round stops. A final encoding that does not run blames no
subtask and is written again.

---

## 11. Diagnostics of a run

- **Ground rules by origin.** The program is grounded with text output; every ground statement is attributed to the
  predicate of its head (for a constraint, its first local predicate) and from there to its origin: a subtask, a
  library template, the encoding, the instance.
- **Ground rules by rule.** The encoding is parsed into its AST, each rule keyed by the predicates it defines or
  constrains. The report lists the 5 rules of the encoding, and the 5 of the templates, that ground the most, with
  their lines.
- **Why a program is UNSAT.** On the smallest instance that should have an answer set, constraints are removed one
  at a time (at most 30, 10 s each); the report names those without which an answer set exists, with their line in
  the encoding or the template.
- **What a violated constraint lacks.** For those constraints the runner takes an answer set without the constraint,
  instantiates the constraint on it, and computes the brave consequences. For each atom the constraint needs, it says
  whether any answer set derives it, which atoms of that predicate are derived, and what their rules read. A goal
  constraint `:- not goal` becomes, e.g., "parity(8,1,2,1) is never derived; parity derives 9 atoms ...; its rules
  read beeped/3: none".

These reports reach DEBUG, GROUND and the task of a blamed subtask.

---

## 12. Termination and the returned encoding

After every run of the direct or the final encoding, the framework keeps the **best** encoding so far: the one right on
the most visible instances (the newer on a tie; one that does not run scores −1). The round ends at DONE with the right
encoding, or at STOP with the best one. The encoding is stored as it ran, with its templates expanded as they were then
(a subtask repaired later changes its template). Reason: runs ended with a final encoding worse than an earlier direct
one.

---

## 13. The problem folder

```
problem.md, instances/<name>.lp, .expected  inputs (never written by the agent)
notes/<where>.md                            the chosen plan of each piece (direct, S1, final)
encodings/encoding_K.lp, encoding_K.json    the encodings, numbered from 1, and what each tried
runs/encoding_K.json                        per instance: outcome, seconds, ground rules by origin, heaviest rules,
                                            UNSAT constraints and what they lack
runs/encoding_K.lp                          the program that ran (templates expanded)
kept.json                                   the encoding the round ends with
failures.json                               [{"id": "F1", "phase", "encoding", "subtask", "text"}]
votes/vote_K.json                           the answers of each vote and its decision
subtasks/                                   decomposition.json, S1.json, ..., chosen.json
templates/                                  S1.lp (the template), S1.tests.yaml, S1.json (test results, timings)
conversations/NNN_step.json                 every conversation, with the reasoning of the calls that reason
usage.jsonl                                 one record per LLM call, tool call and run of code
```

---

## 14. Evaluation protocol

**Problems.** 18 problems, 136 instances: 15 from the LP/CP Programming Contest, with the contests' instances (2021: ball_sort, buttons_and_scissors, crazy_frog, pipes, water_sort; 2022:
beer_jugs, fortress, hashi, robeep, slant; 2026: centered_door, hot_pots, minizinc_derby, reversible_ledger,
strawberry_vanilla); and sudoku, graeco_latin, latin_diagonal. Each is scored by the contest's checker, the official
solutions or a reference encoding (table below). Problem texts are not changed to add hints (only
ambiguities were fixed).

**Visibility.** The agent's folder holds the problem text, the example instance and 2 more instances, the smallest and
the largest. All others are hidden and used only for scoring.

**Scoring.** The returned encoding is run on every instance with 60 s of grounding and 180 s of solving. An instance
is correct by the problem's criterion:

| criterion | correct when |
|---|---|
| checker | the contest's checker accepts the first answer set |
| reference | the answer sets projected on the output equal the reference encoding's (up to 1,000; beyond, not correct) |
| official | exactly one answer set, equal to the official solution (none when the instance is UNSAT) |
| derby | every answer set is an order reaching the official optimum (minizinc_derby) |

Scores are reported on all instances and on the hidden ones alone. For every LLM call the framework records role,
piece of code and step, prompt and generated tokens (reasoning included), time, and whether the answer was cut, empty
or timed out; it also times every tool call and run of code, so cost can be broken down by step.

**Runs.** One configuration per GPU, from a frozen copy of the code, all problems with the same seed (0), no LLM cache.
Settings of the reference runs: `TEMPERATURE=0.6 DECOMPOSE_FROM=5 DIRECT_ATTEMPTS=3 THINK=low LLM_CACHE=off`.

**Results.** v4c (12 December 2026, 4 GPUs, before the two additions): 93/126 instances, 67/92 hidden (water_sort not
scored; buttons_and_scissors crashed on a server error).

| problem | v4c | time (h) | | problem | v4c | time (h) |
|---|---|---|---|---|---|---|
| sudoku | 4/4 | 0.09 | | slant | 10/10 | 0.74 |
| latin_diagonal | 5/5 | 0.21 | | fortress | 10/10 | 0.83 |
| graeco_latin | 4/4 | 0.26 | | strawberry_vanilla | 1/5 | 1.41 (decomposed) |
| hot_pots | 5/5 | 0.33 | | centered_door | 4/5 | 1.95 |
| beer_jugs | 10/10 | 0.39 | | ball_sort | 0/10 | 2.24 (decomposed) |
| pipes | 10/10 | 0.58 | | robeep | 10/10 | 2.32 (decomposed) |
| minizinc_derby | 4/4 | 0.61 | | crazy_frog | 6/10 | 2.52 (decomposed) |
| hashi | 10/10 | 0.66 (decomposed) | | reversible_ledger | 0/4 | 2.92 (decomposed) |
| | | | | buttons_and_scissors | crash | 0.99 |

The frozen version is being re-run on one GPU, problems in order of v4c's time, to check that it reproduces these
results. At 13:50 on 15 December: sudoku 4/4, latin_diagonal 5/5, graeco_latin 4/4, hot_pots 5/5, beer_jugs 10/10,
pipes 10/10, minizinc_derby 4/4 (42/42, all direct; 1.86 h against 2.47 h in v4c); hashi, slant and fortress running.

---

## 15. Parameters

| parameter | default | meaning |
|---|---|---|
| `PLANS` | 3 | plans per analysis |
| votes | 3 | voters for the best plan and for the difficulty |
| `DECOMPOSE_FROM` | 4 (runs: 5) | difficulty from which the problem is decomposed at once; 6: never |
| `DIRECT_ATTEMPTS` | 3 | wrong direct encodings before decomposing |
| `MAX_ATTEMPTS` | 5 | wrong encodings of a subtask and of the final encoding before stopping |
| `ERROR_FIXES` | 3 | fixes in a row before an error counts as a failed attempt |
| `DECOMPOSER_RETRIES` / `DECOMPOSER_REVIEWS` | 3 / 3 | decomposer retries on wiring issues / checker rounds |
| `TOOL_CALLS` | 12 | tool calls per step, then only the answer |
| `MAX_TOKENS` | 8192 | generated tokens per call, reasoning included |
| `NUM_CTX` | 131072 | context window |
| `TEMPERATURE` / `TOP_P` / `TOP_K` | 0.6 / 0.95 / 20 | sampling, in every step |
| `SEED` | 0 | base seed; + n per conversation on a piece of code; + k per voter |
| `THINK` | (model's) | reasoning of `think`, decomposer, checker, test generator; runs: low |
| `VOTE_THINK` | low | reasoning of the voters |
| `TOOL_GROUND` / `TOOL_SOLVE` | 30 s / 30 s | limits of the agent's `clingo` tool |
| run of an encoding | 30 s / 120 s | grounding / solving on a visible instance |
| scoring | 60 s / 180 s | grounding / solving on every instance |
| `RESULT_CHARS` / `CAT_CHARS` | 6000 / 20000 | tool result cut / `cat` limit |
| `CLINGO_RULES` | on | the clingo rules an error breaks, given in FIX |
| `CLINGO_RULES_CLOSE` | 0.65 | least cosine of a rule given by the embedder |
| `LIBRARY_SUPPLEMENTARY` | on | the 47 `@lib` templates; off: dumbo-asp's 30 only |
| `EMBED_MODEL` | qwen3-embedding:8b | embedder of the template search and of the clingo rules |
| server failures | retried after 30, 120, 300 s | then the run fails |

---

## 16. Design choices and the evidence behind them

| choice | problem it addresses |
|---|---|
| JSON messages under a grammar | with native tool calls, unclosed calls came back empty after tens of thousands of tokens, or as server errors |
| the code decides the step after a run; DEBUG/GROUND only after a failure | the model alternated WRITE and DEBUG for minutes without writing an encoding |
| 3 plans, each asked to differ from the previous | under a grammar, seed-varied prompts gave nearly identical plans |
| difficulty rated on what the plan contains | asked whether it could write the problem directly, the model nearly always said yes |
| wiring written by the decomposer, checked in code | final encodings passed predicates of the wrong arity to templates, whose rules then never fired |
| the wiring cannot be redefined | the model re-solved the whole problem beside the templates |
| blame plus a new test from the failing run | a blamed subtask still passing its old tests was rewritten blindly |
| best encoding kept, not the last | runs ended on a final encoding worse than an earlier direct one |
| repeated-error notice | the same unsafe rule came back in 10 of 18 encodings |
| clingo rules given under the error | half of the encodings did not run, mostly for forms of other languages the reminder already forbade |
| modular supplementary templates | the model did not apply a template when one of its conditions did not fit |
| supplementary templates from textbooks, switchable | dumbo-asp has none of the generate-and-test patterns most encodings start from; external sources keep the library general, the switch allows the ablation |
| no hidden reasoning in the agent's turns; `think` as a tool | long hidden reasoning ran into the token limit and returned empty answers |
| one temperature everywhere | runs with a low temperature to write and a high one to plan and unstick scored lower |

**Open measurements.** The two additions have no ablation yet: the effect of the clingo rules and of the library on
this version is to be measured with `CLINGO_RULES=off` and `LIBRARY_SUPPLEMENTARY=off` on the same problems and seed,
and the library on problems not used during development.
