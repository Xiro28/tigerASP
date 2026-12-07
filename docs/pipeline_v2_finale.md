# tigerASP v2: a single agent

## In short

v2 replaces the fixed-module pipeline (decomposer → tests → writer → composer) with **a single agent**. The agent works in the folder of a problem: it reads it, decides what to do, uses tools and saves everything to files. The choices that used to be fixed in the pipeline are now made by the agent:

- write the encoding directly or decompose the problem;
- keep fixing an encoding or move on to the decomposition;
- which subtasks to implement;
- which templates to use in the final encoding.

---

## 1. The problem folder

- **State only in files.** The agent has no memory of its own from one step to the next: at every step it reads the folder again and sees what has already been done.
- **At the start the folder contains:**
  - `problem.md`, the text of the problem;
  - the instances, `*.lp`.
- **Every artifact is saved to a file**, without exception:
  - subtasks and templates;
  - encodings;
  - outcomes of the runs;
  - votes of the decisions;
  - conversations.

---

## 2. The agent's flow

### 2.1 Initial analysis

The agent reads `problem.md`, looks at the instances and chooses whether to:

- **A. write the encoding directly** (section 2.2);
- **B. decompose the problem into subtasks** (section 2.4).

### 2.2 Branch A: direct encoding

1. With the template search tool, the agent retrieves the **k templates** it needs.
2. It writes the missing code.
3. The encoding is run on the instances of the folder.
4. If the result is wrong, the agent chooses with a **vote** (section 4) between:
   - **keep fixing**, if only small changes are needed: back to step 2 with a new attempt;
   - **decompose**: move on to branch B.
5. **No search repeated for nothing.** When the earlier steps of branch A searched the library and no encoding applied any of its templates, the next attempt is not asked to search first. Its task names the keywords already searched and says not to search for them again. The prompt asked for a search at every attempt, also after the searches had found nothing that fits.

### 2.3 Attempts and the list of failures

At every new attempt the prompt contains the number of attempts done and the strategies that already failed:

```
Attempts done: 2. List of failures:
- F1: ...
- F2: ...
```

- **What counts as an attempt:** only an encoding that **runs but gives wrong results** on the instances.
- **clingo errors** (syntax, grounding) do not count as an attempt and do not enter the list: they are just fixed.
- **An answer without code** is not fixed like a clingo error: the step gets its own task again, with another seed. The fix prompt only says that the encoding has no code, so the task was lost: on sudoku the final step from the templates answered empty twice, and the fix rewrote from scratch the direct encoding that had already failed.
- **Errors said on the encoding.** clingo's errors on an encoding that applies templates point at lines of the expanded program, which the agent never sees. Each place becomes the line of the encoding's own rules, or `in the rules of template tiger/S2 (applied at line 1)`. When the error is in a template, the fix step is told so: it can stop applying that template, or read its rules and write them, changed, in the encoding in place of the call.
- **dumbo-asp errors in plain words.** A call `__apply_template__(...)` without its full stop ran on into the rest of the file, and dumbo-asp's error showed the whole file. On ball_sort with qwen3.5:122b (2026-12-07) this cost 2 encodings. Now the error names the lines of the calls without the full stop. A template that holds another template's lines (`no nesting=False` in dumbo-asp) is said as such.
- **While working on the whole program**, a failure concerns the whole encoding. The agent looks for the problematic part with clingo's statistics: grounding times and counts.
- **The AST is used without a decomposition too.** It gives every rule of the encoding with its line. The ground rules, counted by predicate, are tied back to the rules that make them. The report of every run lists, per instance, the rules of the encoding that make the most ground rules, so the agent sees which rule to change. On the direct encoding 17 of ball_sort, instance c1:
  ```
  the encoding's rules with most ground rules: content (lines 18, 32, 34, 36: content(0,B,P,X) :- ball(B,P,X).): 402531;
  constraints on top (line 51: #false :- mv(K,F,T); cnt((K-1),T,C); ...): 134536; top (lines 20, 42, 44, 46: ...): 90134; ...
  ```
- **Why a program is UNSAT.** When the program is UNSAT on an instance that must have an answer set, its constraints are removed one at a time (from the AST of the program with its templates expanded) on the smallest such instance. The report says without which constraints it has an answer set, with their line in the encoding or the template they come from. On sudoku:
  ```
  On example, its constraints removed one at a time (3 of 3): without one of these it has an answer set: line 39:
  #false :- 1 != #count { (R,C): assign(R,C,V), block_of(R,C,B) }; value(V); subgrid(K).
  ```
- **After the decomposition**, a failure must be attributed to a subtask:
  - with the AST it is known which subtask or template every rule of the encoding comes from, so the statistics can be split by subtask;
  - if that is not enough, the agent decides which subtask is failing.
  - **Only when the encoding runs.** A final encoding with clingo errors left is the encoding's fault: no subtask is blamed, and the final encoding is written again. On ball_sort (2026-12-06, encoding 7) the blame question, "runs but gives wrong results", was asked of an encoding that did not run.
  - **The blamed subtask knows why.** Its new implementation starts from its last code. It also gets the final encoding, the call that applied its template, why the failure was put on it, and the run. Its tests pass, so it must find the case they miss and write it as a test of its own, kept with its tests if usable, and then fix the code. Before this, S3 of ball_sort (2026-12-06) was implemented again with "Attempts done: 0", with no code and no reason, against tests it already passed.

### 2.4 Branch B: decomposition

1. The problem is split into sub-problems, as in the decomposer of tigerASP v1, and the decomposition is saved in `subtasks/`.
   - **A subtask never defines what it reads.** A state that changes from step to step is read with one predicate (`state/3`) and its next value defined with another (`next/3`); the final encoding connects them. The decomposer, its checker and the message of the decomposition's check say so. On ball_sort (2026-12-06) S7 read and defined `height_prev/3`, `top_prev/3` and `stack_prev/4`. The check refused it, but the message did not say how to fix it, so the decomposition was kept with S7, which no code could implement.
   - **Not smaller than worth a template.** The checker no longer asks to "reduce the subtasks further". Each subtask does one thing worth a tested template, and a single rule or constraint is merged. With gpt-oss:120b the decompositions had 8–10 subtasks.
2. Back to the agent, which reads the folder again and decides **which subtasks are worth implementing**. Each one costs its tests and at least one implementation, and its prompt says so. The rest is written in the final encoding. On ball_sort (2026-12-06) the round that implemented all 8 subtasks failed, and the one that chose S1, S3 and S4 solved 10/10.
3. Every implemented subtask produces its ASP code, which **becomes a template**.
4. **Every template is always tested** with the module that generates the tests. In v1 it is called `template_designer`: in v2 it is renamed, for example `template_test_generator`.
   - **A test can be disputed.** A test can be wrong. Its facts can contradict the description, or its answers can differ from what the description gives. The agent then writes the code the description asks for, and names the test in `<wrong_test>`, with why. The template test generator checks it again in a conversation of its own, with reasoning: it corrects the tests, or keeps them and says why. The agent reads that answer. A dispute is not a free attempt: if the tests still fail, it counts. Tests of a library template cannot be disputed. On ball_sort (2026-12-06) a test of S7 gave a bottle with red at position 1 and blue at position 2, yet red as its top ball.
5. While implementing, the agent tries to **minimize** the time and the grounding counts.

### 2.5 Final encoding

- **There is no composer any more:** the generated templates go back to the agent.
- **The agent decides which templates to use**, also in the light of the wrong encoding of branch A, if there was one. It can:
  - use all of them;
  - use only some of them and add specific rules or constraints outside the templates.
- **Only the templates that exist.** A subtask whose template could not be written leaves the list of templates to use, and the task of the final encoding names the templates there are. On ball_sort (2026-12-06) S7 had no template, yet the agent applied `tiger/S7` in 3 final encodings, each one an error.
- **What the round ends with.** After 5 failed final encodings, the agent keeps the last encoding that runs (with wrong results). It keeps the very last one only when none of those before it runs. On ball_sort (2026-12-06) the last of 22 encodings did not expand (a dumbo-asp error), while encoding 14 ran.
- **No adapters.** The code of a template lives entirely in the template; if it needs adapting, the agent does it in the encoding.

---

## 3. Tools

| tool | use |
|---|---|
| `ls` | lists the files of the folder |
| `cat` | reads a file, in blocks (see below) |
| `next_block` | the next block of the file being read |
| `grep` | searches the files |
| `echo` | creates or writes a file |
| `time` | measures the runs, to compare versions |
| clingo + dumbo-asp (from Python) | runs an encoding on the instances and expands the templates |
| template search | retrieves the k most suitable templates from the library |
| `think` | reasons on a question and returns the conclusions (see below) |
| `read_skill` | reads a skill: the procedure for one kind of work in ASP (see below) |

**Deterministic tools:** wherever possible the model provides only the content (a path, the text of a file) and the framework builds the command. This avoids syntax errors in the commands.

**Files in blocks.** `cat` gives a file in blocks, not whole, so that a long file (a large instance, a long encoding) does not fill the conversation with tokens. A block is at most 80 lines and 3,000 characters. A file that fits in one block comes whole. Otherwise `cat` gives the first block, which ends with `... (more of this file: call next_block)`, and the `next_block` tool, with no arguments, gives the next block of the same file, up to `... (the end of the file)`. No line numbers to handle: the agent calls `next_block` only if it needs more.

**Templates without their wrapping.** The framework wraps the rules of a subtask into a template (`__template__`, `__doc__`, `__end__`), so the agent never writes that wrapping. `cat` and `grep` show a template of `templates/` without it. On ball_sort (2026-12-06), when the agent implemented S5 again, it read `templates/S5.lp` and copied the wrapping. Wrapped twice, the template was refused by dumbo-asp in 7 of the 22 encodings.

**Reasoning as a tool (`think`).** The agent answers **without thinking**: it turns reasoning on itself, when needed, by calling the `think` tool with a question (for example which strategy to use, or why an encoding fails).

- The tool makes one call with thinking on. It gets the conversation up to that point plus the question, and has no tools.
- It returns the **conclusions** of the reasoning as its result. The reasoning itself does not stay in the conversation. If the answer is empty, it returns the end of the reasoning.
- The reasoning is saved in the step's conversation, on the tool's result, so it can be read in the UI. It is never sent to the LLM again.
- Why: with thinking always on, in the benchmark of 2026-12-06 almost every step of ball_sort ended with an empty answer. The model reasoned for 5–10 minutes and wrote nothing. Every empty answer became an encoding that does not run, and some counted as attempts.
- With `THINK=false` the `think` call has no reasoning either: a run without reasoning anywhere (qwen3.8:27b, 2026-12-06). With a level (`THINK=low`) it reasons at that level.
- The other calls stay as `THINK` says: decomposer, checker, template_test_generator and votes.
- **The decisions reason.** The JSON answer of the analysis, of the choice of the subtasks and of the blame is asked as `THINK` says, while the step's turns before it stay without reasoning. These choices decide the round. Taken without reasoning, they were the asymmetry between models: gpt-oss reasons anyway, and Qwen does not.
- **No tools inside `think`.** The think prompt says so: the model must end with its conclusions and the whole code, not with what it would do next. On sudoku (2026-12-06) a `think` ended with "Let me write the encoding and test." and gave no conclusions.
- **Read the last `think` first.** The tool's description tells the model to read the result of its last `think` before calling it again: it may already hold the whole solution.

**Repeated calls.** A tool call identical to an earlier one in the same step (same tool, same arguments, no file written since) is not run again. Its result says it is the same as above, and asks the agent to change the code or answer. Without reasoning, the agent repeated the same `clingo` call 5–7 times in a row on sudoku and ball_sort.

**Adapting templates.** The results of the template search end with how to apply a template whose predicates have other arguments: rename its predicates and write conversion rules around the application. On sudoku the agent left out `@dumbo/Sudoku` because it reads `clue((R,C),V)` and the problem gives `clue(R,C,V)`. Yet 3 conversion rules around the application solve all three instances.

**`clingo.md`.** The clingo syntax guide is part of the agent's system prompt, so it is in every step and every `think`.

**Skills: procedures read on demand.** The goal of v2 is to make the model follow implementation procedures in a language that is rare in its training. The procedures are skills, one file each. The system prompt holds only their list, a name and a one-line description saying when to use it, and asks the agent to read the skill before it does that kind of work, and to follow it. The `read_skill` tool gives the whole procedure. The events show which skills a step read. The idea comes from OpenClaw, which lists its skills by name and description and loads them with a tool. The first skills come from the failures of the runs of 2026-12-06 and 2026-12-07, and every example in them is checked with clingo:

| skill | when |
|---|---|
| `fix-clingo-errors` | clingo reports a syntax error or unsafe variables |
| `write-encoding` | writing the code of a problem or of a subtask: the method, for any problem |
| `apply-templates` | applying a template |
| `debug-wrong-results` | an encoding runs with wrong results |
| `reduce-grounding` | a run is too slow or grounds too much |

**General skills only.** A skill is a procedure for any problem, never for one kind of problem. The first set had `state-over-steps` and `graph-connectivity`, which were dropped for that reason. What they held is now a case of `write-encoding`: a sequence is a choice with one more argument, and reachability is recursion on atoms.

**The task names the skills.** Listed only in the system prompt, the skills were not read: on ball_sort (2026-12-07) the first encoding steps of both gpt-oss:120b and qwen3.5:122b read none. Now each task that writes code ends with "Before you write the code, read the skill(s) ... with read_skill and follow it/them". The skills are general, so the step chooses them, never the problem:
- **`write-encoding`** for the first code: the first direct encoding, and every implementation of a subtask;
- **`fix-clingo-errors`** in the fix of a clingo error, or **`apply-templates`** when the error is in a template call (dumbo-asp cannot expand it, a call without its full stop, a template that is not there); both when the error is in the rules of a template;
- **`debug-wrong-results`** after a run with wrong results, **`reduce-grounding`** after one too large or too slow (both when both happen); also for a subtask whose tests fail or that was blamed, and **`fix-clingo-errors`** after a clingo error in its code;
- **`apply-templates`** in the final encoding.

**A tool call the server cannot read.** gpt-oss writes some tool calls with broken JSON. On ball_sort (2026-12-07) the code was followed by a stray `]`: `{"code":"...\n"], "instance":"c1"}`. Ollama then answers `error parsing tool call: raw='...', err=invalid character ']' after object key:value pair`. Sending the same request again gives the same broken call. Four sends in 10 minutes crashed ball_sort, and buttons_and_scissors began the same way. Now that answer is never sent again as it is:
- **Repaired when the fault is small.** The arguments are read from the error. Control characters inside a string are accepted, text after the object is dropped, and a stray `]`, `}` or `,` is removed, at most 3 times. When the result fits exactly one tool, the call is run as if the LLM had written it right.
- **Otherwise the LLM is told.** The step continues from its conversation with "Your last tool call could not be read, so nothing ran: its arguments are not valid JSON (<the server's reason>). Call the tool again with complete, valid JSON arguments ..., or answer now." This is OpenClaw's way. The turn counts among the step's tool turns.

---

## 4. Decision by vote (jev-like)

- **Question with a structured answer:** the decision is asked with a JSON schema that holds a single boolean:
  ```json
  {"continue_fixing": true}
  ```
- **Probability:** the question is asked **N** times, and the probability of "continue" is the fraction of `true` answers.
- **N** is a global variable, settable from the CLI. Default: **3**.

---

## 5. Worker configuration (GPUs)

A JSON file says which endpoints to use and how to spread the work:

```json
{
  "strategy": "multi-problem",
  "workers": [
    {"url": "laia-1", "token": "..."},
    {"url": "laia-3:0"},
    {"url": "laia-3:1"},
    {"url": "laia-3:2"}
  ]
}
```

`strategy` has two possible values:

- **`multi-problem`**: solves several problems at the same time, as many as there are workers;
- **`subtasks`**: matters only when a problem is decomposed, and spreads the generation of the subtasks' templates over the workers.

---

## 6. UI

- **The current graph view stays.**
- **An option bar shows the benchmarks and the graphs of previous runs.**
- It shows live which problem is running, and the history of the commands and actions done.
- **Under the graph there is a terminal** with these commands:

| command | what it does |
|---|---|
| `solve` | a full round of the agent, up to a final encoding (possibly wrong) |
| `decompose` | only the decomposition of the problem described in `problem.md` |
| `code` | generates the final encoding, from the decomposition if there is one, otherwise from `problem.md` |
| `run --encoding-n=K` | runs the instances on encoding number K (1..n); the last one by default |
| `add-test` *(future)* | adds tests to an encoding or to a subtask |

---

## 7. What changes from v1

| v1 | v2 |
|---|---|
| separate modules (decomposer, writer, composer, validate) | a single agent with tools |
| always decomposes | the agent chooses: direct encoding or decomposition |
| the composer assembles the templates | the agent chooses which templates to use and writes the rest |
| adapters between templates | no adapters: the agent does the adapting |
| `template_designer` | the same module, renamed (e.g. `template_test_generator`) |

---

## 8. Open points

These points are not decided in the original text. Next to each one is the proposal, which applies unless something else is decided.

1. **Cap on clingo errors.** They do not count as attempts, but without a limit the agent can loop forever. *Proposal:* at most 3 syntax fixes in a row.
2. **Threshold of the vote.** *Proposal:* keep fixing if the majority votes `true` (≥ 2 out of 3).
3. **Maximum number of fixing attempts.** *Proposal:* after 5 attempts, move on to decomposing anyway.
4. **How time and grounding are minimized.** *Proposal:* the agent sees the numbers measured for every subtask and for the program, and uses them to optimize. Multiple versions of the same subtask are no longer generated.
5. **Instances visible to the agent.** In the benchmarks the instances are in `instances/` and `checker.py` checks them. To be decided: does the agent see all of them, or only one test instance, as in v1?
6. **Worker URLs.** For laia-1 the native Ollama API is used. For `laia-3:0/1/2` the real host and port of each GPU are needed.

---

## 9. Work organization

- Create a git repo for tigerASP.
- Save the current state (v1) in the branch `ap1`.
- Develop v2 on `main`, starting from `ap1`.
- Follow this specification without adding anything else. Extra considerations are to be reported at the end of the implementation, or immediately if something does not add up.

---

## 10. Proposal: a state machine (2026-12-07, not implemented)

**Status:** a proposal, written down to judge it against the initial idea before any code. Nothing in this section is implemented.

### 10.1 Why

Today a step is "a task plus the model, free with its tools, until it answers". What the model does inside a step depends on the model:
- on ball_sort (2026-12-07) qwen3.5:122b read the procedure the task named, and gpt-oss:120b wrote two encodings without reading it;
- in the runs of 2026-12-06 and 2026-12-07 the same kinds of mistakes came back in every model: clingo errors of the same few kinds, wrong results, grounding too large.

The goal of v2 is to make the model follow implementation procedures for a language that is rare in its training. The proposal is to let the **code** decide which state a step is in, and what the model does there. The model stays free only where it must understand and structure.

### 10.2 The states

```
 ANALYZE  the model navigates the folder (ls, cat, grep, clingo on the instances, think), understands the problem
          and structures how to proceed. It answers with its analysis in fixed sections (Input, Output, Choices,
          Derived, Conditions, Plan); the code checks the sections and saves it in notes/.
    ▼     same conversation: the code sends the next state as a message
 WRITE    the procedure of the state is in the task (write-encoding; apply-templates for the final encoding);
          the model writes the code following its analysis.
    ▼     the code runs it on the instances
    ├─ clingo error   → FIX     (procedure fix-clingo-errors in the task)    → run    not an attempt, as today
    ├─ wrong results  → DEBUG   (procedure debug-wrong-results in the task)  → run    an attempt, as today
    ├─ too slow/large → GROUND  (procedure reduce-grounding in the task)     → run    an attempt, as today
    └─ right          → DONE
```

- **ANALYZE and WRITE** share one conversation, so the model does not lose what it read. **FIX, DEBUG and GROUND** each start a new conversation from the folder: the encoding, its run and the analysis in `notes/`.
- **The procedure is in the task**, not only named: it no longer depends on whether the model reads it.
- **Every transition is an event**, and the page shows the current state and the transitions live, so the machine can be studied while it runs.
- **Where:** everywhere a step writes code: the direct encoding (2.2), each subtask (2.4) and the final encoding (2.5).

### 10.3 What does not change

- The analysis that chooses A or B (2.1).
- The attempts and the list of failures (2.3).
- The vote between fixing and decomposing (section 4).
- The decomposition, the choice of the subtasks and their tests (2.4).
- The blame of a subtask (2.3).
- After 5 final attempts, the encoding kept (2.5).
- The tools (section 3) and the folder as the only memory (section 1).

### 10.4 Distance from the initial idea

The initial idea (section "In short") is **one agent** that decides by itself:
- direct encoding or decomposition;
- fixing or decomposing;
- which subtasks;
- which templates.

The state machine keeps these four decisions with the agent. It does take from the agent **how it works inside a step**: the order understand → plan → write → fix/debug/ground becomes fixed, and the code decides it from the runs.

**What stays the agent's:** reading, thinking and planning (ANALYZE), the code, and the decisions above.
**What moves to the code:** when to analyze, which procedure to follow, and when a step moves from writing to fixing, debugging or shrinking the grounding.

This is a step toward a guided pipeline, the opposite direction of v1's fixed modules, and it is to be judged against the single agent.

### 10.5 What was added to the initial idea so far (2026-12-06 and 2026-12-07)

Taken from the runs, each one already in the sections above:

| added | why |
|---|---|
| `think` as a tool (section 3) | with reasoning on every turn the steps ended empty |
| kept encoding after 5 final attempts (2.5) | the last one could be one that does not run |
| templates shown without their wrapper; only the templates that exist (2.5, 3) | the model copied the wrapper; it applied a template that did not exist |
| a subtask never defines what it reads (2.4) | S7 of ball_sort could not be implemented |
| tests can be disputed; the blamed subtask gets its run and writes a test (2.3, 2.4) | wrong tests; a subtask implemented again blind |
| no blame after a clingo error; the decisions reason (2.3, 3) | blame asked on an encoding that did not run; gpt-oss and Qwen decided differently |
| errors said on the encoding's lines and the template; dumbo-asp errors in plain words (2.3) | the model could not fix what it could not read |
| no repeated empty searches (2.2) | the same searches at every attempt |
| a tool call the server cannot read is repaired or asked again (3) | gpt-oss crashed ball_sort on a stray `]` |
| skills: general procedures, named in the task (3) | the same kinds of mistakes in every model |
