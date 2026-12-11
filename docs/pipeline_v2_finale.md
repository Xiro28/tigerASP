# tigerASP v2: one agent at the choice points

## In short

v2 replaces v1's chain of fixed modules (decomposer → tests → writers → composer) with **one agent**: an LLM with tools that works in the folder of a problem. The agent writes all the code, and makes the choices at the decision points. **The code fixes the order of the steps**, and calls the agent at each one.

- **The agent takes the place of v1's writers and composer.** The decomposer with its checker, and the template test generator, stay separate roles. The code calls them.
- **The agent chooses:**
  - direct encoding or decomposition;
  - which subtasks to implement;
  - which templates the final encoding applies, and which rules it writes itself.
- **Keep fixing or decompose** is a vote of N answers of the agent. After 5 failed attempts the code decomposes anyway.
- **The code decides:**
  - when a step fixes, retries or moves on;
  - which subtask is blamed when a run is too large or too slow (statistics). In the other cases the agent names it;
  - which encoding a failed round keeps;
  - which state a step that writes code is in, and so which procedure its task holds (section 10).
- **The goal** is to make the model follow implementation procedures for a language that is rare in its training. The procedures are the skills (section 3).

---

## 1. The problem folder

- **The state is only in files.** Every step is a new conversation. It starts from the list of the folder's files and its task.
- **At the start the folder holds:**
  - `problem.md`;
  - the instances the agent sees, each with what it must give. In the benchmarks these are the example plus the smallest and the largest instance. The others are hidden and used only for scoring.
- **Every artifact is saved:**
  - subtasks;
  - templates;
  - encodings;
  - runs;
  - failures;
  - votes;
  - conversations.

---

## 2. Flow

### 2.1 Analysis
The agent reads the problem and the instances. It answers with JSON: **A**, the direct encoding, or **B**, the decomposition.

### 2.2 A: direct encoding
1. The agent searches the library for the **k templates** it needs, applies them and writes the rest. The encoding runs on the instances.
2. **If the results are wrong**, a vote (section 4) decides: fix again (back to 1), or decompose (B).
3. **Searches are not repeated.** Suppose earlier attempts searched and no encoding applied any template. The next task then lists the keywords already searched and says not to search them again.

### 2.3 Attempts, errors, failures
- **An attempt** is an encoding that runs with wrong results.
  - It is written to the list of failures as `F<n>: strategy -> what went wrong`.
  - Every new attempt gets that list and the number of attempts done.
- **clingo errors are not attempts:** they are fixed, at most 3 in a row.
- **An answer without code** gets its own task again, with another seed. It is not fixed like an error.
- **Errors are reported on what the agent wrote:**
  - **clingo positions** become the encoding's own lines, or "in the rules of template X (applied at line N)". The fix can stop applying that template, or copy its rules into the encoding, changed.
  - **dumbo-asp errors are rephrased:** a call without its final full stop, or a template that holds another one.
- **Run reports:**
  - per instance, the encoding's rules that make the most ground rules, found with the AST;
  - per instance, the rules of the templates that make the most ground rules, with their line in the template, indexed from the template itself; a template's constraint that makes the program UNSAT, with its line there (2026-12-10);
  - when a program is UNSAT on an instance that has an answer set, the constraints without which it has one. They are found by removing them one at a time, on the smallest such instance.
- **Blame after a decomposition:**
  - A final encoding that runs with wrong results is put on one subtask. If the run is too large or too slow, it is the subtask whose rules make at least half of the ground rules. Otherwise the agent names it.
  - A final encoding with clingo errors blames no one: it is written again.
  - **The blamed subtask** is implemented again from its last code. It gets the final encoding, the call of its template, why it was blamed, and the run. Its tests pass, so it writes a test for the case they miss, which is added to its tests, and then fixes the code.

### 2.4 B: decomposition
1. **v1's decomposer and its checker** write the subtasks.
   - **A subtask never defines what it reads.** A state that changes over steps is read as `state/3` and its next value is defined as `next/3`. The final encoding connects them.
   - **A subtask is never smaller than a tested template is worth:** a single rule or constraint is merged into another subtask.
2. **The agent chooses the subtasks worth implementing.**
   - Each one costs its tests and at least one implementation.
   - The rest goes into the final encoding.
3. **Every implemented subtask is tested and becomes a template.**
   - Its tests come from its library template, when it applies exactly one that has tests. Otherwise the **template test generator** writes them (v1's `template_designer`, renamed).
   - Failing tests count as attempts of that subtask.
   - Time and ground rules are measured.
4. **A test can be disputed.** The agent names it in the `wrong_test` field of its answer and says why. The test generator checks it again, with reasoning, and either fixes it or keeps it and explains. A dispute is still an attempt. Tests of library templates cannot be disputed.

### 2.5 Final encoding
- The agent chooses which templates to apply (all of them or some) and writes the rest. The failed direct encoding, if any, is in the folder.
- **Only the templates that exist are named.** A subtask whose template could not be written is dropped from the list.
- **No adapters.** Adapting a template is done in the encoding.
- **After 5 failed final encodings**, the round keeps the last encoding that runs. It keeps the very last one only if none runs.

---

## 3. Tools

| tool | use |
|---|---|
| `ls`, `grep` | list and search the folder |
| `cat` | read a whole file (past 20,000 characters it is cut: the rest is read with `grep`) |
| `echo` | write a file |
| `clingo` | run an encoding on the instances, its templates expanded (dumbo-asp) |
| `time` | measure runs, to compare versions |
| template search | the k closest templates of the library, ending with how to adapt one (rename predicates, add conversion rules) |
| `think` | reason on a question and return the conclusions |
| `read_skill` | read a skill |

- **The model gives only the content** (a path, a text). The framework builds the command.
- **Templates are shown without their wrapping** (`__template__ … __end__`), which the framework adds.
- **Repeated calls are not run again.** A call identical to an earlier one in the step, with no file written since, is answered "same as above".
- **`clingo.md`**, the syntax guide, is in the system prompt.
- **Reasoning:**
  - The agent's turns do not reason. It calls `think` when it needs to.
  - `think` is one call with reasoning on and no tools. It gets the conversation and the question. It returns its conclusions, and the end of the reasoning if the answer is empty.
  - The reasoning is saved for the UI and is never sent again.
  - These calls reason as `THINK` says: the decomposer, the checker and the test generator. The votes do not reason (`think: false`): with reasoning, two of three votes of gemma4 were cut at 8192 tokens and the empty votes chose the decomposition.
  - Why: with reasoning on every turn, the steps often ended with an empty answer.
- **Skills** are general procedures (kinds of work, never kinds of problem):
  - Each one is a file. The system prompt lists their names and one-line descriptions, and `read_skill` returns a whole one.
  - The task of each state holds the whole procedure of its skills (section 10).

- **The agent's tool calls are JSON messages, not the server's tool calls.**
  - Each turn of the agent is sent without tools and with a JSON schema the server enforces as a grammar. The schema is one object per tool, `{"tool": <its name>, <its arguments>}`, plus the answer, `{"tool": "answer", <the fields of the task>}`.
  - The code reads the object and runs the tool. The result comes back in a user message, `Result of <tool>:` and the text.
  - The system prompt lists the tools and their arguments as text.
  - After `TOOL_CALLS` calls, the schema allows only the answer.
  - A message that is not one JSON object (cut by the timeout) runs nothing. The model is told so, and the turn counts.
  - Why: Ollama parsed the tool calls itself. A call that never closed came back empty after up to 70,000 tokens (qwen3.8, gemma4), as a 500 `XML syntax error` (qwen3.8), or as `error parsing tool call` (gpt-oss).
- **A tool call the server cannot read** (Ollama: `error parsing tool call` for gpt-oss's JSON, a 500 with `XML syntax error` for qwen's XML) is never sent again as it is. This holds for the roles that still use the server's tool calls (the decomposer's `search_templates`).
  - **Small faults are repaired, at most 3 times:** control characters, text after the object, a stray `]`, `}` or `,`. The call runs if its arguments fit exactly one tool.
  - **Otherwise the model is told** that nothing ran and why, and calls again.

---

## 4. Vote

The question "keep fixing?" is asked **N** times (CLI, default 3) with the schema `{"continue_fixing": bool}`. The majority wins.

---

## 5. Workers

A JSON file lists the endpoints and a `strategy`:
- **`multi-problem`**: one problem per worker at the same time;
- **`subtasks`**: the subtasks of a decomposed problem are spread over the workers.

```json
{"strategy": "multi-problem", "workers": [{"url": "laia-1", "token": "..."}, {"url": "laia-3:0"}, {"url": "laia-3:1"}]}
```

---

## 6. UI

- The graph view of the run.
- A bar with the benchmarks and past runs.
- Live: the problem running and the history of actions.
- A terminal under the graph (until 2026-12-11; now the commands are given from a console in the terminal, `chat.py`, in two panes: the commands and the folders on the left, what the agent does on the right; the page only shows):

| command | what it does |
|---|---|
| `solve` | a whole round, up to a final encoding (possibly wrong) |
| `decompose` | only the decomposition of `problem.md` |
| `code` | the final encoding, from the decomposition if there is one, else from `problem.md` |
| `run --encoding-n=K` | run encoding K (default the last one) |
| `add-test` *(future)* | add tests to an encoding or a subtask |

---

## 7. v1 → v2

| v1 | v2 |
|---|---|
| writers and composer | one agent with tools |
| always decomposes | the agent chooses direct or decomposition |
| the composer assembles all the templates | the agent chooses the templates and writes the rest |
| adapters between templates | no adapters |
| decomposer + checker, `template_designer` | the same roles, called by the code (`template_test_generator`) |

---

## 8. Decided and open

**Decided:**
- at most 3 clingo fixes in a row;
- the vote is a majority;
- after 5 attempts the agent decomposes anyway;
- time and ground rules are measured per subtask and per program, and there is one version per subtask;
- the agent sees the example and 2 instances.

**Tried and dropped:** a grammar of clingo's statements on the `code` of a fix of syntax errors (2026-12-09). On the encodings of the benchmarks it accepted every valid statement and rejected 80 of the 91 encodings with syntax errors, but Ollama could not load it: its JSON-schema patterns become a grammar only up to about 10,000 characters for a group under `?` or `*`, and the smallest pattern that follows clingo's terms was 24,000.

**Open:** the host and port of each laia-3 GPU in the worker file.

---

## 9. Work organization

- tigerASP is a git repo: v1 is on branch `v1`, v2 on `main`.
- Follow this specification and nothing more. Extra ideas are proposed, not implemented.

---

## 10. The state machine (implemented 2026-12-07)

### Why
- Inside a step the model was free, and what it did depended on the model. On ball_sort, qwen3.5:122b read the skill its task named, and gpt-oss:120b did not.
- Every model made the same few kinds of mistakes.
- So the **code** chooses the state of every step that writes code, and the task holds that state's procedure in full.

### States
```
ANALYZE  navigate the folder (ls, cat, grep, clingo, think); answer with fixed sections
         (Input, Output, Choices, Derived, Conditions, Plan), checked (asked once more if some lack), saved in notes/
   ▼     same conversation
WRITE    procedure write-encoding (apply-templates in the final encoding)
   ▼     run
   ├─ clingo error   → FIX     (fix-clingo-errors; apply-templates for a template call)  → run   not an attempt
   ├─ wrong results  → DEBUG   (debug-wrong-results)                                      → run   an attempt
   ├─ too large/slow → GROUND  (reduce-grounding)                                         → run   an attempt
   └─ right          → DONE
```
- FIX, DEBUG and GROUND each start a new conversation from the folder: the code, its run and `notes/`.
- WRITE alone, from `notes/`, when the last encoding did not run or had no code.
- A subtask: ANALYZE then WRITE; FIX for its check; DEBUG for failing tests (GROUND when a test is too slow).
- A blamed subtask starts in DEBUG, or in GROUND when the final run is too large or too slow.
- Every state that writes code ends with the answer of the schema of its turns (`"tool": "answer"`): `strategy` and `code`, and for a subtask `wrong_test` and (blamed) `tests`. At the limit of tool calls, the last turn allows only the answer.
- Every transition is an event, and the page shows the current state.
- It applies wherever code is written: the direct encoding, each subtask and the final encoding.
- **Unchanged:** the analysis A/B, the attempts, the vote, the decomposition and its tests, the blame, the encoding kept, the tools.

### Distance from the initial idea
- **The agent keeps all its choices:**
  - A or B;
  - the votes;
  - the subtasks;
  - the templates;
  - its analysis and its code.
- **What moves to the code is how a step works.** The order analyze → write → fix/debug/ground is fixed, and the code chooses the procedure from the run.
- It is one more step from a free agent toward a guided pipeline.

### Added to the initial idea so far (from the runs)
| added | why |
|---|---|
| `think` as a tool | with reasoning on every turn, steps ended empty |
| encoding kept after 5 final attempts | the last one could be one that does not run |
| templates without wrapping; only existing templates | the model copied the wrapping and applied a missing template |
| a subtask never defines what it reads | a subtask that no code could implement |
| disputed tests; the blamed subtask gets its run and writes a test | wrong tests; a subtask implemented again blind |
| no blame after clingo errors; the decisions reason | blame on an encoding that did not run; the models decided differently |
| errors on the encoding's lines; dumbo-asp errors rephrased | the model could not fix what it could not read |
| no repeated empty searches | the same searches at every attempt |
| unreadable tool calls repaired or asked again | gpt-oss crashed a problem on a stray `]` |
| skills named in the task | the same mistakes in every model |
| the state machine: analysis in sections, procedures in full in the task | gpt-oss did not read the skills its task named |
| the code answer asked in JSON under a schema (a grammar) | answers empty after up to 70,000 tokens the server never sent, or without code (qwen3.8, gemma4, qwen3-coder) |
| `cat` gives a whole file; no more blocks (`next_block`) | in 89 of 308 cut files the agent read only the first block, most often of its own notes |
| tool calls as JSON messages under a schema, not the server's tool calls | empty answers, XML 500s and timeouts from Ollama's parser of tool calls (qwen3.8, gemma4) |

---

## 11. v3: one loop with next_step (2026-12-09, branch v3)

### Why
- The system had grown more complex than v1, which it was meant to simplify. Most of the growth was spent working around Ollama's own tool calls, which the JSON schema made useless.
- v3 writes the same steps as one loop in one file. Everything configurable is an environment variable.

### The file of the loop
1. **Imports.**
2. **The classes of the tool calls.** One per tool, plus the answer. Each has `tool`, `next_step` and its arguments, and its JSON schema is one option of the schema of every turn.
3. **decide.** What the model does in a step: its task and its procedure.
4. **The execution of a tool call.**
5. **The loop and main.**

The decomposition is a second file. The run on the instances, the events of the page and the workers moved to `support/`. Version 4 removed the baseline (agentic-asp-solver in the benchmark), and the code of v1 the agent no longer used: the writers' conversations (WRITER_THINK) and the tools of mcp-solver-asp (MCP_SOLVER_COMMAND, MCP_SOLVER_ARGS).

### next_step: the model proposes, the code corrects
- Every message says the step after it: ANALYZE, PLAN, WRITE, FIX, DEBUG, GROUND or DONE.
- A tool call with another step moves the conversation to it. DONE does not move.
- ANALYZE: commands only, without `think`, next_step ANALYZE or PLAN; the model moves to PLAN when it wants (after `TOOL_CALLS` the code moves it). PLAN: its answer is the plan, which the code writes in `notes/<where>.md`.
- ANALYZE runs once; from the message that asks the plan, `PLANS` (3) plans go on, each in its own conversation with seed + 0, 1, 2; each plan after the first is given the plan before it and asked for a different one (the seed alone gave the same plan under the JSON grammar). With more than one plan, a vote (`best`, N answers, the number of the plan; most votes, the first on a tie) chooses the one written.
- After the plan of the direct encoding, a vote (`write_directly`, N answers, majority) chooses WRITE or DECOMPOSE. Subtasks choose among their plans but have no vote on WRITE or DECOMPOSE.
- After the plan, never back to ANALYZE: the schema of each turn has only the steps that can follow (ANALYZE: ANALYZE, PLAN; PLAN: PLAN; after: WRITE, FIX, DONE, plus DEBUG and GROUND once the code has a failed attempt or the step is one of them).
- Every text field of the schema has `maxLength` `MAX_CHARS` (2048, characters taken as tokens): the grammar closes the string, so a message never runs on to the timeout.
- Every LLM call has at most `MAX_TOKENS` (8192) tokens, reasoning included. A `think` cut by it returns the end of its reasoning and says it was cut (gemma4 repeated one block for 48k tokens to the timeout; qwen3.8 reasoned 92k characters in circles).
- A clingo error already made in an earlier encoding of the phase, in the same rule, is shown as repeated in the fix, with the rule (qwen3.8 wrote the same unsafe rule in 10 of 18 final encodings).
- The UNSAT report traces what a violated constraint lacks (2026-12-11): in the program without it, the values of its variables in one answer set, and for each negated atom whether some answer set derives it (brave consequences), the atoms of its predicate and what the rules defining it read. In v3p robeep's goal constraint needed `parity(8,1,2,1)`, whose rules read a `beeped/3` never derived; the report had named only the constraint. Same day: a subtask's description gives its values as the instance gives them (first index, constants) and the test generator uses them: water_sort's templates numbered positions from 0, the instance from 1.
- The decomposer wires the subtasks again, as in v1 (2026-12-10, later the same day): `rename` and `adapters` for each subtask, `reuse` for a pattern written once. The code checks the wiring before any code is written (every in renamed and given by the instance, a subtask or an adapter; one arity per predicate; adapters that run; every output defined) and an answer with issues is asked again. The framework puts the wiring at the head of every final encoding, which writes only the rest; its own rules may not define again what the wiring defines (refused as an error: crazy_frog's final encoding wrote the whole solution again beside the template). A wiring with issues after `DECOMPOSER_RETRIES` (3) is not fixed: the encoding applies those subtasks itself. In v3n robeep's final encoding passed `pos/3` to a template of `pos/2` and never connected its `next_pos`: 0/10, where v3m and v1 (wired by the decomposer) had 10/10. Before it, the same day: the final encoding adapts its input to each template, whose code never changes (2026-12-10). The task lists each template's in and visible predicates with arity and form (`state/3 as state(C,P,V)`); rules before the call give the template its input in that form, rules after it bring the visible back; a step goes into a tuple (`s1_in((T,X),Y) :- p(T,X,Y).`). In v3m ball_sort and water_sort passed `state/4` to templates of `state/3`, whose rules never fired.
- The page shows the heat of every encoding: how many times each part (the rules of the same predicates) changed in the encodings of its phase before it, compared through the AST with the variables renamed (2026-12-10).
- Statistics in the benchmark (2026-12-10): every LLM call, tool and run of code is recorded with its piece of code and step (`usage.jsonl` per run). `summary.md` gives tokens read and generated, the largest prompt against the context window, the seconds per step, direct or decomposed, and the subtasks done again (v3l was stopped for its cost, and the summary had one total per run).
- Every conversation on the code has its own seed: the seed + the number of the earlier encodings of the phase (for a subtask, of its earlier conversations), so each fix is sampled anew.
- The answer ends the conversation, and the run of its code decides the next step:
  - does not run: FIX (without code: WRITE), not an attempt, `ERROR_FIXES` in a row;
  - right: DONE;
  - wrong: an attempt, then DEBUG or GROUND;
  - after a wrong direct encoding, the vote chooses between fixing it and DECOMPOSE, as in v2; after `DIRECT_ATTEMPTS` (3), DECOMPOSE (v3m: with 5, the vote said continue every time in 4 runs, 3.5 h of GPU before decomposing).
- The analysis A/B is the vote on the plan.
- The choice of the subtasks and the blame are answers of the loop.

### The history and the plan
- In ANALYZE the history fills with what the model reads.
- The plan is the answer of PLAN, written in `notes/<where>.md`. After it, the history is reset to the task and the plan.
- The plan stays until the end of the writing step, and in every later step on that code.
- No way back to ANALYZE after the plan (gemma4, going back, rewrote the plan of S1 every few minutes and never wrote its code). Only a new plan (other than the last one) resets the history, and only a reset starts the count of the tool calls again: gemma4 rewrote the same plan and moved back and forth 2,200 times.
- The failures stay in the task until the new plan.
- The decomposer gets the direct plan and its failures. After the decomposition, the decomposition is the plan: the choice of the subtasks gets it, and the final encoding has it as its plan, so it starts in WRITE.

### The procedures are in the steps (2026-12-09)
- No skills: no list in the system prompt, no `read_skill`. Each step that writes code has its procedure (write, templates, fix, debug, ground), written in the message of the step.
- The code still chooses which: FIX by the error (templates for a template call), DEBUG and GROUND by the run (both when one instance is wrong and another too slow).

### Unchanged from v2
- The decomposer and its checker.
- The tests of a subtask (library, or the test generator) and the disputed tests.
- The vote.
- The blame by the ground rules, or by the agent.
- The kept encoding.
- The tools, `think`, and the procedures of the steps.

### Dropped
- The check of the sections of the analysis, asked again once.
- The separate JSON decision of the analysis.

## 12. v4: the loop of v3 on a state machine (2026-12-11, branch v4)

### Why
- v3 had grown towards over-engineering: nested loops with flags, three votes (best plan, write directly, continue fixing), and a round that ended with its last encoding. A run could be read only by following the loops, and the model was asked more decisions than the runs justified.
- v3p (qwen3.8:27b, 2026-12-10): the 10 problems solved directly were all 10/10 in about 3 h; the decomposed ones took about 20 h for 6/80. In v3m the vote after a wrong direct encoding said "continue" every time.

### The state machine
- `core/fsm.py`: a state has a name, an action and the states it may go to; the action returns the next state, and a move to a state not listed is an error. The machine stops in a state without an action and gives its name.
- Two tables: `MOVES`, what the model may name in a conversation (ANALYZE: ANALYZE, PLAN; PLAN: PLAN; CODE: WRITE, FIX, DONE; CODE AFTER A FAILURE: also DEBUG, GROUND); `AFTER_PLAN`, where the code goes after the plan (a state of the code, or DECOMPOSE when the plan is hard); `AFTER_RUN`, where the code goes after a run (WRITE, FIX, DEBUG, GROUND, or an end: DONE, DECOMPOSE, STOP).
- The direct encoding, the final encoding and a subtask run on the same machine. Each phase gives one function for a failed attempt: the direct encoding goes to DECOMPOSE after `DIRECT_ATTEMPTS`; the final encoding blames a subtask and goes to STOP after `MAX_ATTEMPTS`; a subtask goes to STOP after `MAX_ATTEMPTS`; the command `code` without a decomposition stops at its first wrong run.

### Simplified
- Two votes: the best of the `PLANS` plans, then the difficulty of the chosen plan (1-5, on a scale tied to its sections): from `DECOMPOSE_FROM` (4) the problem is decomposed at once, below it is written directly first. No vote on continuing to fix it (DECOMPOSE after `DIRECT_ATTEMPTS`).
- The best encoding is kept: after every run, direct or final, the one right on the most seen instances (the newer on a tie; one that did not run counts −1). The round ends with it when no encoding is right (v3p, buttons_and_scissors: last final encoding 0 of 3, an earlier direct one 2 of 3, 0/10 on the benchmark).
- The console's `help` lists every environment variable that changes the framework, from the code: each variable is read where it is used with its meaning in a comment, those of the LLM in one table (variable, default, meaning).

### Unchanged from v3
- The decomposition: decomposer, checker, wiring, choice of the subtasks, tests, implementation, final encoding, blame. Only its loops are written on the state machine.
- The steps, their procedures, the JSON calls with next_step, the tools, the seeds.
