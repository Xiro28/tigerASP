# tigerASP: architecture and operation

tigerASP is an agent that writes Answer Set Programming (ASP) encodings from a natural-language problem statement. Given a problem text and a few example instances, it produces a clingo encoding whose answer sets are the solutions of every instance of the problem, including instances it never sees. This document describes the architecture of version 4 and how one problem is solved, from the text to a scored encoding.

---

## 1. Overview

The system combines three ideas:

1. **One LLM agent driven by a finite state machine.** The agent works in a sequence of steps: analyse, plan, write, fix, debug, reduce grounding. The model proposes the next step, and a deterministic state machine accepts or overrides it. The outcome of running the code decides every move that matters: whether the code is right, whether a failure counts as an attempt, and when to decompose or stop.
2. **Two branches: direct or decomposed.** An easy problem is encoded in one piece. A hard problem is split into subtasks. Each subtask is implemented and unit-tested alone, then frozen into a reusable ASP *template*. The final encoding composes the templates through a wiring that is checked in code.
3. **Execution-grounded feedback.** Every encoding is run with clingo on the visible instances. The agent then gets the failures together with structural diagnostics of the run:
   - the ground rules made by each rule and each template;
   - which constraint makes an instance UNSAT;
   - which atom a violated constraint needs but never gets.

```
problem text + example instances
          │
          ▼
   ANALYZE ──► PLAN ×3 ──► vote: best plan ──► vote: difficulty
                                                  │
                     ┌────────── < threshold ─────┴──── ≥ threshold ──────┐
                     ▼                                                    ▼
          Branch A: direct encoding                        Branch B: decomposition
      WRITE → run → FIX / DEBUG / GROUND            decomposer + checker → wiring check
          │  (3 wrong attempts) ─────────────────►  choose subtasks → tests → implement
          ▼                                          → template per subtask
        DONE                                         → final encoding (wiring fixed)
                                                     → run → blame a subtask → repair
                                                              │
                                                              ▼
                                                   DONE, or STOP with the best encoding
```

---

## 2. Design principles

- **The problem folder is the only memory.** The agent works inside one folder per problem: the problem text, the visible instances with their expected outputs, and the artifacts the framework writes, such as encodings, runs, failures, votes, plans, subtasks and templates. Every step starts a new conversation whose first message lists the folder's files. Information passes from one step to the next only through files. The agent's own notes are files too. This keeps every prompt short. It also makes every run reproducible and inspectable.
- **The model gives content and the code acts.** Tools take only content: a path, a file's text, keywords, a program. The framework runs the commands, so the model has no command line to get wrong.
- **Decisions are structured.** Every message of the model is one JSON object constrained by a JSON schema, which the server enforces as a decoding grammar. Choices are never parsed from prose: the best plan, the difficulty, which subtasks to implement, which subtask is to blame.
- **Errors and failures are different things.** A clingo error (syntax, unsafe variable, grounding blow-up) is fixed at once and does not count as an attempt. An encoding that runs and gives wrong results is an attempt, and every later step is told the list of attempts.
- **Templates are tested code and are never rewritten.** A library template, or a subtask's template whose tests pass, is applied as it is. When its interface does not fit, the agent adapts the *input* with conversion rules around the application.
- **The decomposer wires and the code checks.** The decomposition states how each subtask connects to the problem's predicates and to the other subtasks. The connections are verified before any code is written.

---

## 3. Components

| component | role | reasoning |
|---|---|---|
| **Agent** | analyses, plans, writes and repairs code; chooses the subtasks to implement; blames a subtask no hidden reasoning in its turns; a bounded explicit `thought` first in every answer and in the calls that run or write; before WRITE and DEBUG, a reasoning call distilled into notes (§4.1) |
| **Voters** | choose the best of several plans; estimate the difficulty of a plan | short (low) |
| **Decomposer** | splits the problem into subtasks with their interfaces and wiring; may consult the template library | on |
| **Decomposition checker** | reviews each subtask alone, then the whole decomposition; may return a corrected one | on |
| **Test generator** | writes unit tests for a subtask from its description alone; re-checks a test the agent disputes | on |
| **Template library** | 30 tested ASP templates of dumbo-asp (graph closures, reachability, orderings, puzzles, ...) and 21 supplementary ones, common modelling patterns from ASP textbooks and guides, each citing its source (generate-and-test assignments, graph problems, grid adjacency, STRIPS-style change, resources and optimization); retrievable by embedding similarity | – |
| **Template engine** | expands template applications into plain ASP with fresh local names (dumbo-asp) | – |
| **Runner** | runs clingo on instances, compares with the expected outputs, and produces the diagnostics | – |
| **State machine** | holds the legal moves between steps and runs the step actions | – |

All LLM roles use the same model; the experiments use one open-weight 27B model served by Ollama. Only the agent's own turns run without hidden reasoning; they reason in a short field of their answer instead. The roles that make one large structured decision (decomposing, checking, writing tests) reason, and the voters reason briefly.

---

## 4. The agent loop

### 4.1 Messages as schema-constrained JSON

The agent does not use the server's native tool-calling. Each turn is sent with a JSON schema as the response format. The schema is a union (`anyOf`) of one object per tool and one for the answer:

```json
{"tool": "clingo", "next_step": "WRITE", "code": "...", "instance": "instances/example.lp"}
{"tool": "answer", "next_step": "DONE", "strategy": "one line", "code": "the whole encoding"}
```

- **Every message names its next step.** `next_step` is the step the model wants after this message. The schema of each turn allows only the steps that can legally follow the current one.
- **Every string field is capped.** Text fields have a maximum length of 2048 characters, so the grammar always closes the object. A message can never run on without end, and a cut code simply fails to run.
- **A bounded thought comes first.** Every answer, and every call of the tools that run or write (`clingo`, `echo`, `search_templates`), has a required `thought` field, the first property of its schema: at most 1000 characters in an answer, 400 in a tool call; the read-only tools have none. In WRITE it says how the plan becomes rules; in FIX, DEBUG and GROUND it is the diagnosis: the rule at fault and why; in a tool call, why the call. The grammar makes the model write this short chain of thought before it chooses the tool, the next step and the code, and closes it at its bound, so the reasoning can never consume the answer.

  ```json
  {"thought": "reach/1 is a closure: the start node, then one edge at a time", "tool": "answer", "next_step": "DONE",
   "strategy": "recursion on edge from start", "code": "reach(X) :- start(X).\nreach(Y) :- reach(X), edge(X,Y)."}
  ```
- **Reasoning before a step, in two passes.** Before WRITE, FIX and DEBUG the state machine runs two calls. The first reasons freely (reasoning on, no tools, no schema, at most 8192 tokens) on the briefing of the step, with the last code in FIX and DEBUG. The second, without reasoning and under a schema, distills what the first wrote, even when cut by the limit, into `conclusions`, what to try to `avoid` (syntax and rules the reasoning found wrong, with no fix stated, since the reasoning itself can be wrong about the syntax) and `open` points, which are saved as a note and shown in the step. This separates long free reasoning, which the model is trained for, from the structured turn, where a grammar and a token limit would cut it: with reasoning inside a schema-constrained turn, a reasoning that hit the limit left an empty answer.
- **Tools.** The tools are `ls`, `cat`, `grep`, `echo` (write a note or a test file), `time` (grounding and solving time of an encoding), `clingo` (run code or a file on an instance) and `search_templates` (retrieval over the library).
- **Tool-call limit.** After 12 tool calls in a step, the schema allows only the answer.
- **Repeated calls are not run.** A call identical to an earlier one in the step, with no file written since, is answered with a note that its result is unchanged.

### 4.2 Steps and the state machine

A *piece of code* is the direct encoding, one subtask, or the final encoding. Each one goes through the same steps:

| step | purpose | entered when | counts as an attempt |
|---|---|---|---|
| ANALYZE | read the problem and instances; tool calls only, no code | the piece has no plan yet | no |
| PLAN | write a structured plan (input, output, choices, derived predicates, constraints, templates to apply) | the model moves here from ANALYZE, or after 12 calls | no |
| WRITE | write the code from the plan | after the plan; after an answer without code | no |
| FIX | fix a clingo or template-engine error, changing only what it needs | the code does not run | no (at most 3 in a row, then it counts as a failed attempt) |
| DEBUG | find the rule at fault from the smallest wrong instance | wrong results; failing tests; a blamed subtask | yes |
| GROUND | reduce the grounding | an instance is too large or too slow | yes |
| DONE / STOP | right; out of attempts | – | – |

**The two levels of moves.**

- **Inside a conversation the model moves.** The table below lists the steps a message may name. DEBUG and GROUND become available only after a failed attempt, which prevents loops of "debugging" code that was never wrong.

  | current step | the model may name |
  |---|---|
  | ANALYZE | ANALYZE, PLAN |
  | PLAN | PLAN (its answer ends it; there is no way back to ANALYZE) |
  | code step, no failure yet | WRITE, FIX, DONE |
  | code step after a failure | WRITE, FIX, DEBUG, GROUND, DONE |

- **After an answer the code moves.** The answer's code is saved and run, and the run decides the next state whatever `next_step` said:
  - an encoding that does not run goes to FIX;
  - a right one goes to DONE;
  - a wrong one is an attempt and goes to DEBUG, or to GROUND when the run is too large or too slow;
  - after 3 wrong direct encodings the next state is DECOMPOSE;
  - after 5 wrong final encodings it is STOP.

**No branching to another plan.** A variant restarted the code from the next plan of the vote, with a clean context, after 2 failed attempts on one plan, to counter anchoring on a wrong modelling. It was removed: in one benchmark run it restarted 7 times, all on the direct encoding, and no restart produced a correct encoding, while it took the third attempt away from the best plan (one problem solved on the third attempt of the best plan in an earlier run ended unsolved).

The state machine is two transition tables: one for what the model may name, one for where the code may go after the plan and after a run. Any move outside the tables raises an error rather than silently changing state. The direct encoding, each subtask and the final encoding all run on the same machine. They differ only in what a failed attempt means: wrong instances, failing tests, or a failure blamed on a subtask.

### 4.3 Procedures

Each code step carries in its task a fixed, general procedure for its kind of work. A procedure is never specific to a type of problem:

- **write:** from the text to rules: input, output, choices, derived predicates, conditions, optimisation, `#show`, check.
- **templates:** how to apply a template, rename its predicates, and convert arguments around it.
- **fix:** each common clingo message, with a wrong line and its rewrite. The examples come from real failures, and each was verified with clingo.
- **debug:** from the smallest wrong instance to the rule at fault.
- **ground:** from the heaviest rules of the run to a smaller grounding.

### 4.4 Sampling and diversity

Every conversation on the code has its own seed: the base seed plus the number of earlier conversations on that piece. Each fix is therefore a fresh sample. Turns inside one conversation keep the same seed.

The temperature depends on the step, set per turn:

| step | temperature | top-k | why |
|---|---|---|---|
| WRITE, FIX | 0.25 | 20 | follow the plan; change only what the error needs |
| plans after the first | 0.85 | 40 | find a different approach |
| DEBUG, GROUND after 2 failures on one plan | 0.85 | 40 | get out of a stuck line of repair |
| everything else (ANALYZE, first plan, votes, decomposer, checker, test generator) | 0.6 | 20 | the model's advised sampling |

---

## 5. Planning and the routing decision

**One analysis, three plans.** ANALYZE runs once. From the end of the analysis, 3 plans are written in separate conversations with different seeds. Each plan after the first is shown the previous one and asked for a *different* approach: another representation of the choice or the state, another way to derive or check it. Under a decoding grammar the seed alone gave nearly identical plans.

**The plan sees the template library.** The PLAN message lists the whole template library, each template with its description and the predicates it reads and defines (about 1,800 tokens). It also lists the rules for adapting a template whose arguments differ. A plan can therefore assign a piece of the problem to a tested template and keep its own rules for the adaptation and for what no template covers. This holds for the direct encoding too.

**Vote on the best plan.** Three independent voters, with short reasoning and no tools, read the task and the numbered plans. Each answers `{"best": k}`, and the majority wins; on a tie, the first plan.

**Vote on the difficulty.** Three voters rate the chosen plan of the whole problem on a 1–5 scale. The scale is tied to what the plan contains, not to the model's confidence:

| level | the plan contains |
|---|---|
| 1 | one choice and a few independent conditions |
| 2 | one or two choices, values from simple aggregates or recursion, non-interacting conditions |
| 3 | several choices or derived values that the conditions combine, or an optimum |
| 4 | a state that changes over a sequence of steps, or several parts that must agree |
| 5 | several such parts together: a state over steps with counts, reachability or an optimum depending on it |

The majority level is the difficulty, the lower one on a tie. From a threshold (default 5) the problem is decomposed at once. Below it, the direct encoding is written. An earlier design asked the model whether it could write the problem directly, and the answer was almost always yes. Rating what the plan contains avoids this self-assessment bias.

The chosen plan is saved as a note. The conversation is then reset: every later step on that code starts from the system prompt, the file list, the task and the plan. A new plan clears the list of failures before it.

---

## 6. Branch A: the direct encoding

1. **WRITE.** The agent writes an encoding following the plan. It runs it with the `clingo` tool before answering, and answers with `strategy` and `code`.
2. **Run.** The framework:
   - expands the template applications;
   - runs the encoding on every visible instance, with 30 s of grounding and 120 s of solving;
   - enumerates up to 3 answer sets, or the optimal ones when the encoding optimises;
   - compares the answers with the expected outputs, projected on the output predicates.
3. **Outcome.**
   - *Does not run:* FIX. Clingo's error positions in the expanded program are mapped back to lines of the agent's encoding, or to the template application that contains them. When the same error in the same rule recurs across encodings, the fix is told so and shown the rule.
   - *Wrong:* a failure record is added, for example "encoding 3, \<strategy\> → wrong, 1/3 instances; on i1 the expected output is not an answer set ...". The next step is DEBUG or GROUND, with the last encoding, its run and all the failures since the plan.
   - *Right:* DONE.
4. After 3 wrong direct encodings, the problem moves to the decomposition. The decomposer receives the direct plan and the failures.

---

## 7. Branch B: decomposition into tested templates

### 7.1 Decomposition and wiring

The decomposer returns the output predicates and a list of subtasks:

```
{"goal": "what it guarantees, in one sentence",
 "description": "meaning and range of every argument, as the instance gives them",
 "in": "predicates it reads, name/arity",
 "visible": "predicates it defines, name/arity",
 "rename": {"in/visible name": "problem predicate it is applied on"},
 "adapters": "rules giving an in from the instance or from another subtask"}
```

- **Reuse.** A subtask may reuse another subtask's pattern with its own wiring.
- **State over time.** A state carried across steps is read with one predicate and defined with another, connected by an adapter, for example `state(K+1,X,V) :- next(K,X,V)`. This way a subtask never defines what it reads.
- **Wiring check.** Before any code is written, the wiring is checked by code. A decomposition with issues is asked again, up to 3 times. The check looks for:
  - every `in`/`visible` predicate mapped onto a real predicate;
  - no two subtasks defining the same predicate;
  - adapters that parse and are safe;
  - every input given by the instance, a subtask or an adapter;
  - every output defined;
  - consistent arities across the instance, the renamings and the adapters.
- **Review.** A checker then reviews the decomposition in up to 3 rounds. It first judges each subtask alone, then the whole decomposition with those judgements, and may return a corrected decomposition.

### 7.2 Choosing what to implement

The agent sees the decomposition and the failed direct attempts. It chooses which subtasks deserve a tested template, answering `{"implement": [...]}` restricted to the existing ids. A piece too small to be worth testing, such as one constraint, is left to the final encoding. The task states the cost: each subtask costs tests and at least one implementation.

### 7.3 Tests first, then code, then a template

- **Tests.** A subtask that applies exactly one library template inherits that template's tests. Otherwise the test generator writes tests from the subtask's description alone. Each test is a set of facts over `in` together with *all* expected answer sets projected on `visible`.
- **Implementation.** The subtask runs through the same state machine (ANALYZE, PLAN with a vote, WRITE, ...), with the tests in place of instances. The code must:
  1. parse, read only its `in` and define its `visible` (the interface check);
  2. pass every test, comparing up to 50 answer sets as a set;
  3. ground within limits.
- **Disputed tests.** The agent may claim that a test is wrong, with a reason on its facts. The test generator then re-checks that test by hand, with reasoning, and either corrects the tests or keeps them with an explanation.
- **Template.** When the tests pass, the code becomes a stateless template. Its `in`/`visible` predicates are the interface. Every other predicate is made local, so each application gets fresh names. The test results and timings are stored with the template.
- **Parallelism.** With several LLM servers, the chosen subtasks can be implemented in parallel, one server each.

### 7.4 The final encoding

- **The framework writes the wiring.** It puts the wiring at the head of every final encoding: for each subtask, its adapters and the application of its template with the decomposer's renaming. Only templates whose tests pass are applied. The agent writes the rest: the rules of the subtasks that have no template, the glue between the parts, and the `#show`.
- **The wiring cannot be redefined.** A final encoding whose own rules define a predicate the wiring defines is rejected as an error to fix. Without this rule, the model tends to re-solve the whole problem beside the templates.
- **Expansion keeps origins.** Each template application is expanded separately, and the origin of every predicate is recorded: which subtask, which library template, the encoding, or the instance.

### 7.5 Blame and repair

A final encoding that runs with wrong results has its failure assigned to one subtask:

1. **By statistics.** If some instances are too large or too slow, and one subtask makes at least half of their ground rules, that subtask is blamed.
2. **By the agent.** Otherwise the agent reads the encoding, the report and the applied subtasks, and answers `{"subtask": "Sk" | "none"}`. Here `none` means the encoding's own rules.

A blamed subtask is told that its tests pass, so the case it gets wrong is one they do not cover. It must write that case as a new test from the failing run, then fix its code so it passes all its tests. Then a new final encoding is written. After 5 wrong final encodings the round stops.

---

## 8. Diagnostics returned by a run

Beyond right or wrong, each run returns structural information:

- **Ground rules by origin.** The program is grounded with textual output. Each ground statement is attributed to the predicate of its head, or for a constraint to its first local predicate, and from there to the origin of that predicate: a subtask, a library template, the encoding or the instance.
- **Ground rules by rule.** The encoding is parsed into its AST, and each rule is keyed by the predicates it defines or constrains. The report lists the 5 rules, and the 5 template rules, that produce the most ground rules, with their line numbers.
- **Why a program is UNSAT.** On the smallest instance that should have an answer set, the constraints are removed one at a time, at most 30. The report names those without which an answer set exists, with their line in the encoding or in a template.
- **What a violated constraint lacks.** For the first constraints found this way, the runner takes an answer set of the program without the constraint. It instantiates the constraint's variables on it and computes the brave consequences. For each negated atom the constraint needs, it reports:
  - whether any answer set derives it;
  - which atoms of that predicate are derived;
  - what the defining rules read.

  A goal constraint such as `:- not goal` thus becomes "parity(8,1,2,1) is never derived; parity derives 9 atoms ...; its rules read beeped/3: none".

These reports reach the DEBUG and GROUND steps and the task of a blamed subtask.

---

## 9. Termination and the returned encoding

After every run, of the direct or of the final encoding, the framework keeps the *best* encoding so far. The best is the one right on the most visible instances, the newer one on a tie; an encoding that does not run scores −1. The round ends:

- at DONE, with the right encoding;
- at STOP, with the best encoding.

The returned encoding is stored as it ran, with its templates expanded as they were then, because a subtask repaired later changes its template.

---

## 10. Evaluation protocol

For each problem the agent's folder holds the problem text, the example instance and 2 more instances: the smallest and the largest. All other instances are hidden and used only for scoring. The returned encoding is run on every instance, with 60 s of grounding and 180 s of solving. An instance is correct according to the problem's criterion:

| criterion | an instance is correct when |
|---|---|
| checker | the contest's checker accepts the first answer set |
| reference | the projected answer sets equal those of a reference encoding (up to 1,000; beyond, inconclusive) |
| official | there is exactly one answer set, equal to the official solution (or none when the instance is UNSAT) |
| optimum | every answer set reaches the official optimum |

Scores are reported on all instances and on the hidden ones alone. The framework also records, for every LLM call:

- the role, the piece of code and the step;
- the prompt tokens (the whole conversation, sent again at every call) and the generated tokens, reasoning included;
- the time, and whether the answer was cut, empty or timed out.

It also times every tool call and every run of the code, so cost can be broken down by step.

---

## 11. Parameters

| parameter | default | meaning |
|---|---|---|
| plans per analysis | 3 | diverse plans; a vote picks one |
| voters | 3 | for the best plan and for the difficulty |
| decomposition threshold | 5 | difficulty (1–5) from which the problem is decomposed at once |
| direct attempts | 3 | wrong direct encodings before decomposing |
| attempts (subtask, final) | 5 | wrong encodings before stopping |
| error fixes in a row | 3 | before an error counts as a failed attempt |
| decomposer retries / checker rounds | 3 / 3 | |
| tool calls per step | 12 | then only the answer is allowed |
| text field length | 2048 characters | bound enforced by the decoding grammar |
| tokens per LLM answer | 8192 | reasoning included |
| tool run limits | 30 s grounding, 30 s solving | the agent's `clingo` tool |
| sampling | temperature 0.6, top-p 0.95, top-k 20 | per-conversation seeds; per-step overrides below |
| failed attempts on one plan before DEBUG explores | 2 | |
| temperature of WRITE and FIX | 0.25 | |
| exploring temperature / top-k | 0.85 / 40 | plans after the first; a stuck DEBUG or GROUND |
| thought length | 1000 / 400 characters | the first field of an answer / of a call of clingo, echo or search_templates |
| reasoning before WRITE, FIX and DEBUG | 8192 tokens | then distilled into conclusions, what to avoid and open points |

---

## 12. Design choices and the evidence behind them

| choice | observed problem it addresses |
|---|---|
| JSON messages under a grammar with bounded strings | with native tool calls, unclosed calls came back empty after tens of thousands of tokens, or as server errors |
| the code decides the step after a run | the model alternated between WRITE and DEBUG for minutes without writing an encoding |
| DEBUG/GROUND only after a failure | the same |
| several plans, each asked to differ from the previous | under a grammar, the same seed-varied prompt produced nearly identical plans |
| difficulty rated on what the plan contains | asked whether it could write the problem directly, the model nearly always said yes |
| wiring written by the decomposer and checked in code | final encodings passed templates predicates of the wrong arity, so the templates' rules silently never fired |
| supplementary templates taken from textbooks and guides, each citing its source, switchable off | dumbo-asp's library has none of the generate-and-test patterns most encodings start from; taking them from external sources, not from the benchmark problems, keeps the library general, and the switch allows the ablation with and without them |
| the wiring cannot be redefined | the model re-solved the whole problem beside the templates |
| blame plus a new test from the failing run | a blamed subtask that still passed its old tests was rewritten blindly |
| best encoding kept, not the last | runs ended on a final encoding worse than an earlier direct one |
| repeated-error notice | the same unsafe rule reappeared in 10 of 18 encodings |
| low temperature to write, high to plan and to unstick | hypothesis, to be measured: one fixed temperature everywhere flattens the exploration where it is needed and adds noise where it is not |
| a bounded thought before the code | hypothesis, to be measured: without hidden reasoning the model writes code with no diagnosis, while hidden reasoning ran past the token limit |
| reasoning in two passes before WRITE, FIX and DEBUG | without any free reasoning the share of correct encodings fell from 13% to about 5%; a reasoning tool chosen by the model was cut at the token limit in 46% of its calls, and only the end of the reasoning came back |
| what to avoid kept in the distillation | the reasoning found an invalid syntax and chose another form; the distilled conclusions kept the form but not the warning, and the code was written with the invalid syntax, then fixed twice into the same error |
| no hidden reasoning in the agent's turns | long hidden reasoning ran into the token limit and returned empty answers; as a tool, about 40% of the reasoning calls were cut and another 40% returned a tool call instead of conclusions |
