# tigerASP v4: how the agent is implemented

This document follows one command of the agent from the problem text to a scored encoding, step by step. For each step it shows what the LLM receives, the exact form of its answer, and what the code derives, saves and checks. The excerpts come from real runs of `qwen3.8:27b` on 6 December 2026, unless dated otherwise.

Version 1 was a fixed pipeline of modules: decomposer, writers, composer. In version 2 one agent does every step, and the modules it keeps are the decomposer with its checker and the test generator. Version 3 (9 December 2026) keeps the steps of version 2 and writes them as one loop: every message of the model is a JSON call with the step it wants next (§3, "The loop and next_step"). Version 4 (11 December 2026) runs the same steps on a state machine whose moves are written as tables (§3, "The state machine of the code"), and makes the flow simpler: after the plan of the whole problem a vote estimates its difficulty, and a hard problem is decomposed at once (§3, "The difficulty of the plan"); there is no vote on continuing the direct encoding (the code decomposes after `DIRECT_ATTEMPTS` wrong direct encodings, §5); and the round ends with the best encoding, the one right on the most instances (§8).

---

## 1. Principles

- **One agent, one folder.** An LLM with tools works in the folder of one problem. The folder is its only state: every step starts a **new conversation** whose first user message is the list of the folder's files (with sizes) followed by the task of the step. Nothing is carried from one step to the next except files.
- **Deterministic tools.** The model gives only contents: a path, a file's text, keywords, code. The code runs the commands, so there is no command line to get wrong.
- **Failures are counted, errors are not.** A clingo error (syntax, unsafe variable, a grounding that never ends) is fixed at once and is not an attempt. An encoding that runs and gives wrong results is an attempt, and every later task is told the list of attempts.
- **Decisions are structured.** Every choice is a JSON object constrained by a schema, never parsed from prose: the best of the plans is a vote, and which subtasks and which subtask failed are answers of the loop.
- **The decomposer wires, the code checks.** As in version 1, the decomposer writes with each subtask its wiring: the renaming of its in and visible onto the problem's predicates and the adapters that give its in from the instance. The code checks that the wiring connects before any code is written, and the framework puts it at the head of every final encoding. There is no composer: the final encoding writes only the rest.

---

## 2. The folder

The folder holds the inputs, which the agent can never write, and the artifacts, which only the framework writes:

| artifact | form |
|---|---|
| problem text, instances, expected outputs | the input; an expected output is `UNSAT` or the atoms of the solution; in a benchmark folder the contest's checker judges instead |
| encodings | numbered from 1, each with its step, phase (`direct`, `final`), state (§3), strategy, conversation, templates applied |
| runs | per encoding and instance: outcome, errors, seconds of grounding and of solving, ground rules, ground rules by origin |
| failures | `[{"id": "F1", "phase": "direct", "encoding": 1, "subtask": null, "text": "encoding 1, <strategy> -> <what went wrong>"}]` |
| votes | `{"field": "best", "answers": [2, 2, 1], "counts": {"1": 1, "2": 2, "3": 0}, "decision": 2, "after": "plans", "where": "direct", "plans": [...]}` |
| subtasks | one record per subtask, the decomposition (output predicates, review outcomes) and the chosen ids |
| templates | per implemented subtask: the template text, its tests, their results and measurements |
| conversations, history | every conversation in order, and every command and action; the agent does not see them |

The agent can write files of its own, such as notes or test facts, with the `echo` tool. Its analysis of each piece of code (§3, ANALYZE) is saved among its notes. A write to an input or to an artifact is refused with the reason. In the first real run the agent wrote its encoding into the encodings folder during the analysis, which shifted the numbering; since then the encodings are saved only from its answers.

---

## 3. The conversation of a step

**Messages.** The system prompt describes the tools and how to apply templates. The clingo reminder is, since 2026-12-16, only in the message of WRITE (before, in every system prompt, votes included: 5,350 of its 10,000 characters); with the shared history it leaves with the instructions of WRITE once the step ends, and FIX gets the rules an error breaks. The reminder says that `,` and `;` both separate the literals of a body (the expanded templates are written with `;`): on 2026-12-09 (v3k, ball_sort) gemma4:31b read the template of S3, whose tests passed, and concluded it was "fundamentally broken because it uses semicolons (`;`) instead of commas". The user message is:

```
The files of the problem folder (your memory), as they are now:
instances/: the instances, <name>.lp (facts), and <name>.expected, what an instance must give (UNSAT when it has no answer set), when it is known
  instances/example.lp (69 bytes)
  instances/i2_size5.lp (114 bytes)
  instances/u1_size2.expected (5 bytes)
  instances/u1_size2.lp (9 bytes)
problem.md (722 bytes): the problem

This step writes the encoding of the problem of problem.md.
...
This is the step ANALYZE: do not write the code yet. ...
```

**The loop and next_step.** Every message of the model, a tool call or the answer, holds `next_step`: one of `ANALYZE`, `PLAN`, `WRITE`, `FIX`, `DEBUG`, `GROUND`, `DONE`, the step that follows it. This is gemma4:31b on laia-3, 2026-12-09, at the first turn of ANALYZE:

```
{"tool": "cat", "next_step": "ANALYZE", "path": "problem.md"}
```

The model proposes the step and the code corrects it:

- **A tool call** whose `next_step` is another step of work moves the conversation to that step. The next message is the task of the new step, with its procedure. The schema of each turn allows only the steps that can follow:

  | step | messages | `next_step` |
  |---|---|---|
  | `ANALYZE` | commands only (no answer, no `think`) | `ANALYZE`, `PLAN` |
  | `PLAN` | commands, or the answer with the plan | `PLAN` |
  | `WRITE`, `FIX` (no failed attempt yet) | commands, or the answer with the code | `WRITE`, `FIX`, `DONE` |
  | `WRITE`, `FIX` (after a failed attempt), `DEBUG`, `GROUND` | commands, or the answer with the code | `WRITE`, `FIX`, `DEBUG`, `GROUND`, `DONE` |

  The model stays in `ANALYZE` as long as it names it and moves to `PLAN` when it says so; after `TOOL_CALLS` (12) commands the code moves it. After the plan it never goes back to `ANALYZE` (the code ignores such a move too). In `ANALYZE` the tool `think` is not in the schema, and its message says so ("think is not available in this step: reason in PLAN"). Why: in the runs of 2026-12-09 without cache (v3h, ball_sort), both models still called `think` in ANALYZE and worked out the whole encoding there, cut at 8192 tokens (gemma4:31b once in 4 minutes, qwen3.8:27b twice), before any plan. `DONE` on a tool call does not move: only a right run is done. `DEBUG` and `GROUND` are offered only once the code has a failed attempt (or the step is one of them): before, there is nothing wrong to debug. Why: on 2026-12-09 (v3g, ball_sort) gemma4:31b moved WRITE → DEBUG → WRITE → DEBUG for minutes without writing an encoding. `DECOMPOSE` is never the model's move: the code chooses it (§5).
- **The answer** ends the conversation. Its code is saved and run, and the run decides the step that follows, whatever `next_step` says: a code that does not run goes to `FIX` (an answer without code to `WRITE`, with another seed); a right one to `DONE`; a wrong one is an attempt, and goes to `DEBUG`, or to `GROUND` when an instance is too large or too slow. After `DIRECT_ATTEMPTS` (3) wrong encodings of the whole problem it moves to `DECOMPOSE` (§5); after `MAX_ATTEMPTS` (5) wrong final encodings, or one wrong run of the command `code` without a decomposition, to `STOP`.

**The state machine of the code.** The moves above are two tables, and a small state machine runs them: each state has an action and the states it may go to, and a move to any other state is an error, not a silent change. The model's moves inside a conversation:

| state | the model may name |
|---|---|
| `ANALYZE` | `ANALYZE`, `PLAN` |
| `PLAN` | `PLAN` |
| `CODE` (`WRITE`, `FIX`, no failed attempt yet) | `WRITE`, `FIX`, `DONE` |
| `CODE AFTER A FAILURE` | `WRITE`, `FIX`, `DEBUG`, `GROUND`, `DONE` |

The code's moves after a run, for the direct encoding and the final encoding alike: from `PLAN` to a state of the code, or to `DECOMPOSE` when the plan of the whole problem is hard (`AFTER_PLAN`); from `WRITE`, `FIX`, `DEBUG` or `GROUND` to one of them again, or to an end: `DONE` (right), `DECOMPOSE` (the direct encoding after `DIRECT_ATTEMPTS` attempts) or `STOP` (the attempts are over). What happens at a failed attempt is the only part that differs, and each phase gives it as one function of the encoding and its run. A subtask runs on the same machine, with its tests in place of the instances and `STOP` after `MAX_ATTEMPTS`. Why: in version 3 these moves were nested loops with flags and three votes (write directly, continue fixing, best plan), and a run could be read only by following the loops.

Each step is an event; a move made by the model reads `direct: PLAN (the model moved)`.

**The history and the plan.** ANALYZE and PLAN are one conversation. In ANALYZE the history fills with what the model reads, and in PLAN it is still there. The answer of PLAN is the plan, `{"tool": "answer", "next_step": "PLAN", "plan": "## Input\n..."}`.

**Several plans from one analysis.** ANALYZE runs once. Its conversation stops at the message that asks the plan, and from there `PLANS` (3) plans go on, each in a conversation of its own with seed + 0, seed + 1, seed + 2 (with temperature 0.6 the plans differ). Each plan after the first is given the plan before it (plan 2 sees plan 1, plan 3 sees plan 2) and asked for a different one:

```
A plan was already written, from the same analysis:

## Input
...

Write a different plan: another way to solve the problem (another representation of what the solution chooses or of
the state it tracks, another way to derive or to check it), not the same plan in other words.
```

Why: with the seed alone, the plans are written under the JSON grammar and come out almost the same. In the runs of 2026-12-09 two of the three plans of ball_sort were identical in every run (gemma4:31b and qwen3.8:27b, v3g to v3i), and all three in one (qwen3.8:27b, v3h). On laia-3, the same question asked with seeds 0 to 3 gave four different sentences without a schema, and the same sentence three times out of four with one.

Each one can still read or run what it needs before it answers. An answer without a plan does not count, and another seed is asked, `PLANS + ERROR_FIXES` conversations at most. The conversations are saved as `<n>_<where>_plan_1.json`, `_plan_2.json`, ...; the second and third are the events `direct: PLAN (plan 2)`, `direct: PLAN (plan 3)`.

With more than one plan, a vote chooses the best: `VOTES` (3, `--votes N`) independent answers, with short reasoning (`VOTE_THINK`, low) and without tools, ask *k* with seed + *k*, to the task (`problem.md` for the encoding of the whole problem, the task of the subtask for a subtask) and the plans, numbered `### Plan 1`, `### Plan 2`, ...; the schema is `{"best": {"type": "integer", "enum": [1, 2, 3]}}`:

```
Choose the best plan: the one that reads the input and shows the output exactly as the task says, covers every rule
of the task with its exact scope, and is the simplest to write and to check. Answer in JSON: {"best": N}, N the number
of the plan.
```

The plan with the most votes wins; on a tie, the first of them. The vote is saved with `"after": "plans"`, the counts and the plans themselves:

```
vote 1: direct, plan 2 of 3 ([2, 2, 1])
```

The code writes the chosen plan in `notes/<where>.md`. Then the history is reset: WRITE starts from the system prompt and one message with the files, the task of the step, the plan and what WRITE asks. Since 2026-12-16 the later code steps on the same piece (WRITE, FIX, DEBUG, GROUND) share one compact history: the system prompt once, then for each finished step its subject (the first with the plan; after a run, the clingo error or the report of the wrong instances) and the answer it gave (its code). The instructions of a finished step and its tool calls are left out. The step under way adds the files as they are now, its subject and what it asks. A new plan starts a new history. The first step starts with the plan:

```
Your plan (saved in notes/direct.md): follow it.
## Input
...
```

**The difficulty of the plan.** After the plan of the whole problem, a vote estimates how hard its encoding is to get right in one piece: `VOTES` (3) independent answers, with short reasoning (`VOTE_THINK`), to the problem and the chosen plan, with a system prompt of its own that has no tools (told of the tools, gpt-oss calls one, `ls`, instead of answering: the votes were `[None, None, None]`), with the schema `{"difficulty": {"type": "integer", "enum": [1, 2, 3, 4, 5]}}`. The scale is read on the sections of the plan:

```
1: one choice and a few conditions, each on its own;
2: one or two choices, values derived with simple aggregates or recursion, conditions that do not interact;
3: several choices or derived values that the conditions combine, or an optimum;
4: a state that changes over a sequence of steps (moves, actions), or several parts that must agree with each other;
5: several such parts together: a state over steps with counts, reachability or an optimum that depend on it.
A hard problem is split into subtasks, each implemented and tested alone before the final encoding; an easy one is
written directly. Answer in JSON: {"difficulty": N}, N from 1 to 5.
```

The most voted level is the difficulty (the lower on a tie). From `DECOMPOSE_FROM` (4) the state machine goes from PLAN to DECOMPOSE, and the decomposer starts from that plan with no failed attempt; below it, to WRITE. `DECOMPOSE_FROM=6` always writes directly first. `DECOMPOSE=off` never decomposes: there is no difficulty vote, and after `DIRECT_ATTEMPTS` wrong direct encodings the state machine moves to `STOP`, keeping the best encoding. The vote is saved with `"after": "plan"` and the event says the decision:

```
vote 2: difficulty 4 of 5 ([4, 4, 3]): decompose
```

Version 3 asked here `{"write_directly": bool}`, and the answer was nearly always true (v3q: [True, True, True] on ball_sort, buttons_and_scissors, centered_door and crazy_frog, which then decomposed after their direct attempts). A level on a scale tied to the plan's sections asks what the plan holds, not whether the model can do it. The `code` command and a subtask have no difficulty vote.

After the plan there is no way back to ANALYZE: the model goes on with the code. The conversations of ANALYZE and PLAN are saved apart (`<n>_direct_plan_<k>.json`, each with the analysis), so the reset loses nothing on the page.

Why: on 2026-12-09 gemma4:31b, implementing a subtask of ball_sort, ran clingo with `"next_step": "ANALYZE"` right after the reset, wrote the same plan again and moved to WRITE. The reset gave the same history as before, the cache gave the same answer, and the count started again at every move: 2,200 rounds and 8,800 turns in 90 minutes, until the run was stopped. With the reset only on a new plan, gemma4:31b went back to ANALYZE and wrote a new plan for subtask S1 every few minutes, and never wrote its code. The plan was then a file the model wrote with `echo` during ANALYZE, and the choice between WRITE and DECOMPOSE its own `next_step`; now the plan is an answer of its own step.

**The failures stay until the new plan.** The task of every step lists the failed attempts of its code (`Attempts done: 2. List of failures since your last plan:`), those after the last plan. A new plan drops the failures before it.

**The decomposition starts from the plan.** The decomposer gets the problem, the plan of the encoding written without a decomposition, and its failures:

```
The plan written before, for the encoding of the whole problem without a decomposition (notes/direct.md): start from
what it had in mind.
## Input
...
How the encodings written without a decomposition went: Attempts done: 1. List of failures: ...
```

After the decomposition, the decomposition takes the place of the plan. The choice of the subtasks gets it after its task. The final encoding has it as its plan, until the model writes one of its own, so the final encoding starts in WRITE:

```
The decomposition (subtasks/), output reach/1:
- S1: the nodes reached from the origin. reached(X) for every node X on a path from origin(O) In: link/2, origin/1. Visible: reached/1.
```

Each subtask writes its own plans in ANALYZE and PLAN, and a vote chooses the best.

**Tool turns.** Each message of the agent is one JSON object: the call of one tool, or its answer (below, "Tool calls as JSON"). The LLM calls tools until it writes the answer, for at most `TOOL_CALLS` (12) calls. Then one more turn is sent, with the message:

```
You reached the limit of tool calls: answer now, with "tool": "answer", with what you have.
```

In that turn the schema allows only the answer. A tool result is cut at 6,000 characters (`cat` excepted).

**Reasoning is a tool.** Every turn of the agent is sent with reasoning off (`think: false`). The exception is the structured answer that ends a deciding step (below), which reasons as `THINK` says. Otherwise the agent reasons only when it calls `think`:

- The call gets the conversation up to the `think` call, plus the question in a user message, with reasoning on and no tools.
- With `THINK=false` the call has no reasoning either, so a run has none anywhere (the tool stays, as one more answer to a question). With a level (`THINK=low`, `medium`, `high`) the call reasons at that level, like the other roles.
- Its answer, the conclusions, is the tool result. The reasoning is not kept. When the answer is empty, the result is the last 6,000 characters of the reasoning.
- **The limit of tokens.** Every call has `num_predict` = `MAX_TOKENS` (8192), reasoning included. A `think` cut by it has no conclusions; its result then says so and gives the end of what was reasoned: `(your reasoning was cut at 8192 tokens, before its conclusions; its end:)` followed by the last 6,000 characters. A call of the decomposer cut by it is an empty answer, asked again without reasoning (§6).

Why the limit: in the runs of 2026-12-09 (v3f, ball_sort), 95% of the calls stayed under 4,000 tokens, and fewer than 10 per problem went over 8,000. Those few took hours and gave nothing. gemma4:31b, writing the decomposition, repeated the same block ("Final check on the move condition ... (OK)", "I'm done. Wait, one more thing") for 48,551 tokens, until the 1800 s timeout, twice. qwen3.8:27b, in DEBUG, reasoned 92,005 characters in circles ("I'm completely stuck", then again), and never saw that its rule `{ move(K,f,t) : bottle(f), bottle(t), f != t }` names constants, not variables.
- The reasoning is kept on the tool result in the saved conversation of the step, where the page shows it. It is never sent to the LLM again.

`ADAPTIVE=on` (a trial, from 2026-12-18) imitates Claude Code in the analysis and the plan. Every turn of the agent, ANALYZE included, is sent with reasoning on at the level of `THINK` (on when it is not a level), and the model reasons as much as it wants, as Claude Code's adaptive thinking (`thinking: {"type": "adaptive"}`, `effort: high`), which Ollama turns into reasoning on for `/api/chat`. Such a turn has no `MAX_TOKENS` limit (only `LLM_TIMEOUT`, 600 s): in the first bench with `ADAPTIVE=on` (v4h, 2026-12-18, 57/72), on slant, 65 turns were cut at 8192 tokens after 16-26k characters of reasoning and came back empty. There is no `think` tool. The system prompt says nothing of ASP: an agent that solves problems in a folder, the steps, and the tools `cat`, `grep`, `echo`, with "A step that writes code gives you more tools, in its task." ANALYZE and PLAN have only those tools (no `clingo`, no `search_templates`, no catalogue of templates in PLAN), and their message says: "Here you reason and write in plain words, as a person explains the problem: what the input says, what the solution chooses, what follows from it, what is forbidden. Do not write code, not even in your reasoning (say each rule in words), and do not work out the solution; the code is written in WRITE." Why: in v4i, with that sentence alone and a system prompt on ASP and templates, ANALYZE on hot_pots reasoned 22-23k characters writing 43-55 rules before a search of templates. ASP comes in the task of every step that writes code (WRITE, FIX, DEBUG, GROUND): "The code is Answer Set Programming (ASP), for clingo. In this step you also have these tools:", `clingo` and `search_templates`, then the rules on templates and code that the system prompt holds without `ADAPTIVE`.

The decomposer, its checker and the test generator reason as `THINK` says. The votes reason at `VOTE_THINK` (low; `false` turns it off). Until 2026-12-11 they did not reason (`think: false`), because on 2026-12-09 (v3j, ball_sort) gemma4:31b reasoned 10 minutes on the vote between writing directly and decomposing (removed in version 4); two of its three answers were cut at 8192 tokens and came back empty, an empty vote counts as `false`, and the run decomposed on the one readable vote, `true`. But gpt-oss cannot turn reasoning off: told `false`, it reasons at its default level, and on 2026-12-11 (ball_sort) one difficulty vote of three reasoned 8192 tokens and came back empty. With `low` its three votes answered ([5, 4, 4]). `low` turns reasoning on for qwen3, which with `false` did not reason.

Rules around `think`:

- **No tools inside it.** Its prompt says that the model cannot read or run anything there, and must end with its conclusions and the whole code, not with its next action. On sudoku a `think` reasoned 2,210 characters, ended with "Let me write the encoding and test." and wrote no conclusions.
- **Read the last one first.** The tool's description ends with: "Before you call it again, read the result of your last think: it may already hold the whole solution."

**Repeated calls.** A call identical to an earlier one in the step runs again and gets its normal result. Until 2026-12-16 it was not run when no file was written since, and its result was "Not run: you made this same call before (and no file changed since), so its result is the same as above. Change the code or the arguments, or answer."; in v4c and v4cfreeze that reply came 121 times in 395 conversations, and the model still repeated the same call up to 9 times in a row. `TOOL_CALLS` bounds the calls of a step. A file read again with `cat` in the same step starts its result with how many times the step has read it: "(you have read this file 3 times in this step)".

**Adapting templates.** The result of `search_templates` ends with a note: a template whose predicates have other arguments (a pair `(R,C)` where the problem has `R,C`) still applies, with conversion rules before the application (`given((R,C),V) :- clue(R,C,V).`) and after it (`out(R,C,V) :- cell((R,C),V).`). On sudoku the agent judged `@dumbo/Sudoku` unusable for that reason and wrote its own encoding, with syntax errors. Three conversion rules make the template right on all three instances:

```asp
size(N) :- subgrid(K), N = K*K.
value(1..N) :- size(N).
given((R,C),V) :- clue(R,C,V).
__apply_template__("@dumbo/Sudoku", (clue, given), (assign, cell)).
assign(R,C,V) :- cell((R,C),V).
```

Why: in the run of 2026-12-06 with reasoning on every turn, most steps of ball_sort ended empty. The model reasoned for 5–10 minutes (up to 60,000 characters) and the reasoning stopped mid-sentence, with no answer. Asked again without reasoning, the model called tools instead of answering. Every empty answer became an encoding that does not run, and some counted as attempts:

```
05:20 step code: started
05:30 step code: answered (0 characters)
05:30 error encoding 1 does not run: fixed (not an attempt)
...
07:16 failure F3: encoding 12, - -> error: your answer has no ```asp block with the code
```

**The tools:**

| tool | input | result |
|---|---|---|
| `cat` | a path | the whole file; past 20,000 characters, its first lines and how long it is |
| `grep` | a regular expression, an optional path | `path:line: text` for each match |
| `echo` | a path, the whole text | written, or the reason it is refused |
| `clingo` | code or a file, an optional instance | status, seconds, ground rules, clingo's messages, up to 3 answer sets (the optimal ones when the code optimizes) |
| `search_templates` | keywords | the 8 library templates closest by embedding, named as they are applied (`@dumbo/...` or `@lib/...`), and how to adapt their arguments |
| `think` | a question | the conclusions of a call with reasoning on the conversation so far |

**Whole files.** `cat` gives a file whole, up to 20,000 characters (about 6,000 tokens). Only a large instance is longer: the largest of the benchmarks has 196,530 characters, the median 354. `cat` then gives its first lines, cut at a line, and says how long the file is:

```
p(2345).
... (cut: the file has 5000 lines and 43892 characters, these are the first 2345; read the rest with grep)
```

Before 2026-12-09, `cat` gave a file in blocks of 80 lines and 3,000 characters, and a `next_block` tool gave the next one. In the runs of 2026-12-07 and 2026-12-08, 308 of 2,731 `cat` calls came cut: 195 were the agent's own notes (`notes/`, whose last section is the Plan), 37 encodings, 31 runs. After 89 of them the agent did not call `next_block` and went on from the first block only.

**Templates without their wrapping.** `cat` and `grep` give a template of `templates/` without the lines the framework adds around the subtask's rules: `__template__("tiger/S1").`, `__doc__("...").` and `__end__.`. The wrapping is deterministic, so the agent writes only the rules. On ball_sort (2026-12-06), when S5 was implemented again, the agent read `templates/S5.lp` and copied the wrapping into its answer. The framework wrapped it again, and dumbo-asp refused every application of the nested template (`Error validating [no nesting=False]`): 7 of the 22 encodings.

Before running, `clingo` expands every `__apply_template__` call with dumbo-asp: the templates of the folder's subtasks (`tiger/S1`, ...) and those of the library (`@dumbo/<name>`). A tool run stops after 30 s of grounding and 30 s of solving.

**The procedures of the steps.** Each step that writes code has a procedure for its kind of work in ASP, written in the message of the step (not in the system prompt: a conversation can move from one step to another, and the message of the new step brings its procedure). There are five, all general (for any problem, never for one kind of problem):

| procedure | step | what it holds |
|---|---|---|
| write | WRITE | the method from the text to the rules: input, output, choices, derived predicates, conditions, optimum, show, check |
| templates | WRITE of the final encoding; FIX of an error in a template call | how to call a template, rename its predicates, convert their arguments, check it |
| fix | FIX | each clingo message (unsafe variables, an aggregate added to, a disjunction in a body, `;` in an aggregate) with the wrong line and its rewrite |
| debug | DEBUG | from the smallest wrong instance to the rule at fault |
| ground | GROUND | from the run's heaviest rules to a smaller grounding |

For example, the procedure of FIX:

```
Fixing a clingo error, step by step:
1. Find the rule: the error gives its line in your encoding, or the template it is in. Read the whole rule.
...
"syntax error, unexpected #count" (or unexpected + next to an aggregate): an aggregate is not a number you can add
to, and an aggregate cannot hold another one. Assign it to a variable first:
    size(S,Z) :- root(S), Z = 1 + #count{ T : reach(S,T) }.     wrong
    size(S,Z) :- root(S), N = #count{ T : reach(S,T) }, Z = N + 1.
```

Their examples are the lines that failed in the runs of 2026-12-06 and 2026-12-07, each next to its rewrite. Every example was run with clingo: the wrong one gives the error the procedure names, and the rewrite runs. In the gpt-oss runs, for example, centered_door tried `Size = 1 + #count{...}`, `#count{...} + 1` and `(#count{...})` in turn, and ball_sort wrote disjunctions `(A ; B)` in bodies.

Until 2026-12-09 the procedures were skills: files with a one-line description, listed in the system prompt, which the model could read with a tool `read_skill`, as in OpenClaw (`<available_skills>`, loaded with `skills_read`). The task of each step already held the whole procedure; the list and the tool were left over, and the model read in ANALYZE a procedure its step would give (gemma4:31b, `read_skill write-encoding`, 2026-12-09). Now the procedures are only in the steps. A first set also had procedures for one kind of problem (`state-over-steps`, `graph-connectivity`): they were dropped, and their content is now a case of the procedure of WRITE (a sequence is one more argument of a choice; reachability is recursion on atoms).

**The state machine.** With the skills only listed, the first encoding steps of gpt-oss:120b and qwen3.5:122b on ball_sort read none (2026-12-07). Naming the skill in the task did not change gpt-oss, which wrote two encodings without reading it. So every step that writes code (the direct encoding, each subtask, the final encoding) is now a state that the code chooses, and the task holds the whole procedure of that state, not its name:

| state | when the code enters it | conversation | procedure in the task | counts as an attempt |
|---|---|---|---|---|
| ANALYZE | the piece of code (`direct`, `S1`, ...) has no plan yet | new | none | no |
| PLAN | the model moves to it from ANALYZE (or `TOOL_CALLS` commands of ANALYZE) | the same; `PLANS` copies, each with its seed | none: the plan's sections | no |
| WRITE | after the plan; or from the plan, when the last encoding did not run or had no code | new, from the plan | write (templates for the final encoding) | no |
| FIX | clingo or dumbo-asp error; a subtask that breaks its interface | new | fix; templates for a template call; both for an error inside a template's rules; none for an interface | no (`ERROR_FIXES` in a row) |
| DEBUG | wrong results; failing tests; a blamed subtask | new | debug | yes |
| GROUND | an instance or a test too large or too slow; a subtask blamed for such a run | new | ground (plus debug when other instances are wrong too) | yes |
| DONE | right; tests pass | none | none | – |

ANALYZE ends its task with this message:

```
This is the step ANALYZE: do not write the code yet, and do not work out its rules here. Read what you need to
understand the input and the output (cat, grep; clingo on an instance or on the facts of a test to see them).
Each message is one command: with "next_step": "ANALYZE" you stay in this step. As soon as you understand the input
(its predicates and what they mean) and the output (what the solution must show), move on with "next_step": "PLAN":
the rules are worked out in PLAN and in WRITE.
```

Why "as soon as": in the runs of 2026-12-09, in ANALYZE, gemma4:31b and qwen3.8:27b called `think` and worked out the whole encoding in its reasoning (gemma4:31b 11,500 tokens in 7 minutes, qwen3.8:27b 17,800 tokens in 6 minutes) before any plan.

When the model moves to PLAN, the next message is:

```
This is the step PLAN: write your plan of the code, in these sections, each under its own heading:
## Input
...
## Plan
the rules in the order you will write them, the templates you will apply (each with the renaming of its predicates
onto yours, and the rules that adapt its input and its output), and how you will check the code.
Templates of the library, tested: those your searches found and those closest to the problem (search_templates
finds others). A piece of the problem that one of them implements is applied, not written again; your own rules
connect it to the input and the output, and add what no template does.
- "@dumbo/Graeco-Latin squares": Guess two Latin Squares of size given by `size/1`, ... Reads clue'((Row,Col),Value),
  clue((Row,Col),Value), size(Rows), value'(Value), value(Value); defines assign'((Row,Col),Value), assign((Row,Col),Value).
- "@dumbo/Latin Square": ...
... (graeco_latin: @dumbo/Graeco-Latin squares, Latin Square, Diagonal Graeco-Latin squares, Diagonal Latin Square,
   Sudoku, guess grid values, enforce clues in assign, generate grid)

A template is applied, not read: __apply_template__ with its name as above and the renaming of its predicates onto
yours does what it says; its code is not needed (cat and grep do not read it).

A template whose predicates have other arguments than yours (...) still applies: rename its predicates to predicates
of your own and write rules around the application that convert, ...
You can still read or run what you need. Then answer, with "tool": "answer", "next_step": "PLAN" and "plan": the
sections. The plan is saved in notes/direct.md, and every later step on this code starts from it.
```

The sections are an instruction: the code does not check them. The message of PLAN holds, in the form `search_templates` gives, the templates the searches of the conversation found (read from their results), then the `PLAN_TEMPLATES` (8) closest to the text of the problem (to the goal and description of a subtask), embedded with an instruction for problem texts, without repeats; without the embedder, the found ones alone. From 2026-12-11 to 2026-12-15 it held the whole library, so that the plan did not depend on the keywords of a search (on 2026-12-11, ball_sort, gpt-oss:20b, ANALYZE searched "stack, move, planning, ball sort" up to nine times); with the supplementary templates the library grew to 77, about 21,000 characters of the 22,000 of the message of PLAN (graeco_latin, v4d), while the kept encodings of v4c and v4cfreeze applied 5 library templates in all. On graeco_latin ANALYZE had already found `@dumbo/Graeco-Latin squares` with its own search, then spent 5 calls trying to read its code with `cat` and `grep`: the result of `search_templates` now says that a template is applied, not read. WRITE starts from the task and the plan (above), followed by:

```
Write the code now, following your analysis.
Follow this procedure:
Writing an encoding, step by step:
1. Input: list the predicates the instance gives, ...
...
Run your code with the tool clingo before you answer. Then answer, with "tool": "answer" ("next_step": "DONE" when
you think it is right):
- "strategy": what your encoding does, in one line;
- "code": the whole encoding, as clingo reads it (without ``` marks);
```

FIX, DEBUG and GROUND start a new conversation. Their task holds three things:
- what the step is about: the task of the direct encoding, of the subtask or of the final encoding, with the last code and its run, or the clingo error;
- the plan;
- what the state asks, before the same procedure block and answer format:

| state | what it asks |
|---|---|
| FIX | "Fix the error, changing only what it needs" |
| DEBUG | "Find the rule at fault and fix it: the code must be right on every case" |
| GROUND | "Make its grounding smaller, and fix what is wrong: it must be right, and in time, on every case" |

`notes/` stays the agent's own folder, which `echo` can write. The plan is one of its notes, and a later step may update it.

**The code chooses the first state from the folder.** For the direct and the final encoding:
- ANALYZE and PLAN when there is no plan (the final encoding has the decomposition);
- else DEBUG or GROUND when the last encoding of the phase ran with wrong results;
- else WRITE.

Inside a step, a clingo error leads to FIX, and an answer without code to WRITE again.

**A seed for each conversation.** Every conversation on the code has a seed of its own: for the direct and the final encoding, the seed + the number of encodings of that phase written before (an answer without code writes one too); for a subtask, the seed + the number of its conversations before. So every fix, and every answer asked again, is sampled anew, while the calls inside one conversation keep one seed (and the cache finds them again). Before, every FIX, DEBUG and GROUND had the same seed, and only an answer without code changed it (+100). A subtask starts in ANALYZE, or in WRITE when its plan exists. A blamed subtask starts in DEBUG, or in GROUND when the final run it was blamed for is too large or too slow. A subtask's FIX gets the procedure fix only when the check names a clingo error (parse, syntax, unsafe). Failing tests lead to DEBUG, or to GROUND when a test "takes more than" its limit.

Each transition is an event `{"kind": "state", "text": "S1: PLAN (the model moved)", "state": "PLAN", "where": "S1"}`. Each encoding saves the state that wrote it.

**Tool calls as JSON.** The agent does not use the server's tool calls. Each turn is sent without tools and with a JSON schema as the response format (Ollama `format`), which the server enforces as a grammar. The schema is an `anyOf` with one object per tool, whose `tool` is a constant, then `next_step`, then the tool's arguments, plus the answer. Each object is the JSON schema of a class of the code (one per tool), so the code reads a message back into the class it matches:

```
{"anyOf": [
  {"type": "object", "properties": {"tool": {"const": "cat"}, "next_step": {"enum": ["WRITE", "FIX", "DEBUG", "GROUND",
   "DONE"]}, "path": {"type": "string", ...}}, "required": ["tool", "next_step", "path"]},
  {"type": "object", "properties": {"tool": {"const": "clingo"}, "next_step": {...}, "code": {...}, "path": {...},
   "instance": {...}}, "required": ["tool", "next_step"]},
  ...
  {"type": "object", "properties": {"tool": {"const": "answer"}, "next_step": {...}, "strategy": {"type": "string"},
   "code": {"type": "string"}}, "required": ["tool", "next_step", "strategy", "code"]}]}
```

The answer has the fields of the step: `strategy` and `code` for a step that writes code (with `wrong_test` and `tests` for a subtask, below), `implement` for the choice of the subtasks, `subtask` for the blame. The system prompt says the format and the steps, and lists the tools as text:

```
Each message of yours is one JSON object: the call of one tool, with its arguments, for example
{"tool": "cat", "next_step": "ANALYZE", "path": "problem.md"}, whose result comes in the next message; or your answer,
{"tool": "answer", "next_step": ..., ...}, with the fields the task asks for, which ends the step. The tools:
- cat: Read a whole file of the problem folder (a file longer than 20000 characters is cut: read the rest with grep). Arguments: "path": its path in the folder.
...
Steps: every message says in "next_step" the step that follows it: the step you are in, or the one you move to.
- ANALYZE: read and understand, without writing the code; stay in it as long as you need, then move to PLAN.
- PLAN: write your plan; your answer is the plan. Every later step on that code starts from it, and you do not come
  back to ANALYZE: you go on with the code.
...
```

The code reads the object, runs the tool and sends the result in a user message, `Result of cat:` followed by the text. These are the first turns of gemma4:31b on ball_sort (2026-12-09, `THINK=low`), each a few seconds:

```
turn 1: answered (cat)    2,606 tokens   9.5 s
turn 2: answered (cat)    3,152 tokens   1.8 s
turn 3: answered (think)  3,335 tokens   2.0 s
{"tool": "think", "question": "How to solve the Ball Sort problem? Should I write the encoding directly or decompose it into subtasks?"}
```

The text fields of the schema have no length bound. Until 2026-12-15 the schema set `"maxLength": 2048` on every text field and the system prompt said "Every text field of a message holds at most 2048 characters (a longer one is cut)"; it was never applied. Ollama 0.40.11 applies `maxLength` only up to 2000 and silently ignores a larger value: on qwen3.8:27b, asked for a long story, a bound of 2000 gave 2000 characters, 2001 and 2048 gave 6,411. Where it does apply, the string is cut mid-word and ends in garbage (`connoeur.而` with a bound of 50). In v4c, 20 of 138 codes were longer than 2048 characters (at most 3,972) and none was cut; plans reached 9,612 characters and `think` questions 27,595. What bounds a message is `MAX_TOKENS` (8192 tokens, reasoning included). Since 2026-12-16 the system prompt asks for brevity without a number and without a cut: "Be brief: keep code, notes and arguments compact, with only what the step needs."

The runaway messages that the bound was meant to stop: In the run of 2026-12-09 before version 3, qwen3.8:27b wrote one message of 59,564 tokens in 23 minutes on ball_sort, code inside a string that kept going, and gemma4:31b reasoned 38,944 tokens in one `think` (25 minutes); in 28 minutes neither wrote an encoding. In version 3 before the bound, about 5 of 8 hours of qwen3.8:27b went into messages cut by the 1800 s timeout.

A message that is not one JSON object (cut by the 1800 s timeout) runs nothing. The next message says: "Your message could not be read as one JSON object (it was cut): nothing ran. Write it again, shorter." The turn counts among the `TOOL_CALLS`.

Why: with the server's tool calls, Ollama parsed each call itself. A call that never closed came back empty after up to 70,000 tokens (qwen3.8:27b and gemma4:31b, 2026-12-07 and 2026-12-08), or ran into the timeout (gemma4:31b: 29 timeouts on 2 problems), or came back as a server error (next paragraph). Under the grammar, the message is text the server streams as it comes.

**A tool call the server cannot read.** This holds for the roles that still use the server's tool calls (the decomposer, with `search_templates`). Ollama parses a tool call itself. When the JSON is broken, the stream ends with an error instead of the call:

```
error parsing tool call: raw='{"code":"% encoding for ball sort\nmaxStep(20).\n...\n"], "instance":"c1"}',
err=invalid character ']' after object key:value pair
```

This is gpt-oss:120b on ball_sort, 2026-12-07. The error was treated as a server failure and the same request was sent again after 30, 120 and 300 s. The same broken call came back, and ball_sort crashed after 701 s. Now this error is never sent again as it is:

1. **Repair.** The arguments come from `raw`. They are read with control characters allowed inside strings and the text after the object ignored. A `]`, `}` or `,` where JSON does not allow one is removed, at most 3 times. The tool is the only one whose parameters fit the arguments: its required ones are all given, and no argument is one it does not have. `{"code", "instance"}` is `clingo` and `{"path", "text"}` is `echo`. `{"path"}` alone is not guessed, since it could be `cat` or `ls`. The repaired call runs like any other.
2. **Otherwise** the step goes on from its conversation with a message, after OpenClaw's `REJECTED_TOOL_CALL_RETRY_INSTRUCTION`: "Your last tool call could not be read, so nothing ran (unexpected end of JSON input). Call the tool again with complete, valid arguments (inside a string, write a newline as \n and a quote as \"), or answer now. Do not repeat the tool calls that already ran, and do not start the task again." The request is new, so the answer can differ. The turn counts among the step's `TOOL_CALLS`.

The same holds when the error comes as the body of an HTTP error rather than in the stream. qwen3.8:27b writes its tool calls as XML, and a call that never closes comes back as a 500 whose body is:

```
{"error":"XML syntax error on line 331: unexpected EOF"}
```

This is the second turn of the analysis of ball_sort, 2026-12-09: the same error at 4 sends of the same request, about 2 minutes each, until the problem crashed (the same happened on 2026-12-07). Since 2026-12-09 it is read as a tool call the server cannot read: it has no `raw` to repair, so the model is told so (step 2) and the request changes.

**Decisions.** The choice of the subtasks and the blame are conversations of the loop whose answer has its own fields: `{"tool": "answer", "next_step": ..., "implement": ["S1", "S3"]}` and `{"tool": "answer", "next_step": ..., "subtask": "S2"}` (an id the decomposition does not have is ignored). Like every turn of the loop, they are written without reasoning; the model reasons with `think`. The vote on the plans is a call of its own, with a schema of one integer (§3).

---

## 4. Analysis

The first steps on the problem are ANALYZE and PLAN of the encoding of the whole problem. The model reads the problem and the instances once, moves to PLAN when it knows enough, and from there writes `PLANS` (3) plans, each with its seed; a vote chooses the best (§3). Then a vote estimates the difficulty of that plan (§3): a hard problem is decomposed at once; otherwise the encoding of the whole problem is written directly (§5), and the problem is decomposed after `DIRECT_ATTEMPTS` wrong direct encodings. In version 2 this choice was a separate step with a JSON answer `{"decompose": bool, "why": ...}`; in the first version 3, the model's own `next_step` at the end of ANALYZE; later in version 3, a vote after the plan.

---

## 5. Branch A: the direct encoding

**The task** of ANALYZE asks the agent to find the templates it needs with `search_templates`. The code then applies the ones that fit and writes what is missing (§3, the state machine). The later states do not ask to search. When the saved conversations of the earlier direct steps hold `search_templates` calls and no direct encoding applies an `@dumbo/` template, their task says:

```
Your earlier attempts searched the library of templates (keywords: rearrange, move, puzzle, stack, planning; plan,
move, puzzle, state, action) and applied none of what it gave: do not search for those again; write that code yourself.
```

These are the searches of gpt-oss:20b on ball_sort (2026-12-06). In the runs of 2026-12-06 and 2026-12-07, the direct phases of ball_sort, sudoku, centered_door and buttons_and_scissors searched and then applied nothing.

**The answer is JSON.** The code is the answer of the schema of every turn (§3, "Tool calls as JSON"). The task of the state ends with:

```
Run your code with the tool clingo before you answer. Then answer, with "tool": "answer":
- "strategy": what your encoding does, in one line;
- "code": the whole encoding, as clingo reads it (without ``` marks);
```

The fields are required, all strings. A subtask adds `wrong_test` (a string, `""` when every test is right) unless its tests come from the library, and `tests` (a list of `{case, facts, answers}`) when it is blamed. This is gemma4:31b on a short task (2026-12-09, outside a run), 85 tokens in 5 s:

```
{"strategy": "Assign exactly one of three colors to each node and constrain adjacent nodes to have different colors.",
 "code": "{ color(X, C) : C = 1..3 } = 1 :- node(X).\n:- edge(X, Y), color(X, C), color(Y, C).",
 "wrong_test": ""}
```

The code turns the object back into the text the steps read: `<strategy>`, the code in an ```asp block, `<wrong_test>`, `<tests>`.

Why: in the runs of 2026-12-07 and 2026-12-08, the answer that should hold the code often came empty or without code. qwen3.8:27b and gemma4:31b generated up to 70,000 tokens in one turn that the server never sent (0 characters of text or reasoning), or the call ran into the 1800 s timeout; qwen3-coder:30b answered in words, without the code block, in 14 of the 16 encodings of ball_sort. From 2026-12-09 to the JSON tool calls the same day, this answer was asked in one more turn without tools; now it is the last message of the step's own turns.

**What the code does with the answer:**

1. It saves the code as the next encoding, with its strategy and the templates it applies.
2. It expands the templates and runs the encoding on every instance of the folder: 30 s of grounding and 120 s of solving. A program that optimizes enumerates its optimal answer sets; any other enumerates up to 3.
3. It compares each answer with the expected output: `UNSAT`, the expected atoms projected on the output predicates, or the contest's checker on the first answer set.
4. It counts the ground rules by origin (§8), ties the counts of the encoding's own rules to those rules (below), and saves the run.

The report the agent reads later is the same text the run prints:

```
Outcome: correct, 3/3 instances right
- example: SAT, grounding 0.003 s, solving 0.002 s, 457 ground rules (counted by origin: encoding 16, instance 5)
- i2_size5: SAT, grounding 0.005 s, solving 0.002 s, 700 ground rules (counted by origin: encoding 22, instance 8)
- u1_size2: UNSAT, grounding 0.001 s, solving 0.001 s, 131 ground rules (counted by origin: encoding 6, instance 1)
```

That Graeco-Latin run took 9 LLM calls and 35,770 tokens. The agent read the problem and the instances, ran its code with `clingo` on all three instances, and answered with a correct encoding.

**Clingo errors.** When the encoding does not run, the next step gets the encoding's path and clingo's error, and must answer with the fixed code. clingo reports places in the expanded program (`<block>:L:C`), which the agent never sees. Each place is said on the encoding: a line of the encoding's own rules (the calls are left as blank lines, so the lines match), or the template whose expansion holds it, with the line of its call:

```
in the rules of template tiger/S2 (applied at line 1): error: unsafe variables in: bad(X):-[#inc_base];link(X,#Anon0);Y>1.
line 3: error: unsafe variables in: worse(X):-[#inc_base];bad(X);Z>1.
```

When the error is in a template, the fix step gets one more paragraph: the template's code is tested and never changes, so the cause is what the call passes it; it checks each renamed predicate against the template's arity and form and fixes its own rules or the call, or stops applying that template and writes what it does. Until version 4 it could also copy the template's rules into the encoding, changed, against the rule of the system prompt that a template is never copied. Two dumbo-asp errors are said in plain words. A call without its full stop ran on into the rest of the file, and dumbo-asp's message held the whole file (qwen3.5:122b on ball_sort, 2026-12-07: 2 encodings). Now it is:

```
these __apply_template__ calls are not ended by a full stop right after their closing parenthesis: line 8:
__apply_template__("tiger/S1", (move, move), (last_move, last_move)); line 11: ... Write each call as
__apply_template__(...). with the full stop after the ')'
```

A template that holds another template's lines (`Error validating [no nesting=False]`) becomes "the code of tiger/S5 holds the lines of a template (__template__, __doc__ or __end__): a template cannot hold another one".

These errors are fixed at most `ERROR_FIXES` (3) times in a row. After that, the last encoding counts as a failed attempt.

**A repeated error.** When the error of the last encoding was already the error of earlier encodings of the same phase, in the same rule (the error without its positions, and the lines it names, are the same), the fix says so, with the rule:

```
This is the same error, in the same rule, as in 2 earlier encodings (encodings/encoding_7.lp, encodings/encoding_9.lp):
node(X) :- entrance_chips(Ne), X < Ne.
Writing the encoding again did not remove it: change this rule (see the rules of clingo it breaks, when given), and
check it with the clingo tool before you answer.
```

Why: on 2026-12-09 (v3k, centered_door) qwen3.8:27b wrote 18 final encodings in 11 minutes, 10 of them with the same unsafe rule `node(X) :- entrance_chips(Ne), X < Ne.`; each fix, and each final encoding written again, started as if the error were new. An answer without code (an empty `code`, or JSON that cannot be read) counts as an error ("your answer has no code"), but it is not fixed like one: the step is asked its own task again, with another seed (§3, "A seed for each conversation"), since the same seed can give the same empty answer. The fix prompt only says that the encoding has no code, so the task was lost: on sudoku (gpt-oss:120b, 2026-12-06) the final step from the templates answered empty twice, and the fix rewrote from scratch the direct encoding that had already failed.

**The rules it breaks.** Since 2026-12-15 a clingo error also brings, right under it, the rules of the clingo reminder it breaks. The reminder is a list of named rules (`- Names: ...`, `- Bodies: ...`, `- Safety: ...`, 17 in all, the grounding ones included), and the same text is still whole in the system prompt. The rules are found in the lines the error names: patterns of the usual mistakes give them first (a name with an uppercase letter before `(`, `=<`, `//`, `min(`, a group of literals in parentheses, an aggregate inside arithmetic or as the head of a rule, `unsafe` in the error, prose in the code); when no pattern matches, the embedder of the template search gives the closest rules, at most 2, with a cosine of at least `CLINGO_RULES_CLOSE` (0.65). Errors that are not clingo's (no code, the wiring, dumbo-asp) get none. The fix of a subtask that cannot be used gets them the same way. A real one, from g1D on centered_door:

```
Your encoding encodings/encoding_13.lp does not run:
line 13: error: syntax error, unexpected (
The rules of clingo it breaks:
- Names: a predicate or a constant starts with a lowercase letter; a variable starts with an uppercase letter and
  never takes arguments:
    ns(N) :- N = #count{ V : node(V) }.     (never Ns(N): clingo reads Ns as a variable)
    dp(L,C) :- len(L), carry(C).            (never dp(l,c): l and c are constants, not variables)
```

Why: in grid g1, 99 of the 205 encodings written by 2026-12-15 02:00 did not run. 57 of the errors were forms from other languages (`S =< T`, `(a ; b)` and `not (A, B)` in a body, `H = S*S//2`, `min(I1,I2)`, `S = 1 + #sum{...}`), several of them already forbidden by the reminder 50 lines above; g1D on centered_door wrote `Ns(N) :- N = #count{ I : x_node(I) }.` in 13 encodings in a row, and each fix saw only "unexpected (". The reminder did not say that a predicate starts with a lowercase letter, nor that an aggregate is never part of an arithmetic expression or a head; these rules were added. Measured offline on the errors of the v4 runs (2026-12-11 to 12-15): of 462 clingo errors, 459 get their rules from the patterns, 1 from the embedder and 2 none; on the 95 of g1 all get them from the patterns. Patterns first: on 25 errors with a pattern, the embedder's first rule was the pattern's in 15 only, with cosines between 0.6 and 0.79 and close to each other. `CLINGO_RULES=off` leaves only the reminder of the system prompt.

**Wrong results.** A wrong result is an attempt. The code records it as a failure:

```
F1: encoding 1, a try -> wrong, 0/1 instances right; i1: on the example the expected output is not an
answer set. Expected: reach(a) reach(b) reach(c) Got: edge(a,b) edge(b,c) edge(d,a) reach(a) start(a)
```

Every later task of the same phase starts with the attempts:

```
Attempts done: 1. List of failures:
- F1: encoding 1, a try -> wrong, 0/1 instances right; ...
```

The task also shows the last wrong encoding with its run, and asks for a fix that is right on every instance.

**When to decompose.** After `DIRECT_ATTEMPTS` (3) wrong direct encodings the agent moves to branch B; before, each wrong one goes on to `DEBUG` or `GROUND`. Version 3 also asked a vote after each wrong direct encoding (`{"continue_fixing": bool}`, `VOTES` asks); version 4 has none. Why: in v3m the vote said "continue" after every wrong encoding (below), so the bound decided anyway, at the price of three calls each time. The decision is saved as an event (`decomposed after 3 failed direct attempts`). Why 3: in v3m (qwen3.8:27b, 2026-12-10), with 5, the vote said "continue" after every wrong encoding in 4 runs (centered_door, crazy_frog, hashi, slant), which spent 38 to 66 minutes each, 3.5 hours in all, on direct attempts before decomposing.

---

## 6. Branch B: the decomposition

**The decomposer** is the one from version 1, with its tool `search_templates` and its checker. As in version 1, it also wires the subtasks, before any code: `rename` maps every in and visible onto a predicate of the problem, `adapters` are rules that give an in from the instance in another form (a pair, another order, a step more) or connect two subtasks, and a subtask with the pattern of another one only reuses it, with its own wiring:

```
<output>name/arity</output>
<subtask>
{
"goal": "what it guarantees, in one sentence",
"description": "meaning of every argument, its values as the instance gives them (ranges, first index, constants), special cases",
"in": "predicates it reads, as name/arity",
"visible": "predicates it defines, as name/arity (nothing for a constraint)",
"rename": {"each in/visible name": "the problem's predicate it is applied on"},
"adapters": "rules giving an in from the instance or from another subtask in another form (empty when none is needed)"
}
</subtask>
<subtask>
{"reuse": "S1", "rename": {"each in/visible name of S1": "the problem's predicate it is applied on"}, "adapters": "..."}
</subtask>
```

**Values as the instance gives them** (2026-12-11). The description of a subtask states the range of every argument and the constants it reads as they come where it is applied: positions 1..4 when the instance numbers them so, never 0..3; the constants of the problem, or "any constant, compared only with others of its argument". The checker asks for it under clarity, and the test generator writes its tests with exactly those values. In v3p the templates of water_sort numbered the positions in a bottle from 0, the instance from 1: their tests passed and the final encoding was UNSAT.

Two subtasks connect when the visible of one and the in of the other are renamed onto the same predicate. A state carried from one step to the next is read with one predicate and its next value defined with another, and adapters connect them:

```
"adapters": "state(0,X,V) :- init(X,V). state(K+1,X,V) :- next(K,X,V), step(K+1)."
```

**The wiring is checked in code** before the checker and before any implementation, as in version 1 (`connection_issues`). An answer with issues is asked again with them, up to `DECOMPOSER_RETRIES` (3) times, and a correction of the checker with issues is not used. The issues:

- an in or visible that `rename` does not map, or maps onto something that is not a predicate name;
- two subtasks that define the same predicate, or a subtask whose in is renamed onto what it defines;
- a reuse of a subtask that is not written in the decomposition;
- adapters that do not parse, do not run in clingo (unsafe variables), or define what a subtask defines or what the instance gives;
- an in that nothing gives: not the instance (the predicates of the folder's instances), not the visible of a subtask, not an adapter;
- an output of the problem that no subtask and no adapter defines;
- a predicate used with different arities by the instance, the renamed in/visible and the adapters.

On robeep (v3n, qwen3.8:27b, 2026-12-10) the decomposer gave the template of one step of the robot, `pos/2, dir/1, action/1 -> next_pos/2, next_dir/1`, and the final encoding passed it the position at every step: `s2_pos(T,R,C)`, three arguments, then read an `s2_next_pos/3` that the call never renamed. Every instance was UNSAT, four DEBUG steps changed other rules, and the score went from 10/10 (v3m) to 0/10. The same S2 wired as that final encoding wired it (`pos` onto `pos`, adapters `pos(0,R,C) :- start(R,C,_). pos(T,R,C) :- next_pos(T,R,C).`) gives, among the issues of the check:

```
- S2: its in pos/2 is renamed onto pos/2, which nothing gives: not the instance (bulb/2, grid_size/2, height/3, main_size/1, start/3, sub_size/1), no subtask, no adapter. Rename it onto one of them, or write the adapter that gives it
- pos is used with different arities: S2 adapters pos/3; S2 pos/2 -> pos/2: rename onto predicates of the same form, or write adapters that reshape them
- next_pos is used with different arities: S2 adapters next_pos/3; S2 next_pos/2 -> next_pos/2: rename onto predicates of the same form, or write adapters that reshape them
```

before any template is written: the decomposer has to give the step its own argument.

**A wiring still broken is not fixed.** The subtasks named by the issues left after the retries are left out of the wiring at the head of the final encoding. The task of the final encoding lists them with their template, the renaming and adapters the decomposer meant, and the issues, and the model applies them itself. On hashi (v3o, 2026-12-10, with one retry) the adapters `between_h(R,C1,C2) :- island(R,C,_), C<C2, C1<C.` kept their unsafe variables, and every final encoding had them at its head. In version 1 (v52) robeep was 10/10 with the wiring written by the decomposer.

**The library.** It holds dumbo-asp's 30 templates (`core/library/templates.yaml`, applied as `"@dumbo/<name>"`, with dumbo-asp's own tests) and, since 2026-12-13, 21 supplementary templates (`core/library/supplementary.yaml`, applied as `"@lib/<name>"`): common modelling patterns of ASP, each written in the generate-define-test style of its source and naming it (the Potassco guide, *Answer Set Solving in Practice*, Lifschitz's *Answer Set Programming*, the primer of Eiter, Ianni and Krennwallner, Gebser and Schaub in AI Magazine). They are assignments (exactly one value, distinct values, a bijection, a subset with bounded size, an order respecting precedences), graph patterns (colouring, Hamiltonian cycle and path, independent set, vertex cover, clique, matching, distances from a start), grid adjacency (4 and 8 neighbours), actions and change (one action per step, a STRIPS state transition with inertia and a goal at the horizon) and resources (knapsack, bin packing, minimum set cover, no overlap on one resource). Each has tests written by hand from its description (`core/library/supplementary_tests.yaml`: facts and all the answer sets, the optimal ones when it optimizes), which a subtask applying it alone runs like dumbo-asp's. A supplementary template is defined in the program that applies it (`__template__("@lib/<name>") ... __end__.` before the call), as the templates of the subtasks are. `LIBRARY_SUPPLEMENTARY=off` leaves them out (dumbo-asp's only), for the comparisons. Why: dumbo-asp's library covers closures, paths, sets and a few puzzles, but none of the generate-and-test patterns that most encodings start from; the supplementary ones come from textbooks and guides, not from the benchmark problems, so that the library stays general (a template used by one benchmark problem only would be suspect).

**Modules and composites** (2026-12-14). The supplementary library is made of modules, each doing one thing: one choice, one derived predicate, one condition or one optimization. There are 35 of them, among them `one successor and one predecessor`, `at most one successor and one predecessor`, `single first node`, `reachability`, `every node reached`, `time steps`, `initial state`, `action effects`, `inertia`, `preconditions`, `goal at the horizon`, `goal reached at some time`, `sum within capacity`, `maximize the value` and `no two tasks overlap`. The 12 patterns made of several pieces are composites: their code applies their modules, with the predicates that pass between them local (`__`). These are assign distinct values, bijection, subset with bounded size, order respecting precedences, Hamiltonian cycle and path, STRIPS state transition, knapsack, bin packing, minimum set cover, no overlap on one resource, and the new STRIPS reaching the goal at some time. For example:

```
- name: hamiltonian path
  code: |
    __apply_template__("@lib/at most one successor and one predecessor", (node, node), (link, link), (next, path)).
    __apply_template__("@lib/single first node", (node, node), (next, path), (first, first)).
    __apply_template__("@lib/reachability", (start, first), (link, path), (reach, __reach)).
    __apply_template__("@lib/every node reached", (node, node), (reach, __reach)).
```

A composite is defined after its modules in the program that applies it, each once, so dumbo-asp expands it in one pass. Its predicates and its tests are those of its rules expanded. The search and the plan still find it by its name, and its line in the catalogue lists its modules. A problem that needs the pattern but not one of its conditions applies the modules it needs. A path that need not visit every node is the first two modules on the nodes it chooses, without `every node reached`. Every module has its own tests, and the 21 earlier patterns keep theirs, which now run on the composites (71 cases in all). Why: in v4l and v4m (2026-12-13/14) the model found the right template and did not apply it, because one condition of it did not fit: the path of crazy_frog need not visit every node, and a goal can be reached before the horizon. A template made of one block is taken or dropped whole.

The decomposer can name library templates that fit a subtask, from its searches. The checker reviews the decomposition in up to `DECOMPOSER_REVIEWS` (3) rounds:

1. One call for each subtask alone, with the problem. It answers OK or gives that subtask's issues.
2. One call for the whole decomposition, headed by the evaluations from the first pass. It answers OK or gives the complete corrected decomposition.

**A subtask never defines what it reads.** A decomposition whose subtask shares a predicate between `in` and `visible` is asked again, and a correction of the checker with one is not used. On ball_sort (gpt-oss:120b, 2026-12-06) the decomposer gave twice:

```
S7: propagate the whole configuration from step K-1 to step K according to the performed move
   in: move/3, height_prev/3, top_prev/3, stack_prev/4, step/1   visible: height_prev/3, top_prev/3, stack_prev/4
```

The message said only "a subtask never defines what it reads", so the second answer had the same S7 and was kept. The interface check then refused every implementation ("do not define height_prev/3: it is an input of this subtask"), and S7 never had a template. Now the decomposer's prompt, the checker's prompt and the message say how to write such a subtask: the state of a step is read with one predicate (`state/3`) and the next one is defined with another (`next/3`), and adapters connect them (`state(K+1,X,V) :- next(K,X,V).`).

**Size.** The checker's whole-decomposition prompt said "reduce the subtasks further where you can". It now asks for one thing worth a tested template per subtask: split two independent things, merge a single rule or constraint. It also says that each subtask costs tests and an implementation. With gpt-oss:120b the decompositions had 8–10 subtasks (centered_door 10, ball_sort 8, buttons_and_scissors 8).

**The choice.** The agent reads the subtasks and chooses which ones are worth a tested template. A piece that is too small, such as one constraint, is better written directly in the final encoding. The task also gives the cost: each chosen subtask costs its tests and at least one implementation, minutes each. So it chooses the subtasks whose code is hard to get right without testing it alone. On ball_sort (2026-12-06) the round that chose all 8 subtasks ended with no right encoding. The round that chose S1, S3 and S4, and wrote the rest in the final encoding, solved 10/10 in 20 minutes. The JSON answer reasons (§3). The schema restricts the answer to the ids that exist:

```
{"type": "object", "properties": {"implement": {"type": "array", "items": {"type": "string", "enum": ["S1", "S2", ...]}}},
 "required": ["implement"]}
```

The agent sees the folder at this point, including the failed direct encodings and their runs.

---

## 7. Implementing a subtask

**Tests come first.** A subtask that applies exactly one library template that has tests gets those tests. Every other subtask gets its tests from the template test generator, which sees only the subtask. A test is facts over the `in` predicates and **all** the expected answer sets, projected on `visible`:

```
[{"case": "a path", "facts": "origin(a). link(a,b). link(c,a).", "answers": ["reached(a) reached(b)"]}]
```

A test that cannot be used (atoms outside the interface, facts that do not parse, a repeated fact) is sent back once with the reason.

**A wrong test can be disputed.** The test generator works out the answer sets by hand and can be wrong. On ball_sort (2026-12-06) a test of S7 gave bottle `a` with red at position 1 and blue at position 2, and red as its top ball. Its expected destination bottle was in reverse order. The implementing step's task says that a test can be wrong, and how to say so: write the code the description asks for, and name the test in the `wrong_test` field of the JSON answer:

```
- "wrong_test": "" when every test is right; else the test that is wrong: its case, and why it is wrong, shown on its
  facts;
```

When the tests fail and this field is not empty, the test generator gets the subtask, its tests and the objection, in a conversation of its own with reasoning. It must check that test again by hand, against the description only. It then answers with all the tests corrected, or with `<keep>why it is right</keep>`. Corrected tests replace the saved ones, and the code is run on them at once. The implementing step reads what the test generator said in its next task ("You said a test is wrong; the test generator checked it and keeps the tests: ..."). A dispute does not stop the count: if the tests still fail, it is an attempt. Tests that come from a library template cannot be disputed.

**The code.** The agent's task holds the subtask (goal, description, in, visible), the library templates it names, and the attempts of this subtask with its last code. The answer is JSON as for a direct encoding, with the fields of a subtask. The code then:

1. checks the subtask's code: it must parse, define its `visible` and read only its `in` (the interface), keep in the tuple of a `#sum` or weak constraint every variable of its condition, and ground;
2. runs every test: it enumerates up to 50 answer sets (the optimal ones when the code optimizes), projects them on `visible`, and compares them as a set with the expected answer sets;
3. measures each test: seconds of grounding and of solving, and ground rules.

A failed check or test is an attempt of that subtask, with phase `subtask` and its id. The agent tries again with the failures and its last code, up to `MAX_ATTEMPTS` (5) times.

**The template.** When the tests pass, the code becomes the stateless dumbo-asp template `tiger/S<k>`:

```
__template__("tiger/S1").
__doc__("the nodes reached from the origin").
reached(X) :- origin(X).
reached(Y) :- reached(X); __step(X,Y).
__step(X,Y) :- link(X,Y).
__end__.
```

Its `in` and `visible` predicates are its interface. Every other predicate gets the `__` prefix, so each application gets fresh names. The results of the tests and the measurements are saved next to the template. The agent sees those numbers whenever it reads that file.

**In parallel.** With the `subtasks` strategy of the workers and more than one LLM server, the chosen subtasks are implemented at the same time, one server each.

---

## 8. The final encoding

**Only the templates that exist.** A subtask whose implementation ends without a template (its code could never be used) leaves the templates to use: it is removed from the chosen subtasks. The task of the final encoding names the templates there are, then "Apply only these: a subtask whose template could not be written has none.". On ball_sort (gpt-oss:120b, 2026-12-06) S7 never had usable code, so it has no template; the final step read a note the agent had written while implementing S7 (`__template__("tiger/S7")`) and applied `tiger/S7` in 3 encodings, each one the error "there is no template tiger/S7".

**The wiring at the head.** The framework writes the wiring of the decomposition at the head of every final encoding: for each subtask its adapters, then the call of its template with every in and visible renamed as the decomposer wrote. Only a template whose tests pass is called; the adapters of the other subtasks stay, and the encoding writes their rules on the same predicates. The block is fixed: when the model writes it again in its encoding, its copy is dropped and the framework's is put first.

```
% the wiring of the decomposition (the framework writes it)
% S1: the nodes reached from the origin
road(A,B) :- edge(A,B).
__apply_template__("tiger/S1", (link, road), (origin, start), (reached, reach)).
% S2: no cycle (no template: the encoding writes its rules)
% end of the wiring
```

**The wiring is not defined again.** The model's own rules may not define a predicate that the wiring defines: the renamed visible of a template it applies, or the head of an adapter. Such an encoding is not run; it is an error to fix, like a clingo error:

```
your rules define free/2, defined by the adapters of S1 in the wiring; jump/3, defined by the template of S1 in the wiring; num/1, defined by the adapters of S1 in the wiring. The wiring at the head of the encoding is fixed: never define its predicates again, read them. Drop those rules (and what only they need) and write only what the wiring does not give.
```

That is the message for crazy_frog's final encoding 8 of v3o (2026-12-10): under a right wiring of S1, whose tests passed, the model wrote the whole solution again, with a choice `cell(K,I,J)` of its own and `jump(K,I,J) :- cell(K,I,J).` beside the template's `jump/3`. The encoding kept grounded too much on the seen instances (6/10 on the hidden ones).

**The task** gives this wiring, then the subtasks without a template whose tests pass, each with the predicates it reads and defines in the wiring (`- S2: no cycle It reads reach/1; it defines nothing (a constraint).`), and asks for the rest: their rules and the `#show` of the output. It points to the templates, their tests and measurements, and the failed direct encodings ("look at them to avoid their mistakes"). It also gives the attempts of the final phase and, after a wrong one, the last final encoding with its run. A template whose tests fail is not in the wiring; the model may read its code and use what is right in it.

Why: until 2026-12-10 the final encoding wrote the wiring itself, after the templates, adapting its input to each call (the task listed each template's in and visible with their form). In v3n robeep passed `pos/3` to a template of `pos/2` and never renamed its `next_pos` (§6). Before, in v3m (qwen3.8:27b, 2026-12-10) no correct final encoding of the 8 decomposed runs used a template. The final encodings of ball_sort (6) and water_sort (5) passed `state/4`, with a step, to templates of `state/3`, and `move/3` for `action/2`:

```
state(0,B,P,X) :- ball(B,P,X).
__apply_template__("tiger/S1", (state, state), (action, move), (next, next)).
```

The template's rules never fired, clingo said nothing, and every fix changed the encoding's own rules. On hashi the templates read `node/3`, the instances have `island/3`, and no rule connected them: the encoding's rules grounded nothing, five times.

**Expansion, call by call.** Each `__apply_template__` call is expanded alone, from the template's text and the call, by dumbo-asp without registering anything. Each call's `__` helpers get a UUID of their own. The encoding's own rules are appended unchanged. From the same expansion the code records the origin of every predicate:

```
reach -> S1, __step_<uuid> -> S1, ok -> encoding, (facts) -> instance
```

**Ground rules by origin.** The program is grounded with clingo's text output for at most 10 s. Each ground statement is attributed to the predicate of its head, or for a constraint to its first local predicate, and then to that predicate's origin. The run therefore reports, per instance, how many ground rules each subtask, each library template, the encoding and the instance's facts make. Times cannot be split by origin: only the counts can.

**Ground rules by rule of the encoding.** The counts are also tied to the encoding's own rules, with or without a decomposition. The encoding file is parsed with clingo's AST:

- each rule is keyed like the ground counts: the predicates of its head, or `:-p` for a constraint on each predicate `p` of its body;
- the `__apply_template__` calls are left out;
- each rule keeps its line in the file.

The report then lists, per instance, the 5 keys with the most ground rules, with their lines and the first rule. Without a decomposition every rule has the same origin, so this is what shows the agent where the grounding goes. Encoding 17 of ball_sort on instance c1 (747,895 ground rules in all):

```
the encoding's rules with most ground rules: content (lines 18, 32, 34, 36: content(0,B,P,X) :- ball(B,P,X).): 402531;
constraints on top (line 51: #false :- mv(K,F,T); cnt((K-1),T,C); C > 0; top((K-1),T,YT); top((K-1),F,XF); YT != XF.): 134536;
top (lines 20, 42, 44, 46: top(0,B,X) :- content(0,B,P,X); cnt(0,B,C); P = C.): 90134; cnt (lines 19, 24, 26, 28: ...): 78966; ...
```

A choice rule with a bound is printed by clingo as `#delayed(n) <=> ...`, with no head predicate, so its ground rules are not counted under any key.

**Inside the templates.** The rules of the folder's templates are indexed from the template itself, as `cat` shows it (`templates/S1.lp` without its wrapping): each rule with its line there and its text. Its keys are put in the names of the run with the call's renamings (`(in, s1_in)`); a local predicate keeps the template's name, and the run's counts and rules are read without the suffix dumbo-asp gives it at each expansion (`__comp_01f9862e_...` is `__comp`). A call of a library template inside the template stands for the predicates it renames. The report adds, per instance, the 5 rules of the templates with the most ground rules; strawberry_vanilla, final encoding 6, on c3 (1,228,996 ground rules):

```
the templates' rules with most ground rules: S4 line 2 of templates/S4.lp (comp_value(ID,V) :- scc(ID); in_scc((R,C),ID); assign((R,C),V).): 14762;
S4 line 1 of templates/S4.lp (comp_size(ID,S) :- scc(ID); S = #count { R,C: in_scc((R,C),ID) }.): 7501; ...
```

A constraint of a template that makes the program UNSAT is given with its line in the template and the template's text. slant, final encoding 13 (v3m), which gave the template of "the graph is a forest" its edges in both directions:

```
On example, its constraints removed one at a time (2 of 2): without one of these it has an answer set: in the template S4, line 3 of
templates/S4.lp: #false :- node(C); edge(C,A); edge(C,B); A != B; __comp(A,B); __comp(B,A).
```

The report reaches the agent in DEBUG and GROUND, and in the task of a blamed subtask, which so gets the rule of its template to look at. Before, it got the template's name and the total of its ground rules (`S4 782331`): in v3m S4 of strawberry_vanilla was blamed and written again 4 times, its tests passing each time, with no rule named.

**Why a program is UNSAT.** When the program is UNSAT on an instance that must have an answer set, the run takes the smallest such instance and removes the program's constraints one at a time (rules with an empty head, from the AST of the program with its templates expanded; at most 30, each run with 10 s of grounding and 10 s of solving). The report says without which constraints the program has an answer set: an own constraint with its line in the encoding, a template's constraint with the template's name. If no constraint alone does it, the report says so: the cause is in the rules or the choices, not in one constraint. On sudoku, encoding 6 counted over every block at once, because `B` occurs only inside the `#count`:

```
On example, its constraints removed one at a time (3 of 3): without one of these it has an answer set: line 39:
#false :- 1 != #count { (R,C): assign(R,C,V), block_of(R,C,B) }; value(V); subgrid(K).
```

Encoding 7 applied the template without defining `size/1` and `value/1`; the report names the template's constraint on the clues:

```
On example, its constraints removed one at a time (4 of 4): without one of these it has an answer set: in the template Sudoku:
#false :- __clue_s((Row,Col),Value); not assign_s((Row,Col),Value).
```

**What a violated constraint lacks** (2026-12-11). For the first 3 constraints found, the run looks at the program without that constraint (no `#show`, no optimization). It takes one answer set, finds the values of the constraint's variables there by running its body on those atoms (`__violated(C,L,R) :- body.`), and computes the brave consequences: the atoms true in some answer set (`--enum-mode=brave`, complete when all are found in 10 s). For every negated atom of the constraint with those values, the report says whether some answer set derives it ("_" matches any argument), which atoms of its predicate are derived, and what the rules that define it read, with their atoms (at most 6 shown each). A goal constraint (`:- not goal`) is then no longer just named: the report says which atom never comes and where the chain stops. robeep, final encoding 9 (v3p), where no atom of `beeped/3` was derived:

```
Without the constraint #false :- bulb(R,C); total_len(L); not parity(L,R,C,1)., an answer set violates it with C=2, L=8, R=1.
- it needs parity(8,1,2,1), which is never derived in any answer set. parity derives 9 atoms: parity(0,1,2,0), parity(1,1,2,0), ...
  The rules defining it read bulb/2: 1 atoms: bulb(1,2); beeped/3: none; step/1: 9 atoms: step(0), step(1), ...
```

water_sort, final encoding 8 (v3p), whose `shots/3` was derived only at step 0:

```
- it needs shots(10,1,_), which is never derived in any answer set. shots derives 2 atoms: shots(0,1,1), shots(0,2,1).
  The rules defining it read state/4: 8 atoms: state(0,1,1,1), state(0,1,2,2), ...
```

A predicate that no rule defines is said to come only from the instance. Before, the report named the constraint alone, and for a goal constraint that says only that the goal is not reached.

**When the final encoding is wrong**, the failure is put on one subtask:

1. **From the statistics.** If some instances are too large or too slow, and one applied subtask makes at least half of the ground rules on them, that subtask is to blame:
   ```
   encoding 4: its failure is put on S2, which makes most of the ground rules
   ```
2. **Otherwise the agent names it.** It reads the encoding, the report and the applied subtasks, and answers with the schema `{"subtask": {"enum": ["S1", "S2", "none"]}}`. `none` means the encoding's own rules.

Both happen only when the encoding runs. A final encoding with clingo errors left after its fixes is the encoding's fault: no subtask is blamed, and the final encoding is written again. The blame prompt says "runs but gives wrong results", and on ball_sort (2026-12-06, encoding 7) it had been asked of an encoding that did not run.

The failure is recorded with that subtask. The subtask is implemented again, and then a new final encoding is written. Its task starts from its last code and holds the blame (the reachability problem of the tests):

```
The final encoding encodings/encoding_1.lp applied this template with __apply_template__("tiger/S1", (link, edge),
(origin, start), (reached, reach)), ran with wrong results, and the failure was put on this subtask (the agent,
reading the run, put it on this subtask):
Outcome: wrong, 0/1 instances right; ...
Its tests above pass, so the case it gets wrong is one they do not cover. Find that case from the run, on the
predicates of this subtask (its In and Visible, as the call renames them), and write it as a test: your answer
gives it with the code ("tests"). Then fix the code so that it passes all its tests.
```

Its JSON answer then has the field `"tests": [{"case": "...", "facts": "facts of its In", "answers": ["every answer set on its Visible"]}]`. The usable tests of that field are added to the subtask's tests, and the code must pass them all. Before, S3 of ball_sort (gpt-oss:120b, 2026-12-06) was implemented again blind. Its task had "Attempts done: 0", because the failures of the final phase are not those of the subtask, and it had no code and no reason, against tests it already passed. A final encoding that does not run is fixed like a direct one (§5) and is not an attempt. After `MAX_ATTEMPTS` (5) final attempts the round stops (`STOP`) with the best encoding: after every run of the direct and of the final encoding, the code keeps the one right on the most instances of the folder, the newer one on a tie (an encoding that did not run counts −1, so one that runs is always preferred). Why: until version 3 the round ended with the last final encoding; on 2026-12-10 (v3p) buttons_and_scissors ended with a final encoding right on 0 of 3 instances, after a direct one right on 2 of 3, and scored 0/10. It is saved as `{"encoding": K}` and scored as it ran: every run saves its program with the templates expanded as they were then, since a subtask implemented again later changes its template. On ball_sort (2026-12-06) the last of 22 encodings did not expand (a dumbo-asp error), while encoding 14 ran and gave answer sets.

---

## 9. Commands

| command | what it does |
|---|---|
| `solve` | analysis, then branch A or B, up to a final encoding (also a wrong one) |
| `decompose` | only the decomposition and its review |
| `code` | with a decomposition: implement the chosen subtasks that have no template yet, then the final encoding; without one: one direct encoding, with no vote |
| `run --encoding-n=K` | run encoding K on the instances again (default: the last one) |

**The heat of an encoding.** The page shows, for each encoding, how many times each part of it changed in the encodings of its phase (direct, final) before it. The encodings are compared in order through their AST: a rule belongs to the predicates its head defines, a constraint to the predicates of its body, a call to its template; a part changed when its rules, with their variables renamed in order (`V1`, `V2`, ...: renaming a variable is not a change), are not the same set as in the encoding before. An encoding that does not parse is skipped. The tab "Heatmap" colours each line by the changes of its part and lists the hottest parts; crazy_frog, final encoding 27 of v3m, against the 18 before it that parse:

```
pos 8 (line 5), free 6 (line 3), seq 5 (line 6), jump 4 (line 14), constraint on seq 3 (line 7), row_at 3 (lines 8, 10), ...
```

Attempts are counted from the folder, so they add up across commands on the same folder. Each command writes a "running" marker (its process, command and start time) and streams the LLM's progress events to a live log. The web page reads both.

---

## 10. Workers

A JSON file gives the LLM servers and the strategy:

```json
{"strategy": "multi-problem",
 "workers": [{"url": "laia-1", "token": "$LAIA_API_KEY"}, {"url": "laia-3:0"}, ...]}
```

- A server is an alias or a URL.
- A token written `$NAME` is read from the environment.
- `multi-problem`: a benchmark runs one problem per worker at a time.
- `subtasks`: the problems run one at a time, and the subtasks of a decomposition are spread over the workers.

The agent's other steps use the first worker.

---

## 11. Benchmark and scoring

For each problem the benchmark makes a folder with the problem text, the example, and the 2 seen instances: the smallest and the largest by size, preferring those with an official solution. It then runs `solve`. Every other instance stays hidden from the agent and is used only for the score.

The encoding the round ends with is scored on **every** instance, with 60 s of grounding and 180 s of solving. It is the right encoding, or the best one kept (§8), taken as it ran, with its templates expanded as they were then:

| criterion | an instance is correct when |
|---|---|
| checker | the contest's checker accepts the first answer set |
| reference | the projected answer sets equal those of the reference encoding (up to 1,000; beyond that the result is inconclusive) |
| official | there is a unique answer set, equal to the official solution |
| derby | every answer set is an order whose entertainment equals the official optimum |

Results are given for all instances and for the hidden ones.

**Statistics.** Every call that reaches the LLM server adds a record to the usage of the run. The record carries:
- the piece of code it was for (`direct`, `final`, a subtask, `decompose`, `choose`, `blame`) and the step (`ANALYZE`, `PLAN`, `VOTE`, `WRITE`, `FIX`, `DEBUG`, `GROUND`, `DECOMPOSE`, `TESTS`, `DECIDE`);
- the tokens read (`prompt_eval_count`: the whole conversation, sent again at every call) and generated (`eval_count`, reasoning included);
- the seconds, whether it reasoned, and whether it was cut by `MAX_TOKENS`, empty, timed out or not readable by the server.

The agent also times its tools and the runs of its code (the encodings on the instances, the tests of a subtask) under the same tags. Each run keeps its records in `usage.jsonl`, one JSON object per line:

```
{"where": "direct", "state": "WRITE", "kind": "llm", "seconds": 41.2, "reasoning": false, "read": 9393, "generated": 612, "cut": false, "empty": false}
{"where": "direct", "state": "WRITE", "kind": "tool", "seconds": 3.1, "tool": "clingo"}
{"where": "direct", "state": "WRITE", "kind": "run", "seconds": 12.4}
```

`summary.md` ends with a section "Statistics", summed from them and from the folder of each run:
- what was decided: the difficulty voted in each run, how many runs decomposed at once, and after how many failed direct attempts the others did;
- the subtasks: implemented, implemented again after the failure of a final encoding was put on them (blamed), their conversations on the code, their failed attempts, the tests checked again, passed and failed;
- the answers cut by `MAX_TOKENS`, the empty ones, the timeouts, the tool calls the server could not read;
- one row per run: tokens read and generated, the mean and the largest prompt, the largest as a share of the context window (`NUM_CTX`, or the model's maximum as Ollama's `/api/show` gives it: 262,144 for qwen3.8:27b), the calls over half of it;
- per step and per piece of code: LLM calls, tokens, the largest prompt, and the seconds (LLM, tools, runs);
- the tool calls by tool.

Why: the run v3l (qwen3.8:27b, 2026-12-09) was stopped for its cost (ball_sort 2.2 M tokens, centered_door 1.8 M), and the summary gave one total of tokens and seconds per run. It could not say which step spent them, whether they were read or generated, or how close the prompts came to the window.

---

## 12. The LLM layer

- **API.** Native Ollama API, streamed, with progress events every 4 s. Transport errors and 5xx answers are retried after 30, 120 and 300 s.
- **Votes.** Seeds seed, seed + 1, ... make the votes independent calls; with temperature 0.6 they can differ. The plans (seed + 0, 1, 2) and the conversations on the code (seed + their number) differ the same way.
- **Limit.** `num_predict` = `MAX_TOKENS` (8192) on every call, reasoning included (§3, "Reasoning is a tool").
- **Models.** The code defaults are the sampling Qwen advises with reasoning (`qwen3.8:27b`: 0.6, 0.95, 20). The benchmark now runs `gpt-oss:120b` on laia-1 gpu-0, with its own advised sampling passed in the environment: `TEMPERATURE=1.0 TOP_P=1.0 TOP_K=0`. On sudoku (2026-12-06), Qwen had no right encoding after more than 20 minutes: its hidden reasoning was long, and some answers came back empty after 7 minutes or more. gpt-oss:120b solved 4/4 instances in 15 minutes. gpt-oss also answers empty at times, but after 10–70 s.
- **Time.** The target is about 20 minutes per problem on average, with no hard limit: a problem can take longer, and the round always ends with an encoding. The first run of the 9 problems on gpt-oss:120b (2026-12-06) took 51 minutes on ball_sort (0/10, 355 LLM calls, 1.8 M tokens) and 55 minutes on buttons_and_scissors (0/10, 265 calls) before it was restarted with the changes of §3 (templates without their wrapping) and §8 (the encoding kept).

---

## 13. Configuration

| setting | default | effect |
|---|---|---|
| `--votes` | 3 | asks of the vote on the plans |
| `--workers` | the LLM of the settings | servers and strategy |
| `DIRECT_ATTEMPTS` | 3 | attempts of the direct encoding, then the decomposition |
| `MAX_ATTEMPTS` | 5 | attempts of a subtask and of the final encoding |
| `HIDE_TEMPLATES` | (none) | templates the agent neither sees (search, PLAN) nor applies (a run or a clingo call that applies one does not run): names or glob patterns, comma-separated; a folder adds its own in `.hide_templates` |
| `DECOMPOSER_RETRIES` | 3 | decompositions asked again when one cannot be read or its wiring has issues |
| `ERROR_FIXES` | 3 | clingo-error fixes in a row |
| `DECOMPOSER_REVIEWS` | 3 | checker rounds (0: no checker) |
| `PLAN_TEMPLATES` | 8 | templates closest to the problem (or subtask) shown in PLAN, besides those its searches found |
| `TOOL_CALLS` | 12 | tool calls in one step (only a new plan starts the count again) before only the answer can be written |
| `PLANS` | 3 | plans written from one analysis, each with its seed; a vote chooses the best |
| `DECOMPOSE_FROM` | 4 | difficulty (1-5) of the direct plan from which it decomposes at once; 6: never |
| `DECOMPOSE` | on | off: never decomposes (no difficulty vote; STOP after `DIRECT_ATTEMPTS`) |
| `ADAPTIVE` | off | on: every turn of the agent reasons at `THINK`, as the model wants, without `MAX_TOKENS`; no `think` tool; ANALYZE and PLAN read only, in plain words, with a system prompt without ASP; ASP comes in the task of a code step |
| `CLINGO_RULES` | on | a clingo error comes with the rules of the clingo reminder it breaks (patterns, then the embedder); `off`: none (the whole reminder is in WRITE only) |
| `CLINGO_RULES_CLOSE` | 0.65 | the least cosine of a rule the embedder gives to an error no pattern matches |
| `LIBRARY_SUPPLEMENTARY` | on | the supplementary templates (`@lib/`) in the library; `off`: dumbo-asp's only |
| `MAX_TOKENS` | 8192 | tokens of one LLM answer, reasoning included (0: no limit) |
| `RESULT_CHARS` / `CAT_CHARS` | 6000 / 20000 | a tool result is cut at this length / `cat` gives a file whole up to this |
| `TOOL_GROUND` / `TOOL_SOLVE` | 30 / 30 | seconds of grounding / of solving of the tool `clingo` |
| `THINK` / `TEMPERATURE` / `TOP_P` / `TOP_K` / `SEED` | `true` / 0.6 / 0.95 / 20 / 0 | reasoning of the decomposer, checker and test generator (the agent reasons only with `think`); sampling |
| `VOTE_THINK` | `low` | reasoning of the votes (best plan, difficulty): `low` keeps gpt-oss's short; `false`: none |
| `NUM_CTX` | 131072 | context size of Ollama, in tokens (qwen3.8:27b: up to 262144, in 17 GB of VRAM) |
| `LLM_TIMEOUT` | 600 | seconds per LLM call |

Every variable is read where it is used, as `env("NAME", default)  # meaning`, and those of the LLM in one table of the LLM layer (variable, default, meaning). The console's `help` lists them all from the code: `NAME=default  meaning`, one per line; `env` shows the value each one has for the next command and where it comes from.
