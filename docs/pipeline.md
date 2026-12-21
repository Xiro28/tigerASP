# tigerASP v4: how the agent is implemented

This document follows one command of the agent from the problem text to a scored encoding, step by step. For each step it shows what the LLM receives, the exact form of its answer, and what the code derives, saves and checks. The excerpts come from real runs of `qwen3.8:27b` on 6 December 2026, unless dated otherwise.

Version 1 was a fixed pipeline of modules: decomposer, writers, composer. In version 2 one agent does every step, and the modules it keeps are the decomposer with its checker and the test generator. Version 3 (9 December 2026) keeps the steps of version 2 and writes them as one loop: every message of the model is a JSON call with the step it wants next (§3, "The loop and next_step"). Version 4 (11 December 2026) runs the same steps on a state machine whose moves are written as tables (§3, "The state machine of the code"), and makes the flow simpler: after the plan of the whole problem a vote estimates its difficulty, and a hard problem is decomposed at once (§3, "The difficulty of the plan"); there is no vote on continuing the direct encoding (the code decomposes after `DIRECT_ATTEMPTS` wrong direct encodings, §5); and the round ends with the best encoding, the one right on the most instances (§5). Since 18 December 2026 there is no decomposition of the whole problem and no vote: one plan, the encoding written directly, and DECOMPOSE only on the portion of an encoding whose grounding takes too long, the rest left as it is (§6).

---

## 1. Principles

- **One agent, one folder.** An LLM with tools works in the folder of one problem. The folder is its only state: every step starts a **new conversation** whose first user message is the list of the folder's files (with sizes) followed by the task of the step. Nothing is carried from one step to the next except files.
- **Deterministic tools.** The model gives only contents: a path, a file's text, keywords, code. The code runs the commands, so there is no command line to get wrong.
- **Failures are counted, errors are not.** A clingo error (syntax, unsafe variable, a grounding that never ends) is fixed at once and is not an attempt. An encoding that runs and gives wrong results is an attempt, and every later task is told the list of attempts.
- **Decisions are structured.** Every message is a JSON object constrained by a schema, never parsed from prose; the moves after a run are the code's, from the run.
- **Decompose only what explodes.** The encoding is written whole. When its grounding takes too long, the code takes out the rules that make most of the ground rules, with what they read and what the rest needs of them; the agent rewrites that portion alone, and the rest stays.

---

## 2. The folder

The folder holds the inputs, which the agent can never write, and the artifacts, which only the framework writes:

| artifact | form |
|---|---|
| problem text, instances, expected outputs | the input; an expected output is `UNSAT` or the atoms of the solution; in a benchmark folder the contest's checker judges instead |
| encodings | numbered from 1, each with its step, phase (`direct`), state (§3), strategy, conversation, templates applied, and the portion it rewrites (DECOMPOSE) |
| runs | per encoding and instance: outcome, errors, seconds of grounding and of solving, ground rules, ground rules by origin |
| failures | `[{"id": "F1", "phase": "direct", "encoding": 1, "text": "encoding 1, <strategy> -> <what went wrong>"}]` |
| portions | per portion decomposed: the encoding it comes from, the instances, the heaviest rules, its lines and code, what it reads and defines (§6) |
| votes, subtasks, templates | only in folders of versions before 2026-12-18: the votes, the decomposition of the whole problem and the templates of its subtasks |
| conversations, history | every conversation in order, and every command and action; the agent does not see them |

The agent can write files of its own, such as notes or test facts, with the `echo` tool. Its plan (§3, PLAN) is saved among its notes. A write to an input or to an artifact is refused with the reason. In the first real run the agent wrote its encoding into the encodings folder during the analysis, which shifted the numbering; since then the encodings are saved only from its answers.

---

## 3. The conversation of a step

**Messages.** The system prompt describes the tools and how to apply templates. The clingo reminder is in the messages of WRITE, DEBUG and GROUND (from 2026-12-16 to 2026-12-19 in WRITE only; before, in every system prompt, votes included: 5,350 of its 10,000 characters); with the shared history it leaves with the instructions of the step once the step ends (until 2026-12-20 FIX also got the rules an error breaks, §5). Why DEBUG and GROUND too: a wrong result is not a clingo error, so it brings no rule, and the step that looks for its cause did not see the reminder. On 2026-12-19 (v4l, hashi) DEBUG fixed lowercase variables and shortened the degree sum to `#sum{ N : bridge(R,C,R2,C2,N) ; N : bridge(R2,C2,R,C,N) }`: two single bridges are one tuple `(1)` and count once, every instance was UNSAT, and four more DEBUG encodings went by (one fixed a known solution and the degree constraint alone, still UNSAT) before a `#count` of the 1- and 2-bridges worked around it; the rule "equal tuples count once" is in the reminder. Claude Code on the same problem read the reminder at the start and wrote `#sum{ N,R1,C1,R2,C2 : ... }` at once. The reminder says that `,` and `;` both separate the literals of a body (the expanded templates are written with `;`): on 2026-12-09 (v3k, ball_sort) gemma4:31b read the template of S3, whose tests passed, and concluded it was "fundamentally broken because it uses semicolons (`;`) instead of commas". The user message is:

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

**The loop and next_step.** Every message of the model, a tool call or the answer, holds `next_step`: one of `ANALYZE`, `PLAN`, `WRITE`, `FIX`, `DEBUG`, `GROUND`, `DECOMPOSE`, `DONE`, the step that follows it. This is gemma4:31b on laia-3, 2026-12-09, at the first turn of ANALYZE:

```
{"tool": "cat", "next_step": "ANALYZE", "path": "problem.md"}
```

The model proposes the step and the code corrects it:

- **A tool call** whose `next_step` is another step of work moves the conversation to that step. The next message is the task of the new step, with its procedure. The schema of each turn allows only the steps that can follow:

  | step | messages | `next_step` |
  |---|---|---|
  | `ANALYZE` | commands only: `cat`, `grep`, `echo` (no answer) | `ANALYZE`, `PLAN` |
  | `PLAN` | commands, or the answer with the plan | `PLAN` |
  | `WRITE`, `FIX` (no failed attempt yet) | commands, or the answer with the code | `WRITE`, `FIX`, `DONE` |
  | `WRITE`, `FIX` (after a failed attempt), `DEBUG`, `GROUND` | commands, or the answer with the code | `WRITE`, `FIX`, `DEBUG`, `GROUND`, `DONE` |
  | `DECOMPOSE` | commands, or the answer with the new rules of the portion | `DECOMPOSE`, `DONE` |

  The model stays in `ANALYZE` as long as it names it and moves to `PLAN` when it says so; after `TOOL_CALLS` (12) commands the code moves it. After the plan it never goes back to `ANALYZE` (the code ignores such a move too). In `ANALYZE` the model only reads (`cat`, `grep`, `echo`) and reasons in plain words, without code. Why: in the runs of 2026-12-09 without cache (v3h, ball_sort), both models, then with a `think` tool, worked out the whole encoding in ANALYZE, cut at 8192 tokens (gemma4:31b once in 4 minutes, qwen3.8:27b twice), before any plan. `DONE` on a tool call does not move: only a right run is done. `DEBUG` and `GROUND` are offered only once the code has a failed attempt (or the step is one of them): before, there is nothing wrong to debug. Why: on 2026-12-09 (v3g, ball_sort) gemma4:31b moved WRITE → DEBUG → WRITE → DEBUG for minutes without writing an encoding. `DECOMPOSE` is never the model's move: the code chooses it after a run (§6).
- **The answer** ends the conversation. Its code is saved and run, and the run decides the step that follows, whatever `next_step` says: a code that does not run goes to `FIX` (an answer without code to `WRITE`, with another seed); a right one to `DONE`; a wrong one is an attempt, and goes to `DEBUG`, to `GROUND` when an instance's solving takes too long, or to `DECOMPOSE` when its grounding does (§6). After `MAX_ATTEMPTS` (10) failed attempts, or one wrong run of the command `code`, it moves to `STOP`.

**The state machine of the code.** The moves above are two tables, and a small state machine runs them: each state has an action and the states it may go to, and a move to any other state is an error, not a silent change. The model's moves inside a conversation:

| state | the model may name |
|---|---|
| `ANALYZE` | `ANALYZE`, `PLAN` |
| `PLAN` | `PLAN` |
| `CODE` (`WRITE`, `FIX`, no failed attempt yet) | `WRITE`, `FIX`, `DONE` |
| `CODE AFTER A FAILURE` | `WRITE`, `FIX`, `DEBUG`, `GROUND`, `DONE` |
| `DECOMPOSE` | `DECOMPOSE`, `DONE` |

The code's moves after a run: from `PLAN` to a state of the code; from `WRITE`, `FIX`, `DEBUG`, `GROUND` or `DECOMPOSE` to one of them again, or to an end: `DONE` (right) or `STOP` (the attempts are over). Why: in version 3 these moves were nested loops with flags and three votes (write directly, continue fixing, best plan), and a run could be read only by following the loops. Until 2026-12-18 `DECOMPOSE` was an end of the direct encoding (the decomposition of the whole problem followed), and a subtask and the final encoding ran on the same machine.

Each step is an event; a move made by the model reads `direct: PLAN (the model moved)`.

**The history and the plan.** ANALYZE and PLAN are one conversation. In ANALYZE the history fills with what the model reads, and in PLAN it is still there. The answer of PLAN is the plan, `{"tool": "answer", "next_step": "PLAN", "plan": "## Input\n..."}`.

**One plan.** ANALYZE and PLAN are one conversation, and its answer is the plan. An answer without a plan does not count: the plan is asked again from the same analysis, with another seed, up to `ERROR_FIXES` (3) more times (`<n>_direct_plan_1.json`, `_plan_2.json`, ...; the event `direct: PLAN (plan 2)`). Until 2026-12-18 `PLANS` (3) plans went on from one analysis, each with its seed and asked to differ from the one before, and a vote (`{"best": N}`, `VOTES` asks with short reasoning) chose the best. Why removed: in the benchmarks of 2026-12-18 the plans were written with `PLANS=1`, so the vote never ran.

The code writes the plan in `notes/direct.md`. Then the history is reset: WRITE starts from the system prompt and one message with the files, the task of the step, the plan and what WRITE asks. Since 2026-12-16 the later code steps on the same piece (WRITE, FIX, DEBUG, GROUND) share one compact history: the system prompt once, then for each finished step its subject (the first with the plan; after a run, the clingo error or the report of the wrong instances) and the answer it gave (its code). The instructions of a finished step and its tool calls are left out. The step under way adds the files as they are now, its subject and what it asks. A new plan starts a new history. The first step starts with the plan:

```
Your plan (saved in notes/direct.md): follow it.
## Input
...
```

**The difficulty of the plan** (until 2026-12-18). After the plan of the whole problem, a vote estimated how hard its encoding was to get right in one piece (`{"difficulty": 1..5}`, `VOTES` asks), and from `DECOMPOSE_FROM` (4) the problem was decomposed at once. With `DECOMPOSE_FROM=5` in the benchmarks of v4j and v4k no problem reached it (hot_pots, hashi, fortress [3, 3, 3]; slant [4, 3, 4]): the vote cost three calls per run and decided nothing. It is gone with the decomposition of the whole problem.

After the plan there is no way back to ANALYZE: the model goes on with the code. The conversation of ANALYZE and PLAN is saved apart (`<n>_direct_plan_<k>.json`), so the reset loses nothing on the page.

Why: on 2026-12-09 gemma4:31b, implementing a subtask of ball_sort, ran clingo with `"next_step": "ANALYZE"` right after the reset, wrote the same plan again and moved to WRITE. The reset gave the same history as before, the cache gave the same answer, and the count started again at every move: 2,200 rounds and 8,800 turns in 90 minutes, until the run was stopped. With the reset only on a new plan, gemma4:31b went back to ANALYZE and wrote a new plan for subtask S1 every few minutes, and never wrote its code. The plan was then a file the model wrote with `echo` during ANALYZE, and the choice between WRITE and DECOMPOSE its own `next_step`; now the plan is an answer of its own step.

**The failures stay until the new plan.** The task of every step lists the failed attempts of its code (`Attempts done: 2. List of failures since your last plan:`), those after the last plan. A new plan drops the failures before it.

**Tool turns.** Each message of the agent is one JSON object: the call of one tool, or its answer (below, "Tool calls as JSON"). The LLM calls tools until it writes the answer, for at most `TOOL_CALLS` (12) calls. Then one more turn is sent, with the message:

```
You reached the limit of tool calls: answer now, with "tool": "answer", with what you have.
```

In that turn the schema allows only the answer. A tool result is cut at 6,000 characters (`cat` excepted).

**Reasoning.** Every turn of the agent, ANALYZE included, is sent with reasoning on at the level of `THINK` (on when it is not a level), and the model reasons as much as it wants, as Claude Code's adaptive thinking (`thinking: {"type": "adaptive"}`, `effort: high`), which Ollama turns into reasoning on for `/api/chat`. A turn has no limit of tokens: `MAX_TOKENS` is 0 by default, and only `LLM_TIMEOUT` (600 s) bounds it. The reasoning is kept in the saved conversation, where the page shows it, and never sent to the LLM again.

The system prompt says nothing of ASP: an agent that solves problems in a folder, the steps, and the tools `cat`, `grep`, `echo`, with "A step that writes code gives you more tools, in its task." ANALYZE has only those tools; PLAN has them and `search_templates` described without ASP: "Search a library of tested pieces of code, each solving a part that many problems share (a path through a graph, one value for each element, a count within bounds): give keywords of the part of the problem, comma separated; it returns the closest pieces, with their name, what each solves, what it reads and what it gives. A plan may use one of them for a part of the problem, by its name." Its result is the catalogue alone, without how a template is applied; the section `## Plan` names the pieces it will use, and a plan that names one brings the procedure for applying a template into WRITE. ANALYZE and PLAN say: "Here you reason and write in plain words, as a person explains the problem: what the input says, what the solution chooses, what follows from it, what is forbidden. Do not write code, not even in your reasoning (say each rule in words), and do not work out the solution; the code is written in WRITE." ASP comes in the task of every step that writes code (WRITE, FIX, DEBUG, GROUND, DECOMPOSE): "The code is Answer Set Programming (ASP), for clingo. In this step you also have these tools:", `clingo` and `search_templates`, then the rules on templates and code.

Why, and what came before. From 2026-12-18 to 2026-12-20 this was the setting `ADAPTIVE=on` (every bench of docs/v6.md ran with it); the flag and its other side were then removed. With `ADAPTIVE=off` the turns did not reason (`think: false`), every call had `num_predict` = `MAX_TOKENS` (8192), the system prompt held ASP and all the tools, and the agent reasoned only by calling a tool `think`: the conversation so far plus a question, with reasoning on and no tools, whose conclusions were the tool result. The limit of 8192 came from the runs of 2026-12-09 (v3f, ball_sort): 95% of the calls stayed under 4,000 tokens, and the few over 8,000 took hours and gave nothing (gemma4:31b repeated "I'm done. Wait, one more thing" for 48,551 tokens, twice; qwen3.8:27b reasoned 92,005 characters in circles in DEBUG). The limit was lifted because in the first bench with reasoning in every turn (v4h, 2026-12-18), on slant, 65 turns were cut at 8192 tokens after 16-26k characters of reasoning and came back empty. The `think` tool went because in v4c 85% of its results were unusable: cut at 8192 tokens (46%), or a JSON tool call instead of conclusions (39%). In v4i, with the plain-words sentence alone and a system prompt on ASP and templates, ANALYZE on hot_pots reasoned 22-23k characters writing 43-55 rules before a search of templates; hence a system prompt without ASP.

Until 2026-12-18 the decomposer, its checker and the test generator reasoned as `THINK` says, and the votes at `VOTE_THINK` (low). Until 2026-12-11 the votes did not reason (`think: false`), because on 2026-12-09 (v3j, ball_sort) gemma4:31b reasoned 10 minutes on the vote between writing directly and decomposing (removed in version 4); two of its three answers were cut at 8192 tokens and came back empty, an empty vote counts as `false`, and the run decomposed on the one readable vote, `true`. But gpt-oss cannot turn reasoning off: told `false`, it reasons at its default level, and on 2026-12-11 (ball_sort) one difficulty vote of three reasoned 8192 tokens and came back empty. With `low` its three votes answered ([5, 4, 4]). `low` turns reasoning on for qwen3, which with `false` did not reason.

**Repeated calls.** A call identical to an earlier one in the step runs again and gets its normal result. Until 2026-12-16 it was not run when no file was written since, and its result was "Not run: you made this same call before (and no file changed since), so its result is the same as above. Change the code or the arguments, or answer."; in v4c and v4cfreeze that reply came 121 times in 395 conversations, and the model still repeated the same call up to 9 times in a row. `TOOL_CALLS` bounds the calls of a step. A file read again with `cat` in the same step starts its result with how many times the step has read it: "(you have read this file 3 times in this step)". Since 2026-12-21 (branch `ast`) a file read in ANALYZE is out of reach. The JSON schema of each turn, which the grammar of Ollama enforces, gives the `path` of `cat` only the files not read yet (an `enum`), and the `path` of `grep` only `""` (all files), the folders and the files not read yet. Once every file is read, `cat` is not among the tools of the turn. A call that comes anyway (a native tool call) is not run: it answers "Not read: you have already read instances/c10.lp in this step, and its text is above in this conversation. In ANALYZE each file is read once: read another file, or move to PLAN.", with the checklist, and counts towards `TOOL_CALLS`. The other steps read a file again, with the counter. Why: in the first run of branch `ast`, on hashi, ANALYZE read the same instance 9 times in a row and reached PLAN only through the limit of 12 calls. Every `cat` result ends with a checklist of the files of the folder as they are then, each marked `[x]` when the step has already read it with `cat` (its text is above in the conversation) or `[ ]`:

```
Files read in this step ([x]: its text is above, do not read it again):
[x] instances/c1.lp
[ ] instances/c10.lp
[x] instances/example.lp
[x] problem.md
```

It was added after the v4j run of pipes, where ANALYZE read `instances/c1.lp` five times and the problem twice, writing the same summary each time, until `TOOL_CALLS` moved it to PLAN.

**Adapting templates.** The result of `search_templates` ends with a note: a template whose predicates have other arguments (a pair `(R,C)` where the problem has `R,C`) still applies, with conversion rules before the application (`rel((D,X),(D,Y)) :- contact(D,X,Y).`) and after it (`linked(D,X,Y) :- tc((D,X),(D,Y)).`). On sudoku the agent judged `@dumbo/Sudoku` unusable for that reason and wrote its own encoding, with syntax errors. Three conversion rules make the template right on all three instances:

```asp
size(N) :- subgrid(K), N = K*K.
value(1..N) :- size(N).
given((R,C),V) :- clue(R,C,V).
__apply_template__("@dumbo/Sudoku", (clue, given), (assign, cell)).
assign(R,C,V) :- cell((R,C),V).
```

These lines are the sudoku encoding: until 2026-12-20 the procedure of applying a template showed them as its example of
conversion rules, and the note of `search_templates` the same shape. Both now use a pair no problem of the benchmark has:
a relation per day, closed day by day with `@dumbo/transitive closure`:

```asp
rel((D,X),(D,Y)) :- contact(D,X,Y).
__apply_template__("@dumbo/transitive closure", (relation, rel), (closure, tc)).
linked(D,X,Y) :- tc((D,X),(D,Y)).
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

**Only the folder.** The tools read and write only the folder, and never its hidden files (the checker's pointer, the hidden templates): `cat` and `grep` say "there is no file" for them, also when the path names one. Code with `#include` or `#script` (outside its comments) does not run, in the clingo tool or as an encoding: "#include is not allowed: the code is ASP rules alone (the framework adds the facts of the instance); write the rules here instead". Since 2026-12-20; before, `grep` with an explicit path read a hidden file and an `#include` could read any file. In the saved runs no tool call reached outside the folder.

**Whole files.** `cat` gives a file whole, up to 20,000 characters (about 6,000 tokens). Only a large instance is longer: the largest of the benchmarks has 196,530 characters, the median 354. `cat` then gives its first lines, cut at a line, and says how long the file is:

```
p(2345).
... (cut: the file has 5000 lines and 43892 characters, these are the first 2345; read the rest with grep)
```

Before 2026-12-09, `cat` gave a file in blocks of 80 lines and 3,000 characters, and a `next_block` tool gave the next one. In the runs of 2026-12-07 and 2026-12-08, 308 of 2,731 `cat` calls came cut: 195 were the agent's own notes (`notes/`, whose last section is the Plan), 37 encodings, 31 runs. After 89 of them the agent did not call `next_block` and went on from the first block only.

Before running, `clingo` expands every `__apply_template__` call of the library (`@dumbo/<name>`, `@lib/<name>`) with dumbo-asp. Until 2026-12-18 it also expanded the templates of the folder's subtasks (`tiger/S1`, ...), which `cat` showed without the lines the framework wrapped them in. A tool run stops after 30 s of grounding and 30 s of solving.

**The procedures of the steps.** Each step that writes code has a procedure for its kind of work in ASP, written in the message of the step (not in the system prompt: a conversation can move from one step to another, and the message of the new step brings its procedure). There are six, all general (for any problem, never for one kind of problem):

| procedure | step | what it holds |
|---|---|---|
| write | WRITE | the method from the text to the rules: input, output, choices, derived predicates, conditions, optimum, show, check |
| templates | WRITE when the plan names a template of the library; FIX of an error in a template call | how to call a template, rename its predicates, convert their arguments, check it |
| fix | FIX | each clingo message (unsafe variables, an aggregate added to, a disjunction in a body, `;` in an aggregate) with the wrong line and its rewrite |
| debug | DEBUG | from the smallest wrong instance to the rule at fault |
| ground | GROUND | from the run's heaviest rules to a smaller grounding |
| decompose | DECOMPOSE | from the portion's rules, what it reads and defines, to smaller parts with helpers of their own, tried in the rest of the encoding |

For example, the procedure of FIX:

```
Fixing a clingo error, step by step:
1. Find the rule: the error gives its line in your encoding, or the template it is in. Read the whole rule.
...
"syntax error, unexpected #count" (or unexpected + next to an aggregate): an aggregate is not a number you can add
to, and an aggregate cannot hold another one. Assign it to a variable first:
    busy(W,B) :- worker(W), B = 1 + #count{ J : job_of(W,J) }.  wrong
    busy(W,B) :- worker(W), N = #count{ J : job_of(W,J) }, B = N + 1.
```

The cases are the errors of the runs of 2026-12-06 and 2026-12-07. Until 2026-12-20 their examples were the failing
lines themselves, rules of ball_sort and water_sort (`bottle(1..N) :- bottles(F,E), N = F+E.`, the height and the top
of a bottle, no move from an empty bottle) and sudoku's input `subgrid(K)`: pieces of the solutions of benchmark
problems, shown to every FIX. Since then every example of the procedures, of the clingo reminder and of the note on
adapting templates is written on a domain no problem uses (jobs, machines, shifts), with the same rule and the same
error: none of their predicates occurs in the text, the instances or the output of the 36 problems. Every example was
run with clingo: the wrong one gives the error the procedure names, and the rewrite runs. In the gpt-oss runs, for example, centered_door tried `Size = 1 + #count{...}`, `#count{...} + 1` and `(#count{...})` in turn, and ball_sort wrote disjunctions `(A ; B)` in bodies.

Until 2026-12-09 the procedures were skills: files with a one-line description, listed in the system prompt, which the model could read with a tool `read_skill`, as in OpenClaw (`<available_skills>`, loaded with `skills_read`). The task of each step already held the whole procedure; the list and the tool were left over, and the model read in ANALYZE a procedure its step would give (gemma4:31b, `read_skill write-encoding`, 2026-12-09). Now the procedures are only in the steps. A first set also had procedures for one kind of problem (`state-over-steps`, `graph-connectivity`): they were dropped, and their content is now a case of the procedure of WRITE (a sequence is one more argument of a choice; reachability is recursion on atoms).

**The state machine.** With the skills only listed, the first encoding steps of gpt-oss:120b and qwen3.5:122b on ball_sort read none (2026-12-07). Naming the skill in the task did not change gpt-oss, which wrote two encodings without reading it. So every step that writes code is now a state that the code chooses, and the task holds the whole procedure of that state, not its name:

| state | when the code enters it | conversation | procedure in the task | counts as an attempt |
|---|---|---|---|---|
| ANALYZE | there is no plan yet | new | none | no |
| PLAN | the model moves to it from ANALYZE (or `TOOL_CALLS` commands of ANALYZE) | the same | none: the plan's sections | no |
| WRITE | after the plan; or from the plan, when the last encoding did not run or had no code | the shared history | write (templates when the plan names a template of the library) | no |
| FIX | clingo or dumbo-asp error; new rules of a portion that cannot take its place | the shared history | fix; templates for a template call; both for an error inside a template's rules | no (`ERROR_FIXES` in a row) |
| DEBUG | wrong results | the shared history | debug | yes |
| GROUND | an instance whose solving takes too long (or its grounding, when no portion can be taken out) | the shared history | ground (plus debug when other instances are wrong too) | yes |
| DECOMPOSE | an instance whose grounding takes too long, and a portion of the encoding's own rules (§6) | new, on the portion | decompose | yes |
| DONE | right; tests pass | none | none | – |

ANALYZE ends its task with this message:

```
This is the step ANALYZE: read what you need to understand the problem, its input and its output (cat, grep), without
working out the solution. Each message is one command: with "next_step": "ANALYZE" you stay in this step. As soon as
you understand the input (what each fact says) and the output (what the solution must show), move on with
"next_step": "PLAN".
Here you reason and write in plain words, as a person explains the problem: ...
```

Why "as soon as": in the runs of 2026-12-09, in ANALYZE, gemma4:31b and qwen3.8:27b (then with a `think` tool) worked out the whole encoding in their reasoning (gemma4:31b 11,500 tokens in 7 minutes, qwen3.8:27b 17,800 tokens in 6 minutes) before any plan.

When the model moves to PLAN, the next message is:

```
This is the step PLAN: write your plan, in these sections, each under its own heading:
## Input
...
## Plan
the parts of the code in the order you will write them, the pieces of the library you will use (by name, each with
the part of the problem it solves and what of the problem it reads and gives), and how you will check it.
Here you reason and write in plain words, ...
A part that many problems share may already be solved by a tested piece of code of the library: you can search it
with this tool, and name in the plan the pieces you will use (the code that uses them is written in WRITE):
- search_templates: Search a library of tested pieces of code, ...
You can still read what you need. Then answer, with "tool": "answer", "next_step": "PLAN" and "plan": the sections.
The plan is saved in notes/direct.md, and every later step on this code starts from it.
```

The sections are an instruction: the code does not check them. Until 2026-12-20 (without `ADAPTIVE`), the message of PLAN held, in the form `search_templates` gives, the templates the searches of the conversation found, then the 8 (`PLAN_TEMPLATES`) closest to the text of the problem. From 2026-12-11 to 2026-12-15 it held the whole library, so that the plan did not depend on the keywords of a search (on 2026-12-11, ball_sort, gpt-oss:20b, ANALYZE searched "stack, move, planning, ball sort" up to nine times); with the supplementary templates the library grew to 77, about 21,000 characters of the 22,000 of the message of PLAN (graeco_latin, v4d), while the kept encodings of v4c and v4cfreeze applied 5 library templates in all. On graeco_latin ANALYZE had already found `@dumbo/Graeco-Latin squares` with its own search, then spent 5 calls trying to read its code with `cat` and `grep`: the result of `search_templates` in a code step now says that a template is applied, not read. WRITE starts from the task and the plan (above), followed by:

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
- what the step is about: the task of the encoding, with the last code and its run, or the clingo error;
- the plan;
- what the state asks, before the same procedure block and answer format:

| state | what it asks |
|---|---|
| FIX | "Fix the error, changing only what it needs" |
| DEBUG | "Find the rule at fault and fix it: the code must be right on every case" |
| GROUND | "Make its grounding smaller and its solving faster, and fix what is wrong: it must be right, and in time, on every case" |
| DECOMPOSE | "Rewrite only the rules of the portion above, so that they ground far less with the same meaning" |

`notes/` stays the agent's own folder, which `echo` can write. The plan is one of its notes, and a later step may update it.

**The code chooses the first state from the folder.**
- ANALYZE and PLAN when there is no plan;
- else DECOMPOSE, GROUND or DEBUG when the last encoding ran with wrong results (as after a run);
- else WRITE.

Inside a step, a clingo error leads to FIX, and an answer without code to WRITE again.

**A seed for each conversation.** Every conversation on the code has a seed of its own: the seed + the number of encodings written before (an answer without code writes one too). So every fix, and every answer asked again, is sampled anew, while the calls inside one conversation keep one seed (and the cache finds them again). Before, every FIX, DEBUG and GROUND had the same seed, and only an answer without code changed it (+100).

Each transition is an event `{"kind": "state", "text": "direct: PLAN (the model moved)", "state": "PLAN", "where": "direct"}`. Each encoding saves the state that wrote it.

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

The answer has the fields of the step: `plan` for PLAN, `strategy` and `code` for a step that writes code (in DECOMPOSE the code is only the new rules of the portion). The system prompt says the format and the steps, and lists the tools as text:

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

The text fields of the schema have no length bound. Until 2026-12-15 the schema set `"maxLength": 2048` on every text field and the system prompt said "Every text field of a message holds at most 2048 characters (a longer one is cut)"; it was never applied. Ollama 0.40.11 applies `maxLength` only up to 2000 and silently ignores a larger value: on qwen3.8:27b, asked for a long story, a bound of 2000 gave 2000 characters, 2001 and 2048 gave 6,411. Where it does apply, the string is cut mid-word and ends in garbage (`connoeur.而` with a bound of 50). In v4c, 20 of 138 codes were longer than 2048 characters (at most 3,972) and none was cut; plans reached 9,612 characters and `think` questions 27,595. What bounds a message is `LLM_TIMEOUT` (600 s), and `MAX_TOKENS` when set (until 2026-12-20, without `ADAPTIVE`, 8192 tokens, reasoning included). Since 2026-12-16 the system prompt asks for brevity without a number and without a cut: "Be brief: keep code, notes and arguments compact, with only what the step needs."

The runaway messages that the bound was meant to stop: In the run of 2026-12-09 before version 3, qwen3.8:27b wrote one message of 59,564 tokens in 23 minutes on ball_sort, code inside a string that kept going, and gemma4:31b reasoned 38,944 tokens in one `think` (25 minutes); in 28 minutes neither wrote an encoding. In version 3 before the bound, about 5 of 8 hours of qwen3.8:27b went into messages cut by the 1800 s timeout.

A message that is not one JSON object (cut by the 1800 s timeout) runs nothing. The next message says: "Your message could not be read as one JSON object (it was cut): nothing ran. Write it again, shorter." The turn counts among the `TOOL_CALLS`.

Why: with the server's tool calls, Ollama parsed each call itself. A call that never closed came back empty after up to 70,000 tokens (qwen3.8:27b and gemma4:31b, 2026-12-07 and 2026-12-08), or ran into the timeout (gemma4:31b: 29 timeouts on 2 problems), or came back as a server error (next paragraph). Under the grammar, the message is text the server streams as it comes.

**A tool call the server cannot read.** This held for the roles that used the server's tool calls (the decomposer, with `search_templates`, until 2026-12-18; no role uses them now, and the LLM layer still reads such an error). Ollama parses a tool call itself. When the JSON is broken, the stream ends with an error instead of the call:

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

**Decisions.** Until 2026-12-18 the choice of the subtasks and the blame were conversations of the loop with their own answer fields (`implement`, `subtask`), and the votes calls with a schema of one integer. They are gone with the decomposition of the whole problem.

---

## 4. Analysis

**The plan as a spec (branch `decomposition`, 2026-12-20).** PLAN answers a spec under the JSON schema: `predicates` (name, the kind of object of each argument, role `input`/`output`/`aux`, meaning, `defined_by`), `requirements` (`R1`, `R2`, ..., kind `choice`/`derived`/`constraint`/`optimize`/`show`, text in plain words with the predicate names, and `piece`, the library template that does it whole, or empty) and `notes`. The format is that of the spec decomposer of the Agentic ASP Solver. The framework checks it without the LLM: the inputs are the predicates of the instances' facts (read with clingo) and only those; the outputs include those of the `.expected` files, when there are atoms; every output and aux is defined by a `choice` or `derived` requirement whose text names it; every output is shown; every aux is used by a requirement other than its definers; every `piece` is a template of the library. The issues go back to PLAN in the same conversation:

```
The framework checked your spec and found these issues:
- input edges/2 is not in the instances, which give edge/2, start/1
Answer again, with "tool": "answer", "next_step": "PLAN" and the whole spec, corrected.
```

up to 1 + `ERROR_FIXES` answers; then the last spec is kept with its issues. An empty message (reasoning and no answer, no tool call) is not kept: the same turn, under the same schema, is asked again at once with `think: false`, with the reasoning it did in a message ("You reasoned as follows, and then wrote no message: ... Write now the message that follows from this reasoning, as one JSON object, without reasoning again."), so that the answer follows from it and keeps it as its reasoning; it counts as one turn (not a tool call, not an attempt). Why: on 2026-12-20 two WRITE steps of ball_sort ended without code: the last, answer-only turn came back empty after 22 thousand tokens of reasoning, and in the second WRITE five turns in a row were empty. The plan is written as `notes/direct.md` (sections Predicates, Requirements, Notes) and `notes/spec.json`, and the conversation of ANALYZE and PLAN is kept in memory, so that a step on one part can go on from it without reading and planning again. WRITE writes one block per requirement, in the order of the spec, each opened by `% R<n>: <text>`; a requirement with a piece is that template's application. FIX, DEBUG and GROUND keep the blocks.

**The requirement at fault, and DECOMPOSE (branch `decomposition`).** After every wrong run the framework looks for the requirement at fault, only with what it runs (never with examples the model makes up), and saves it in the run (`blame`: requirements, how, evidence). *unsat*: an instance must have an answer set and the encoding has none; the constraints without which it has one (the runner's UNSAT causes) are in the blocks to blame. *expected*: an instance whose output is known (atoms in its `.expected`) is wrong; with that output forced (`__expected(a).` for each atom, and for each output predicate `:- p(X), not __expected(p(X)).` and `:- __expected(p(X)), not p(X).`), the constraints without which there is an answer set. *named*: neither applies (a checker judges the answers, or the encoding accepts the right output and gives another) and DEBUG wrote the encoding: the requirement DEBUG says it fixes, in the field `requirement` of its answer ("the requirement of your plan (R1, R2, ...) whose rules were wrong: the one this code fixes"), still wrong. *changed*: none of these; the blocks changed since the last wrong run, when they are at most half of them. DEBUG sees the evidence of the first two kinds under the report:

```
The framework looked for the requirement at fault (with clingo, on the instances):
- R2: its constraint #false :- reach(c). (line 5) rejects every answer set on instance i1; without it there is one
```

When the last two wrong runs since the plan (and since the last DECOMPOSE, its own run included) point to the same requirement, the code goes to DECOMPOSE on it: the in-context fix did not repair it. DECOMPOSE goes on from the conversation of ANALYZE and PLAN, kept in memory, so nothing is read or planned again; its message gives the evidence, the requirement, its block, what it reads and defines, and the report, and asks to write the requirement again alone ("Write the rules of this requirement again, alone, so that the encoding is right on every case"), trying it with clingo in the rest of the encoding on the instance of the evidence. The new rules take the place of the block (its mark line stays); rules that no longer define what the block defined are an error of that encoding. The part is saved in `parts/R<n>.lp`, the whole encoding runs again, and it is an attempt. Why: decomposing is useful to solve something simpler or to find a bug in something smaller, and only where the evidence points; a problem that is right at once, or after one DEBUG, is never decomposed.

**The encoding as blocks of rules in JSON (branch `ast`, 2026-12-21).** The model no longer answers ASP text. Each requirement of the spec is a block, and each rule of a block is one JSON object with a `type` (`rule`, `constraint`, `weak`, `show`, `template`) and its parts. A choice is a `rule` whose head is written as in ASP, bounds included, and whose body says for which cases. The literals are still ASP strings, so aggregates, comparisons and conditional literals need no syntax of their own:

```
{"type": "rule", "head": "1 { assign(T,H) : hour(H) } 1", "body": ["talk(T)"]}
    1 { assign(T,H) : hour(H) } 1 :- talk(T).
{"type": "weak", "head": "", "body": ["assign(T,H)", "late(H)"], "weight": "1", "priority": "1", "terms": ["T"]}
    :~ assign(T,H), late(H). [1@1, T]
{"type": "template", "head": "@lib/reachability", "body": [], "renames": [{"template": "link", "yours": "edge"}, ...]}
    __apply_template__("@lib/reachability", (link, edge), ...).
```

The fields come in the order a rule is read (`type`, `head`, `body`, then `weight`, `priority`, `terms`, `renames`), and `head` and `body` are required, empty when not needed. Why: the grammar writes the properties in the order of the schema, so a field skipped cannot be written after the ones that follow it. Until 2026-12-21 there was a `choice` type with the bounds in `lower` and `upper` after `body`; on hashi qwen wrote the bounds first (the order of ASP), so the body was left out or went into `terms`, and one block answered the same bodiless choice in every attempt, while its clingo tool calls wrote `0 { chosen(R1,C1,R2,C2) } 1 :- candidate(R1,C1,R2,C2).` right.

The framework renders the blocks twice:
- As the ASP that runs: one block per requirement, in the order of the spec, opened by `% R<n>: <text>`, so the blame reads it unchanged.
- As a controlled natural language, built from the predicates' meanings. PLAN now writes each meaning with the argument kinds, in order ("the Node is reached"), and the CNL replaces each kind with the argument: `reach(Y) :- reach(X), edge(X,Y).` reads as "the node Y is reached, when the node X is reached and there is an edge from the node X to the node Y."

The checker runs without the LLM and without the instances. For each rule:
- the fields of its type;
- clingo grounds the rule alone, without facts, which checks syntax and safety;
- the arity of each predicate against the spec.

For the block as a whole:
- it reads only the inputs and what earlier blocks define;
- it defines what the spec assigns to it, and no input or predicate of another block;
- each of its helpers has a name of its own.

Issues go back to the same conversation, up to `ERROR_FIXES` in a row.
- A rule with a clingo error still counts for the predicates it defines, so the checker reports no false missing definitions.
- An unsafe-variable error comes with the general rule: every variable occurs in a positive atom of the body; in a head that chooses, in the condition of its element or in the body.
- Issues left after the fixes do not send the block to SPLIT: it stays as it is, and the run of the whole encoding judges it.

Why: on 2026-12-21, on hashi, a block answered the same bodiless choice four times. Its message held only the raw clingo error plus four false issues, and the block went to SPLIT over a syntax error.

**BLOCK** writes the requirements one at a time, in order. After the checker passes, the blocks up to the new one run on every instance without optimization (`--opt-mode=ignore`):
- They must ground and solve within 30 s.
- An instance that has an answer set must keep one, with its expected output forced on the output predicates the blocks already define (`__expected` facts and two constraints per predicate).
- On UNSAT, the constraints without which there is an answer set name the block at fault:

```
- i1: UNSAT, output forced on reach/1; grounding 0.001 s, solving 0.001 s, 46 ground rules
  there is no answer set with the output the instance must give (reach/1); without these constraints there is one: #false :- reach(c). (line 6, R2)
```

This check finds blocks that are too strict, not blocks that are too loose; a loose block shows only when the whole encoding runs. A failed check goes back to the same conversation, with the rules of the block in CNL, up to `BLOCK_TRIES` (3) answers. A block whose check on the instances still fails, and only such a block, goes to SPLIT. A check that points only to earlier blocks lets the new block pass, and the whole run judges the earlier ones.

Two outcomes do not count against the new block (2026-12-21):
- A solving over `CHECK_SOLVE` (30 s) after a grounding in time: the instance is not judged, and the whole run (GROUND) judges it. A grounding over the time still fails. Why: on ball_sort the right goal constraint (every bottle empty or full of one colour) made the search on c9 take more than 30 s; it was tried three times and split twice, and the parts were still over the time.
- An instance where the blocks before it already fail: when the new block fails, the blocks before it run again, and the new block is judged only where they pass (an event names the instances excused). Why: on tile_them_all one wrong block (UNSAT on every instance, no constraint named) made every block after it fail, and right blocks were split, the show block too: R5, R5.1, R6, R6.1.

**One history for the blocks of a plan.** The first block goes on from the conversation of ANALYZE and the plan kept, so the problem and the instances the model read are still in its context; of PLAN only the answer kept stays (the plans before it, their issues and the tool calls of PLAN leave; SPLIT goes on from the same history); its message adds the files now, the subject, the plan and the task. When a block ends, the history keeps only its requirement (with the plan, the first time) and its last answer: the task, the tool calls and the checks leave. The next block goes on from there, with the files now, its subject (the blocks before it as they are now) and the task. In BLOCK, `cat` and `grep` cannot name a file read in ANALYZE or already in the block (the schema enum of ANALYZE). DEBUG and GROUND go on from the same history (the analysis, the plan kept, each block, each step on the encoding before), with the files now, the encoding as it is and the run in their message; `cat` and `grep` cannot name a file read in ANALYZE either. When one ends, the history keeps a line on the run it fixed ("Step DEBUG on encoding 1, which ran: wrong, ...") and its answer. Why DEBUG and GROUND too: on ball_sort GROUND, a fresh conversation, read problem.md and every instance again and gave five empty answers in a row (14,000 to 51,000 characters of reasoning each) in 20 minutes. A new plan starts a new history. Why: until 2026-12-21 each block was a fresh conversation. On the 16 validazione problems, 159 blocks made 825 BLOCK calls and read 9.1M prompt tokens (WRITE of v6g: 179 calls, 1.6M), and 164 of their 606 tool calls were `cat` of files already read, the problem and the instances first: every block analyzed the problem again.

**SPLIT** continues the conversation of ANALYZE and PLAN and is written in plain words. The model replaces the requirement with smaller ones (`R3.1`, `R3.2`, ...) plus the aux predicates they need. The predicates of the old requirement go to the new `choice`/`derived` requirements whose text names them. The merged spec is checked like a plan, plus checks on the part ids, at least two parts, and new predicates only. A split goes at most `MAX_DEPTH` (2) levels deep, and a requirement whose split fails is never split again.

When every requirement has a block, the whole encoding runs:
- A wrong run, or one that does not run, is an attempt and goes to DEBUG or GROUND.
- DEBUG and GROUND each start a fresh conversation, with the encoding block by block in ASP and in CNL. They answer only the blocks they change, plus the requirement they fix. A new id adds a requirement before the show requirements.
- When the last two wrong runs blame the same requirement, it goes to SPLIT.
- Each encoding also saves its spec and blocks (`encoding_K_blocks.json` next to it). When a change (DEBUG, GROUND, or the blocks after a SPLIT) is right on fewer instances than the encoding kept, the spec and the blocks go back to those of the kept one, and the next step starts from them: its subject says so ("Encoding 3, the last change, was right on fewer instances than encoding 2: the blocks above are back to those of encoding 2, and the run below is its run.") and shows the run of the kept encoding. Why: until 2026-12-21 only the encoding the round ends with was the best one; the blocks stayed as the worse change left them, and the next step fixed those.
- FIX, WRITE and DECOMPOSE are gone, along with the history the code steps shared.
- The tool `clingo` takes a file and code together, so the model can try its rules on top of the blocks written so far. The framework writes the encoding of the blocks so far (and its words) every time it saves the blocks, so the file is there when the next block starts. Why: until 2026-12-21 it was written only when the whole encoding ran; on hashi every block opened by asking for the missing file, one block tried its rules without the blocks before it, and one wrote the file itself. The fields of the tool come in the order they run (`path`, `code`, `instance`), all required and empty when not needed. Why: the grammar writes them in the order of the schema; with `code` before `path`, a call that began with the file could no longer add code, and on hashi a block repeated the same call without code 11 times.

Not yet run with a real model.

The first steps are ANALYZE and PLAN. The model reads the problem and the instances once, moves to PLAN when it knows enough, and writes one plan (§3). Then the encoding is written directly (§5). In version 2 the choice between writing directly and decomposing was a separate step with a JSON answer `{"decompose": bool, "why": ...}`; in version 3, the model's own `next_step` and later a vote; in version 4 until 2026-12-18, a vote on the difficulty of the plan and a bound on the wrong direct encodings. Now the whole problem is never decomposed (§6).

---

## 5. The encoding

**The task** of ANALYZE asks the agent to find the templates it needs with `search_templates`. The code then applies the ones that fit and writes what is missing (§3, the state machine). The later states do not ask to search. When the saved conversations of the earlier steps hold `search_templates` calls and no encoding applies a template of the library, their task says:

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

The fields are required, all strings. This is gemma4:31b on a short task (2026-12-09, outside a run), 85 tokens in 5 s:

```
{"strategy": "Assign exactly one of three colors to each node and constrain adjacent nodes to have different colors.",
 "code": "{ color(X, C) : C = 1..3 } = 1 :- node(X).\n:- edge(X, Y), color(X, C), color(Y, C)."}
```

Why: in the runs of 2026-12-07 and 2026-12-08, the answer that should hold the code often came empty or without code. qwen3.8:27b and gemma4:31b generated up to 70,000 tokens in one turn that the server never sent (0 characters of text or reasoning), or the call ran into the 1800 s timeout; qwen3-coder:30b answered in words, without the code block, in 14 of the 16 encodings of ball_sort. From 2026-12-09 to the JSON tool calls the same day, this answer was asked in one more turn without tools; now it is the last message of the step's own turns.

**What the code does with the answer:**

1. It saves the code as the next encoding, with its strategy and the templates it applies.
2. It expands the templates and runs the encoding on every instance of the folder: 30 s of grounding and 120 s of solving. A program that optimizes enumerates its optimal answer sets; any other enumerates up to 3.
3. It compares each answer with the expected output: `UNSAT`, the expected atoms projected on the output predicates, or the contest's checker on the first answer set. Expected atoms are the answer of the instance, not one of several: the program must give them and nothing else on the output predicates, as an expected `UNSAT` means no answer set. The run asks clingo for two answer sets projected on the output (optimal ones when it optimizes), and an encoding with another one is wrong, with the atoms it has more and less ("the expected output is the answer of this instance, but the program has more than one answer set on the output: ...: a condition of the problem is missing or too weak"). An instance with many answers comes with a judge instead of atoms: the contest's checker, or for minizinc_derby (many optimal orders) the check of the entertainment. The rule depends on what an expected output means, not on the problem or on how it is scored (since 2026-12-20; before, an encoding with the expected output among other answer sets was right on the seen instances).
4. It counts the ground rules by origin (§7), ties the counts of the encoding's own rules to those rules (below), and saves the run.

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
in the rules of template @lib/<name> (applied at line 1): error: ...
line 3: error: unsafe variables in: worse(X):-[#inc_base];reach(X);Z>1.
```

When the error is in a template, the fix step gets one more paragraph: the template's code is tested and never changes, so the cause is what the call passes it; it checks each renamed predicate against the template's arity and form and fixes its own rules or the call, or stops applying that template and writes what it does. Until version 4 it could also copy the template's rules into the encoding, changed, against the rule of the system prompt that a template is never copied. Two dumbo-asp errors are said in plain words. A call without its full stop ran on into the rest of the file, and dumbo-asp's message held the whole file (qwen3.5:122b on ball_sort, 2026-12-07: 2 encodings). Now it is:

```
these __apply_template__ calls are not ended by a full stop right after their closing parenthesis: line 8:
__apply_template__("tiger/S1", (move, move), (last_move, last_move)); line 11: ... Write each call as
__apply_template__(...). with the full stop after the ')'
```

A template that is not of the library (`tiger/S1`, from older folders) is "there is no template tiger/S1: the templates of the library are @dumbo/<name> and @lib/<name> (search_templates shows them)".

These errors are fixed at most `ERROR_FIXES` (3) times in a row. After that, the last encoding counts as a failed attempt.

**A repeated error.** When the error of the last encoding was already the error of earlier encodings, in the same rule (the error without its positions, and the lines it names, are the same), the fix says so, with the rule:

```
This is the same error, in the same rule, as in 2 earlier encodings (encodings/encoding_7.lp, encodings/encoding_9.lp):
node(X) :- entrance_chips(Ne), X < Ne.
Writing the encoding again did not remove it: change this rule (see the rules of clingo it breaks, when given), and
check it with the clingo tool before you answer.
```

Why: on 2026-12-09 (v3k, centered_door) qwen3.8:27b wrote 18 final encodings in 11 minutes, 10 of them with the same unsafe rule `node(X) :- entrance_chips(Ne), X < Ne.`; each fix, and each final encoding written again, started as if the error were new. An answer without code (an empty `code`, or JSON that cannot be read) counts as an error ("your answer has no code"), but it is not fixed like one: the step is asked its own task again, with another seed (§3, "A seed for each conversation"), since the same seed can give the same empty answer. The fix prompt only says that the encoding has no code, so the task was lost: on sudoku (gpt-oss:120b, 2026-12-06) the final step from the templates answered empty twice, and the fix rewrote from scratch the direct encoding that had already failed.

**The rules it breaks** (2026-12-15 to 2026-12-20, removed). A clingo error also brought, right under it, the rules of the clingo reminder it breaks. The reminder is a list of named rules (`- Names: ...`, `- Bodies: ...`, `- Safety: ...`, 17 in all, the grounding ones included), and the same text is still whole in the system prompt. The rules are found in the lines the error names: patterns of the usual mistakes give them first (a name with an uppercase letter before `(`, `=<`, `//`, `min(`, a group of literals in parentheses, an aggregate inside arithmetic or as the head of a rule, `unsafe` in the error, prose in the code); when no pattern matches, the embedder of the template search gives the closest rules, at most 2, with a cosine of at least `CLINGO_RULES_CLOSE` (0.65). Errors that are not clingo's (no code, the wiring, dumbo-asp) get none. A real one, from g1D on centered_door:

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

Why removed (2026-12-20): with the v6 prompts clingo errors became rare, and the rules rarely acted. In the dev run of docs/v6.md FIX ran 7 times and the rules came with 5 errors (4 × Safety, whose error already says "unsafe variables"; 1 × Aggregates); in the validation run and the test run of 2026-12-20 there was no FIX at all. No run compared FIX with and without them. The module, `CLINGO_RULES` and `CLINGO_RULES_CLOSE` are gone; the whole reminder stays in WRITE, DEBUG and GROUND.

**Wrong results.** A wrong result is an attempt. The code records it as a failure:

```
F1: encoding 1, a try -> wrong, 0/1 instances right; i1: on the example the expected output is not an
answer set. Expected: reach(a) reach(b) reach(c) Got: edge(a,b) edge(b,c) edge(d,a) reach(a) start(a)
```

Every later task starts with the attempts:

```
Attempts done: 1. List of failures:
- F1: encoding 1, a try -> wrong, 0/1 instances right; ...
```

The task also shows the last wrong encoding with its run, and asks for a fix that is right on every instance.

**When to decompose.** Until 2026-12-18, after `DIRECT_ATTEMPTS` (3) wrong direct encodings the agent decomposed the whole problem. Why 3: in v3m (qwen3.8:27b, 2026-12-10), with 5 and a vote after each wrong encoding, the vote said "continue" every time in 4 runs, which spent 38 to 66 minutes each on direct attempts. Now a wrong encoding goes on to DEBUG, GROUND or DECOMPOSE (§6) until `MAX_ATTEMPTS` (5) attempts, then STOP.

**The best encoding.** The round ends with the encoding kept: after each run, the new encoding is kept when it is right on as many instances as the one kept, or more. A round that stops ends with it, not with the last one.

---

## 6. DECOMPOSE: a portion whose grounding takes too long

**Removed on branch `decomposition` (2026-12-20).** A grounding that takes too long goes to GROUND. Why: decomposing does not make an encoding faster (its runs take longer); it is useful to solve something simpler, or to find a bug by looking at something smaller. In v6 a rewritten portion grounded in time in 3 of 13 cases. What follows describes `main`.

Since 2026-12-18 there is no decomposition of the whole problem. The encoding is always written directly, and DECOMPOSE works on one portion of it, only when its grounding takes too long on an instance (`the grounding takes more than 30 s: the program grounds too many atoms`). The rest of the encoding, which may be right, stays as it is.

**When.** After a run, the code goes to DECOMPOSE when an instance's grounding was stopped and a portion can be taken out (below); otherwise, to GROUND (the whole encoding) when the grounding or the solving takes too long, and to DEBUG when the results are wrong. DECOMPOSE is an attempt, like DEBUG and GROUND. `DECOMPOSE=off` sends a grounding that takes too long to GROUND.

**The portion.** It comes from the run (§7, "Ground rules by rule of the encoding"): on the instances whose grounding was stopped, the ground rules counted in 10 s by key (the predicate of a head, `:-p` for a constraint on `p`) are summed, and the heaviest keys are taken, at most 3, until they make 80% of them. The portion is every rule of the encoding with one of those keys, and every rule that reads a heavy predicate: so the predicate whose atoms explode is inside the portion and may change, and the portion's interface is what the rest reads of it. From the rest of the encoding the code derives what the portion reads (the predicates its rules use and do not define) and what it must define (its predicates that the rest reads, shows, or that an instance's expected output names). A run whose heaviest keys are not rules of the encoding (a template's, the facts) has no portion. A toy example:

```
num(1..300).
pair(X,Y,Z) :- num(X), num(Y), num(Z), X < Y.      <- pair: 900,000 of 950,000 ground rules
sum(X,Y) :- pair(X,Y,_).                            <- reads pair: in the portion
:- sum(X,Y), X+Y > 1000.
out(X) :- sum(X,_).
#show out/1.

portion P1: lines 2, 3; reads num/1; defines sum/2
```

The portion is saved as `{"id": "P1", "encoding": 3, "instances": [...], "heaviest": [{"key": "pair", "ground": 900000, "lines": [2], "rules": [...]}], "spans": [[2, 2], [3, 3]], "code": ..., "inputs": ["num/1"], "outputs": ["sum/2"]}`, and the event says `portion P1 of encoding 3 (lines 2, 3): reads num/1; defines sum/2`.

**The step.** DECOMPOSE is a conversation of its own, not the history WRITE, FIX, DEBUG and GROUND share: the files, the portion, the plan, and what the step asks:

```
The grounding of your encoding encodings/encoding_3.lp takes too long on big (runs/encoding_3.json). The framework
took out of it the rules that make most of its ground rules: portion P1, lines 2, 3 (saved in portions/P1.json):
pair(X,Y,Z) :- num(X), num(Y), num(Z), X < Y.
sum(X,Y) :- pair(X,Y,_).
Their ground rules, counted on those instances:
- pair: 900000 ground rules
The portion reads num/1 (given by the instance or by the rest of the encoding) and defines sum/2, which the rest
of the encoding reads, shows or must give. The rest of the encoding stays as it is: you rewrite this portion alone.
...
Rewrite only the rules of the portion above, so that they ground far less with the same meaning.
Rewriting a portion, step by step:
1. Read the portion: what it reads, what it defines, and what each of its rules means. ...
3. Split the portion into smaller parts, each a few rules with a predicate of its own: define once what several rules
   compute, bind each variable to the smallest domain that holds its values, join on a shared argument instead of
   crossing two domains, count the atoms in one aggregate instead of carrying a counter in an argument.
4. Give the new helper predicates names that the rest of the encoding does not use.
5. Try it with clingo: the rest of the encoding (cat it) with your new rules in the place of the portion, ...
```

The answer is `{"tool": "answer", "next_step": "DECOMPOSE", "strategy": ..., "code": <only the new rules>}`; the model may name `DECOMPOSE` or `DONE`, never another step.

**Back into the encoding.** The new rules take the place of the old ones, at the line of the first, between two comments, and the whole encoding is a new encoding (its `portion` says which), run on every instance:

```
num(1..300).
% portion P1, rewritten to ground less: reads num/1; defines sum/2
pair2(X,Y) :- num(X), num(Y), X < Y.
sum(X,Y) :- pair2(X,Y).
% end of portion P1
:- sum(X,Y), X+Y > 1000.
...
```

New rules that cannot take that place are an error of the encoding (fixed by FIX, not an attempt): they do not parse, they leave out a predicate the rest needs ("the new rules do not define sum/2, which the rest of the encoding needs: define them, with the same meaning"), or a helper of theirs is a predicate of the rest ("give the helpers of the portion names of their own"). When the new encoding still takes too long, its run gives the next portion, P2.

Why: until 2026-12-18 a hard problem was split into subtasks, each implemented and tested as a template before a final encoding wrote the rest (a vote on the difficulty of the plan, or `DIRECT_ATTEMPTS` wrong direct encodings, decided it). In the benchmarks with `DECOMPOSE_FROM=5` (v4j, v4k) no problem was decomposed, and the full decomposition rewrote the whole problem even when only one part of the encoding grounded too much. A portion leaves the right part where it is.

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

PLAN and the code steps find the templates with `search_templates`. PLAN has the same search described in plain words, as a library of tested pieces of code (§3), and a plan that names one (`@dumbo/...`, `@lib/...`) brings the procedure for applying a template into WRITE. Since 2026-12-20 the framework also puts, under the plan, the catalogue line of each template of the library the plan names (by the name it is applied with, in any case; the longest name where two start at the same place), as `search_templates` gives it:

```
The templates of the library your plan names, as search_templates gives them:
- "@lib/reachability": Compute the nodes reached (`reach/1`) from the start nodes (`start/1`) along the links (`link/2`, from, to), the start nodes included. Reads link(X,Y), start(X); defines reach(X).
```

The plan is in the history WRITE, FIX, DEBUG and GROUND share, so the interface stays there; step 1 of the procedure for applying a template reads it there and searches only the others. A name not in the library, or a hidden template, brings nothing. Why: PLAN's search results stay in PLAN's conversation, and WRITE got only the names. In the validation run of 2026-12-20 the plans named templates in 7 of 18 problems and the encodings applied them in 3, each time after WRITE searched again; where WRITE did not search again (shingoki, area_fifty_won) it wrote the parts by hand.

---

## 7. Runs and their measures

**Expansion, call by call.** Each `__apply_template__` call of the library is expanded alone by dumbo-asp (0.5.1, with its parser; until 2026-12-18 an older one, patched) without registering anything. Each call's `__` helpers get a name of their own, the same at every expansion of the same code (`__step_h<16 hex>_<n>`). The encoding's own rules are appended unchanged. From the same expansion the code records the origin of every predicate:

```
reach -> reachability, ok -> encoding, (facts) -> instance
```

**Ground rules by origin.** The program is grounded with clingo's text output for at most 10 s. Each ground statement is attributed to the predicate of its head, or for a constraint to its first local predicate, and then to that predicate's origin. The run therefore reports, per instance, how many ground rules each library template, the encoding and the instance's facts make. Times cannot be split by origin: only the counts can.

**Ground rules by rule of the encoding.** The counts are also tied to the encoding's own rules. The encoding file is parsed with clingo's AST:

- each rule is keyed like the ground counts: the predicates of its head, or `:-p` for a constraint on each predicate `p` of its body;
- the `__apply_template__` calls are left out;
- each rule keeps its line in the file.

The report then lists, per instance, the 5 keys with the most ground rules, with their lines and the first rule. The own rules have one origin, so this is what shows the agent, and DECOMPOSE (§6), where the grounding goes. Encoding 17 of ball_sort on instance c1 (747,895 ground rules in all):

```
the encoding's rules with most ground rules: content (lines 18, 32, 34, 36: content(0,B,P,X) :- ball(B,P,X).): 402531;
constraints on top (line 51: #false :- mv(K,F,T); cnt((K-1),T,C); C > 0; top((K-1),T,YT); top((K-1),F,XF); YT != XF.): 134536;
top (lines 20, 42, 44, 46: top(0,B,X) :- content(0,B,P,X); cnt(0,B,C); P = C.): 90134; cnt (lines 19, 24, 26, 28: ...): 78966; ...
```

A choice rule with a bound is printed by clingo as `#delayed(n) <=> ...`, with no head predicate, so its ground rules are not counted under any key.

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

---

## 8. Commands

| command | what it does |
|---|---|
| `solve` | analysis and plan, then the encoding with its fixes and portions, up to an encoding (also a wrong one) |
| `code` | one encoding, from the plan (written first when missing), until it runs, right or wrong |
| `run --encoding-n=K` | run encoding K on the instances again (default: the last one) |

**The heat of an encoding.** The page shows, for each encoding, how many times each part of it changed in the encodings before it. The encodings are compared in order through their AST: a rule belongs to the predicates its head defines, a constraint to the predicates of its body, a call to its template; a part changed when its rules, with their variables renamed in order (`V1`, `V2`, ...: renaming a variable is not a change), are not the same set as in the encoding before. An encoding that does not parse is skipped. The tab "Heatmap" colours each line by the changes of its part and lists the hottest parts; crazy_frog, final encoding 27 of v3m, against the 18 before it that parse:

```
pos 8 (line 5), free 6 (line 3), seq 5 (line 6), jump 4 (line 14), constraint on seq 3 (line 7), row_at 3 (lines 8, 10), ...
```

Attempts are counted from the folder, so they add up across commands on the same folder. Each command writes a "running" marker (its process, command and start time) and streams the LLM's progress events to a live log. The web page reads both.

---

## 9. Workers

A JSON file gives the LLM servers and the strategy:

```json
{"strategy": "multi-problem",
 "workers": [{"url": "laia-1", "token": "$LAIA_API_KEY"}, {"url": "laia-3:0"}, ...]}
```

- A server is an alias or a URL.
- A token written `$NAME` is read from the environment.
- `multi-problem`, the only strategy since 2026-12-18: a benchmark runs one problem per worker at a time (before, `subtasks` spread the subtasks of a decomposition over the workers).

A command on one folder uses the first worker.

---

## 10. Benchmark and scoring

For each problem the benchmark makes a folder with the problem text, the example, and the 2 seen instances: the smallest and the largest by size, preferring those with an official solution. It then runs `solve`. Every other instance stays hidden from the agent and is used only for the score.

The encoding the round ends with is scored on **every** instance, with 60 s of grounding and 180 s of solving. It is the right encoding, or the best one kept (§5), taken as it ran, with its templates expanded as they were then:

| criterion | an instance is correct when |
|---|---|
| checker | the contest's checker accepts the first answer set |
| reference | the projected answer sets equal those of the reference encoding (up to 1,000; beyond that the result is inconclusive) |
| official | there is a unique answer set, equal to the official solution |
| derby | every answer set is an order whose entertainment equals the official optimum |

Results are given for all instances and for the hidden ones.

**Statistics.** Every call that reaches the LLM server adds a record to the usage of the run. The record carries:
- the piece of code it was for (`direct`) and the step (`ANALYZE`, `PLAN`, `WRITE`, `FIX`, `DEBUG`, `GROUND`, `DECOMPOSE`);
- the tokens read (`prompt_eval_count`: the whole conversation, sent again at every call) and generated (`eval_count`, reasoning included);
- the seconds, whether it reasoned, and whether it was cut (by `MAX_TOKENS` when set, or by the server), empty, timed out or not readable by the server.

The agent also times its tools and the runs of its code on the instances under the same tags. Each run keeps its records in `usage.jsonl`, one JSON object per line:

```
{"where": "direct", "state": "WRITE", "kind": "llm", "seconds": 41.2, "reasoning": false, "read": 9393, "generated": 612, "cut": false, "empty": false}
{"where": "direct", "state": "WRITE", "kind": "tool", "seconds": 3.1, "tool": "clingo"}
{"where": "direct", "state": "WRITE", "kind": "run", "seconds": 12.4}
```

`summary.md` ends with a section "Statistics", summed from them and from the folder of each run:
- the portions decomposed because their grounding took too long, the encodings DECOMPOSE wrote, and how many of them ground in time (until 2026-12-18: the difficulty voted, the runs decomposed and the subtasks);
- the answers cut (by `MAX_TOKENS` when set, or by the server), the empty ones, the timeouts, the tool calls the server could not read;
- one row per run: encodings, failed attempts, portions, encodings by DECOMPOSE (in time), tokens read and generated, the mean and the largest prompt, the largest as a share of the context window (`NUM_CTX`, or the model's maximum as Ollama's `/api/show` gives it: 262,144 for qwen3.8:27b), the calls over half of it;
- per step: LLM calls, tokens, the largest prompt, and the seconds (LLM, tools, runs);
- the tool calls by tool.

Why: the run v3l (qwen3.8:27b, 2026-12-09) was stopped for its cost (ball_sort 2.2 M tokens, centered_door 1.8 M), and the summary gave one total of tokens and seconds per run. It could not say which step spent them, whether they were read or generated, or how close the prompts came to the window.

---

## 11. The LLM layer

- **API.** Native Ollama API, streamed, with progress events every 4 s. Transport errors and 5xx answers are retried after 30, 120 and 300 s.
- **Seeds.** The conversations on the code have seed + their number, so with temperature 0.6 they differ; a plan asked again has seed + its number. (Until 2026-12-18 the votes were independent calls with seed, seed + 1, ...)
- **Limit.** None by default: `num_predict` = -1, and only `LLM_TIMEOUT` (600 s) bounds an answer; `MAX_TOKENS` sets one, reasoning included (§3, "Reasoning").
- **Models.** The code defaults are the sampling Qwen advises with reasoning (`qwen3.8:27b`: 0.6, 0.95, 20). The benchmark now runs `gpt-oss:120b` on laia-1 gpu-0, with its own advised sampling passed in the environment: `TEMPERATURE=1.0 TOP_P=1.0 TOP_K=0`. On sudoku (2026-12-06), Qwen had no right encoding after more than 20 minutes: its hidden reasoning was long, and some answers came back empty after 7 minutes or more. gpt-oss:120b solved 4/4 instances in 15 minutes. gpt-oss also answers empty at times, but after 10–70 s.
- **Time.** The target is about 20 minutes per problem on average, with no hard limit: a problem can take longer, and the round always ends with an encoding. The first run of the 9 problems on gpt-oss:120b (2026-12-06) took 51 minutes on ball_sort (0/10, 355 LLM calls, 1.8 M tokens) and 55 minutes on buttons_and_scissors (0/10, 265 calls) before it was restarted with the changes of §3 (templates without their wrapping) and §5 (the encoding kept).

---

## 12. Configuration

| setting | default | effect |
|---|---|---|
| `--workers` | the LLM of the settings | servers and strategy |
| `MAX_ATTEMPTS` | 10 | failed attempts of the encoding (wrong, too slow, grounding too long), then STOP with the best one (5 until 2026-12-19: in v4l hashi, solved at the 5th attempt in one run, stopped at 5 in the next; on 2026-12-17 hashi with 10 attempts was right at the 5th) |
| `HIDE_TEMPLATES` | (none) | templates the agent neither sees (search, PLAN) nor applies (a run or a clingo call that applies one does not run): names or glob patterns, comma-separated; a folder adds its own in `.hide_templates`, which the bench writes from `hide_templates` in a problem's `meta.yaml`: sudoku, latin_diagonal and graeco_latin hide the five dumbo-asp templates that solve them whole (Sudoku, Latin Square, Diagonal Latin Square, Graeco-Latin squares, Diagonal Graeco-Latin squares), since 2026-12-20 |
| `ERROR_FIXES` | 3 | clingo-error fixes in a row |
| `TOOL_CALLS` | 12 | tool calls in one step (only a new plan starts the count again) before only the answer can be written |
| `DECOMPOSE` | on | off: a grounding that takes too long goes to GROUND (the whole encoding), not DECOMPOSE (a portion, §6) |
| `LIBRARY_SUPPLEMENTARY` | on | the supplementary templates (`@lib/`) in the library; `off`: dumbo-asp's only |
| `MAX_TOKENS` | 0 | tokens of one LLM answer, reasoning included (0: no limit, only `LLM_TIMEOUT`) |
| `RESULT_CHARS` / `CAT_CHARS` | 6000 / 20000 | a tool result is cut at this length / `cat` gives a file whole up to this |
| `TOOL_GROUND` / `TOOL_SOLVE` | 30 / 30 | seconds of grounding / of solving of the tool `clingo` |
| `THINK` / `TEMPERATURE` / `TOP_P` / `TOP_K` / `SEED` | `true` / 0.6 / 0.95 / 20 / 0 | reasoning of every turn of the agent; sampling |
| `NUM_CTX` | 131072 | context size of Ollama, in tokens (qwen3.8:27b: up to 262144, in 17 GB of VRAM) |
| `LLM_TIMEOUT` | 600 | seconds per LLM call |

Every variable is read where it is used, as `env("NAME", default)  # meaning`, and those of the LLM in one table of the LLM layer (variable, default, meaning). The console's `help` lists them all from the code: `NAME=default  meaning`, one per line; `env` shows the value each one has for the next command and where it comes from.
