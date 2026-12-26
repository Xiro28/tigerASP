# tigerASP v4: how the agent is implemented

This document follows one command of the agent from the problem text to a scored encoding, step by step. For each step it shows what the LLM receives, the exact form of its answer, and what the code derives, saves and checks. The excerpts come from real runs of `qwen3.8:27b` on 6 December 2026, unless dated otherwise.

Version 1 was a fixed pipeline of modules: decomposer, writers, composer. In version 2 one agent does every step, and the modules it keeps are the decomposer with its checker and the test generator. Version 3 (9 December 2026) keeps the steps of version 2 and writes them as one loop: every message of the model is a JSON call with the step it wants next (§3, "The loop and next_step"). Version 4 (11 December 2026) runs the same steps on a state machine whose moves are written as tables (§3, "The state machine of the code"), and makes the flow simpler: after the plan of the whole problem a vote estimated its difficulty, and a hard problem was decomposed at once (until 2026-12-18) (§3, "The difficulty of the plan"); there is no vote on continuing the direct encoding (the code decomposes after `DIRECT_ATTEMPTS` wrong direct encodings, §5); and the round ends with the best encoding, the one right on the most instances (§5). Since 18 December 2026 there is no decomposition of the whole problem and no vote: one plan, the encoding written directly, and DECOMPOSE only on the portion of an encoding whose grounding takes too long, the rest left as it is (§6).

---

## 1. Principles

- **One agent, one folder.** An LLM with tools works in the folder of one problem. The folder is its only state: every step starts a **new conversation** whose first user message is the list of the folder's files (with sizes) followed by the task of the step. Nothing is carried from one step to the next except files.
- **Deterministic tools.** The model gives only contents: a path, a file's text, keywords, code. The code runs the commands, so there is no command line to get wrong.
- **Failures are counted, errors are not.** A clingo error (syntax, unsafe variable, a grounding that never ends) is fixed at once and is not an attempt. An encoding that runs and gives wrong results is an attempt, and every later task is told the list of attempts.
- **Decisions are structured.** Every message is a JSON object constrained by a schema, never parsed from prose; the moves after a run are the code's, from the run.
- **Nothing is decomposed.** The encoding is written and corrected whole. When its grounding takes too long, the code finds the rules that make most of the ground rules, with what they read and what the rest needs of them, and GROUND is told them.

---

## 2. The folder

The folder holds the inputs, which the agent can never write, and the artifacts, which only the framework writes:

| artifact | form |
|---|---|
| problem text, instances, expected outputs | the input; an expected output is `UNSAT` or the atoms of the solution; in a benchmark folder the contest's checker judges instead |
| encodings | numbered from 1, each with its step, phase (`direct`), state (§3), strategy, conversation, templates applied |
| runs | per encoding and instance: outcome, errors, seconds of grounding and of solving, ground rules, ground rules by origin |
| failures | `[{"id": "F1", "phase": "direct", "encoding": 1, "text": "encoding 1, <strategy> -> <what went wrong>"}]` |
| portions | the rules of an encoding that ground most: the encoding it comes from, the instances, the heaviest rules, its lines and code, what it reads and defines (§6) |
| votes, subtasks, templates | only in folders of versions before 2026-12-18: the votes, the decomposition of the whole problem and the templates of its subtasks |
| conversations, history | every conversation in order, and every command and action; the agent does not see them |

The agent can write files of its own, such as notes or test facts, with the `echo` tool. Its plan (§3, PLAN) is saved among its notes. A write to an input or to an artifact is refused with the reason. In the first real run the agent wrote its encoding into the encodings folder during the analysis, which shifted the numbering; since then the encodings are saved only from its answers.

---

## 3. The conversation of a step

**Why clingo gives nothing, or does not run** (since 2026-12-23). clingo says that an atom does not occur in any rule head or that a variable is unsafe, not why, and says nothing of a predicate that has rules and is never true. The framework finds the cause from the parsed rules (AST) and the atoms of the grounding, without the LLM, and adds it as `why:` lines to the result of the tool `clingo` and to the error FIX reads; the report of a wrong run has the same sentences under the instance, each said once:

```
why: i is a constant, not a variable: a name that starts with a lowercase letter is one fixed value, and here nothing has it, so these never hold as meant: pos(i). A variable starts with an uppercase letter: write I, in the whole rule:
    next(i) :- pos(i), size(N).
why: X: only in comparisons (X >= 1; X <= N), which gives no value: put X = 1..N in place of its two bounds:
    num(X) :- size(N), X >= 1, X <= N.
```

The causes are: a lowercase name written for a variable (one or two letters, not a `#const`, not in the facts, not a value the program gives); a condition that no atom matches, with an atom of the predicate as an example; a predicate without rules or facts, with the one it may have been meant to be, or the missing facts when the tool runs without an instance; the predicates with rules that are never true; and, for an unsafe variable, where it is and what binds it. The model does not see the numbers of the lines, so every message it reads shows the rule itself, as the encoding writes it (since 2026-12-24): the causes, clingo's errors, also a syntax error (from the line that ends the rule before to the one that ends it), the heaviest rules, the constraints of an UNSAT. Why: on minizinc_derby (d65a324) the step index was written `i`, so `pos(i)` was never true and the objective always 0; the model read "atom does not occur in any rule head", blamed clingo's arithmetic, then the time, and lost the problem. With uppercase names alone the same encoding is optimal on c1 and c2 in 8 s.

**Why a rule has a syntax error** (since 2026-12-24). clingo names only the symbol it did not expect. There is no AST of a rule that does not parse, so the framework reads the words of the refused statement and says, in the same `why:` lines of the tool and of FIX, what it has that clingo has not and how to write it:

```
error: syntax error, unexpected ","
    #show main/2, sub/2.
why: a #show takes one predicate: write #show main/2. #show sub/2.
```

It knows: more than one predicate in a `#show`; "or", `(A ; B)` and conditions in parentheses, also after `not`; an aggregate in an operation, in another aggregate, or compared with another; `mod`, `div`, `//`, `<<`, `>>`, `is`, `in`, and `%` written for the modulo (a comment in clingo); uppercase predicates and constants; a variable alone as a condition; `{ X : p(X) }` without `#count`; the weight of `#minimize` outside its braces, a period after the weight of `:~`; a missing period or comma, with its line; code that is one word. Each cause is said once, at most 6; nothing is said of an error inside a template. When no form is known, the unsafe variables are looked at as before. Why: in the test runs of 2026-12-19 to 24, 17 different encodings did not run for their syntax; the framework already rewrites two (`\=`, `=<`), the other 15 now have a cause, as 110 of the 114 refused codes of those runs, tool calls included. The forms were chosen on the same codes.

**Why a grounding is stopped** (since 2026-12-24). When the grounding of an instance goes over its limit, the error names a cause read from the AST instead of "the program grounds too many atoms", and the whole sentence follows under the instance, or in the `why:` lines of the tool. First what nothing limits:

```
why: nothing limits T, so the grounding never ends:
    in(I,B,T) :- in(I,B,T-1), not moved(I,T).
    ht(I,H,T) :- ht(I,H,T-1), not moved(I,T).
in/3 is made from itself, with a larger number each time, and what is after not does not stop it. A smaller horizon or a smaller instance does not help: add to the body of each step(T), that your other rules use
```

Each argument gets a rank (how far it can go from the numbers of the facts, up and down); one whose rank keeps growing in a recursion has no limit. A rule where another number also moves, and has a limit, stops by itself and is not named. When every number has a limit, three forms that make too many atoms are looked for, only where a choice (also one of a template) decides the atoms: a total kept in an atom (`cost(W) :- W = #sum{ L,A,B : in_tree(A,B), wire(A,B,L) }`), a number counted along chosen links (`pos(Y,P+1) :- next(X,Y), pos(X,P)`), the closure of chosen links from every element (`comp(X,Y) :- comp(X,Z), adj(Z,Y)`). Each comes with another way to write it. On the encodings of the test benches of 23-24 December, 20 of 23 stopped groundings have a cause.

**What runs but seldom says what was meant** (since 2026-12-24). Also from the AST, in the `why:` lines of the tool and in the report of a wrong run:

- numbers no choice can have: `1 { ... } 0`, `{ ... } 0`;
- when the program is UNSAT, one choice for all the cases: `{ pick(A,B) : pair(A,B) } 1` takes one pair in all, not one for each;
- when an answer set is empty, the choices that may take nothing;
- a tuple of `#sum`, `#minimize` or `:~` that counts two cases once, only when it happens in the answer set found, with the two cases: `with S=5: I=1 and I=2`.

When no constraint alone makes the program UNSAT, each choice is also tried without its numbers, and those that give it an answer set are named; the pairs of constraints are tried only when there is none.

**The form of the output** (since 2026-12-24). The framework reads from `problem.md` the atoms the problem asks for (the lines of its output section, or after "Output format:", that start with an atom such as `assign(R,C,V)`) and compares them with the predicates the encoding shows. When one is missing, every instance with an answer set is wrong, and the error comes first:

```
the output does not have the form problem.md asks for: it asks for assign(R,C,V), that is assign/3, and the encoding shows assign/2: another number of arguments is another predicate, and a pair (X,Y) counts as one argument. Show it in that form: #show assign(R,C,V) : ..., with the conditions that give its arguments
```

A text without such lines is not checked. Why: on sudoku (d65a324) the rules were right, but the output was `assign((R,C),V)`, the form of the templates; without an expected output an instance only needs an answer set, so the agent counted 3 of 3 and the benchmark 1 of 4. With that line alone corrected it is 4 of 4. On 243 results of the benchmarks of 2026-12-21 to 24 the check flags 3, all lost for this reason, and none of the 197 with a full score.

**Solving threads** (since 2026-12-23). clingo solves with 4 threads (`--parallel-mode=4`, `THREADS` in `core/asp.py`) in the tool, the runs of the encodings and the scoring of the bench; grounding has one. Earlier scores, with one thread, are not fully comparable.

**The encoding in words** (since 2026-12-23). In DEBUG the message of the step also holds every rule of the wrong encoding, each followed by a sentence that says what it means:

```
{ open(M) : machine(M) } 3.
    Choose at most 3 of the atoms open(M) where M is any value such that machine(M) is true.
:- job(J), not done(J).
    It is wrong when there is J such that job(J) is true and done(J) is not true.
```

The sentences are a controlled natural language: the code builds them from the parsed rule, always the same sentence for the same form, without the LLM, so they say what the program says and not what its author meant. The model is asked to compare them with the plan, whose conditions are already written as "it is wrong when ...". The application of a template says which of your predicates take the place of its own, then gives its description, as the library has it. They are part of the instructions of the step, so the shared history does not keep them; GROUND does not get them, as its problem is time. Longer than `CAT_CHARS`, they are cut. The clingo reminder has three parts: what each form of rule says (an example with its sentence, the same the translation gives), how to write it, how to program with it. Why: clingo says whether a program runs, not whether it says what was meant. The idea comes from an earlier branch that also had the rules and the plan in JSON and a check of each block of rules: on the validation problems it scored 90 of 95, as the version without them, in 788 minutes instead of 311, so only the words are kept.

**Messages.** The system prompt describes the tools and how to apply templates. The clingo reminder is in the messages of WRITE, DEBUG and GROUND (from 2026-12-16 to 2026-12-19 in WRITE only; before, in every system prompt, votes included: 5,350 of its 10,000 characters); with the shared history it leaves with the instructions of the step once the step ends (until 2026-12-20 FIX also got the rules an error breaks, §5). Why DEBUG and GROUND too: a wrong result is not a clingo error, so it brings no rule, and the step that looks for its cause did not see the reminder. On 2026-12-19 (v4l, hashi) DEBUG fixed lowercase variables and shortened the degree sum to `#sum{ N : bridge(R,C,R2,C2,N) ; N : bridge(R2,C2,R,C,N) }`: two single bridges are one tuple `(1)` and count once, every instance was UNSAT, and four more DEBUG encodings went by (one fixed a known solution and the degree constraint alone, still UNSAT) before a `#count` of the 1- and 2-bridges worked around it; the rule "equal tuples count once" is in the reminder. Claude Code on the same problem read the reminder at the start and wrote `#sum{ N,R1,C1,R2,C2 : ... }` at once. The reminder says that `,` and `;` both separate the literals of a body (the expanded templates are written with `;`): on 2026-12-09 (v3k, ball_sort) gemma4:31b read the template of S3, whose tests passed, and concluded it was "fundamentally broken because it uses semicolons (`;`) instead of commas". The user message is:

```
The files of the problem folder (your memory), as they are now:
instances/: the instances, <name>.lp (facts), and <name>.expected, what an instance must give (UNSAT when it has no answer set), when it is known; <name>.possible, one valid output of an instance that has many, not always the best
  instances/example.lp (69 bytes)
  instances/i2_size5.lp (114 bytes)
  instances/u1_size2.expected (5 bytes)
  instances/u1_size2.lp (9 bytes)
problem.md (722 bytes): the problem

This step writes the encoding of the problem of problem.md.
...
This is the step ANALYZE: do not write the code yet. ...
```

**WRITE writes, the run decides, DIAGNOSE looks** (since 2026-12-25, `core/change.py`). What follows about FIX, DEBUG and GROUND as steps describes the versions before.

| Step | Reads | Answers |
|---|---|---|
| `WRITE`, first | the problem, the plan | `strategy`, `code`: the whole encoding |
| `DIAGNOSE` | the encoding kept, its report and the traces of §6 | `cause`: what is wrong and why; `rules`: the rules to change, copied whole (all of them, or none when one is missing); `change`: what the new ones must say, in words |
| `WRITE`, after it | that answer, the rules to change, the rest of the encoding | `code`: only the rules that take their place |
| `WRITE`, after a clingo error | the error, in the same history (until then the step FIX) | as the `WRITE` before it |

**The end of WRITE.** A run of the tool clingo on an instance ends the step when the whole program (it shows the output) is right on it, or too slow: the program is run on all the instances, and that run gives `DONE` or `DIAGNOSE`. A wrong program, a piece and a clingo error stay in `WRITE`. An instance whose answer is not known does not end it: the model answers.

**DIAGNOSE** takes the place of DEBUG and GROUND: with wrong results on an instance that ends in time it has the procedure and the traces of DEBUG, else those of GROUND. It has `LOOK_RUNS` (6) runs of clingo, then it answers. `rules` are compared with the statements of the encoding as clingo parses them, however they are spaced; one that is not there is asked again. A program it runs that is right on more instances than the encoding kept becomes the next encoding.

When the grounding is small and the solving slow, its procedure asks for different choices that lead to the same result (an order that changes nothing, two choices in a row that one can replace, an idle choice that can be anywhere), to forbid all but one when any solution is accepted. On an encoding of ball_sort two such constraints found an answer on four of the five instances lost.

**The change.** The framework puts the new rules where the first old one was and leaves the rest to the letter, for the answer and for every run of the tool clingo that names an instance. A new rule the rest already has is not written twice. `DIAGNOSE` and the `WRITE` after it start from a clean history. The model no longer moves between the code steps.

Why: on crazy_frog `WRITE` spent 11 of its 14 minutes looking for faster forms, without the measures GROUND has, and answered an encoding right on 0 of 3 instances when it had already run one right on 2. A prompt that asked to hand over the slow program was not followed.

**The loop and next_step.** Every message of the model, a tool call or the answer, holds `next_step`: one of `ANALYZE`, `PLAN`, `WRITE`, `FIX`, `DEBUG`, `GROUND`, `DONE`, the step that follows it. This is gemma4:31b on laia-3, 2026-12-09, at the first turn of ANALYZE:

```
{"tool": "cat", "next_step": "ANALYZE", "path": "problem.md"}
```

The model proposes the step and the code corrects it:

- **A tool call** whose `next_step` is another step of work moves the conversation to that step. The next message is the task of the new step, with its procedure. The schema of each turn allows only the steps that can follow:

  | step | messages | `next_step` |
  |---|---|---|
  | `ANALYZE` | commands only: `cat`, `grep`, `echo` (no answer) | `ANALYZE`, `PLAN` |
  | `PLAN` | commands (`search_parts` too), or the answer with the plan | `PLAN` |
  | `WRITE`, `FIX` (no failed attempt yet) | commands, or the answer with the code | `WRITE`, `FIX`, `DONE` |
  | `WRITE`, `FIX` (after a failed attempt), `DEBUG`, `GROUND` | commands, or the answer with the code | `WRITE`, `FIX`, `DEBUG`, `GROUND`, `DONE` |

  The model stays in `ANALYZE` as long as it names it and moves to `PLAN` when it says so; after `TOOL_CALLS` (24) commands the code moves it. After the plan it never goes back to `ANALYZE` (the code ignores such a move too). In `ANALYZE` the model only reads (`cat`, `grep`, `echo`) and reasons in plain words, without code. Why: in the runs of 2026-12-09 without cache (v3h, ball_sort), both models, then with a `think` tool, worked out the whole encoding in ANALYZE, cut at 8192 tokens (gemma4:31b once in 4 minutes, qwen3.8:27b twice), before any plan. `DONE` on a tool call does not move: only a right run is done. `DEBUG` and `GROUND` are offered only once the code has a failed attempt (or the step is one of them): before, there is nothing wrong to debug. Why: on 2026-12-09 (v3g, ball_sort) gemma4:31b moved WRITE → DEBUG → WRITE → DEBUG for minutes without writing an encoding. `DECOMPOSE` is never the model's move: the code chooses it after a run (§6).
- **The answer** ends the conversation. Its code is saved and run, and the run decides the step that follows, whatever `next_step` says: a code that does not run goes to `FIX` (an answer without code to `WRITE`, with another seed); a right one to `DONE`; a wrong one is an attempt, and goes to `DEBUG`, or to `GROUND` when an instance's grounding or solving takes too long (§6). After `MAX_ATTEMPTS` (10) failed attempts, or one wrong run of the command `code`, it moves to `STOP`. After `TIME_LIMIT` (60) minutes of the command it moves to `STOP` too, once the step in progress has answered and its code has run (below, "Time limit").

**The state machine of the code.** The moves above are two tables, and a small state machine runs them: each state has an action and the states it may go to, and a move to any other state is an error, not a silent change. The model's moves inside a conversation:

| state | the model may name |
|---|---|
| `ANALYZE` | `ANALYZE`, `PLAN` |
| `PLAN` | `PLAN` |
| `CODE` (`WRITE`, `FIX`, no failed attempt yet) | `WRITE`, `FIX`, `DONE` |
| `CODE AFTER A FAILURE` | `WRITE`, `FIX`, `DEBUG`, `GROUND`, `DONE` |

The code's moves after a run: from `PLAN` to a state of the code; from `WRITE`, `FIX`, `DEBUG` or `GROUND` to one of them again, or to an end: `DONE` (right) or `STOP` (the attempts are over). Why: in version 3 these moves were nested loops with flags and three votes (write directly, continue fixing, best plan), and a run could be read only by following the loops. Until 2026-12-18 `DECOMPOSE` was an end of the direct encoding (the decomposition of the whole problem followed), and a subtask and the final encoding ran on the same machine.

Each step is an event; a move made by the model reads `direct: PLAN (the model moved)`.

**The history and the plan.** ANALYZE and PLAN are one conversation. In ANALYZE the history fills with what the model reads, and in PLAN it is still there. The answer of PLAN is the plan, `{"tool": "answer", "plan": "## Input\n...", "next_step": "PLAN"}`: free text in six sections (`## Input`, `## Output`, `## Choices`, `## Derived`, `## Conditions`, `## Plan`) that the code does not check.

From 01d3baf to 8251933 (2026-12-21) the answer of PLAN was a spec of the code, after the spec decomposer of the Agentic ASP Solver: predicates (kind of object of each argument, role `input`/`output`/`aux`, meaning, the requirements that define them), atomic requirements R1, R2, ... (`choice`, `derived`, `constraint`, `optimize`, `show`, with the library piece that does one whole) and notes, checked by the code without the LLM, its issues sent back to PLAN up to `ERROR_FIXES` times. Why removed: every issue the check found in the test runs of that day was about how the spec was filled in, not about the problem (on ball_sort, qwen3.8:27b: "move/3 is defined by R1, but the text of R1 does not name move", "move/3 is defined by R2, a constraint: only a choice or a derived requirement defines a predicate"; on buttons_and_scissors 13 issues such as "cell/2 is defined by size, which is not a requirement"); the first spec went back in all 5 problems; the reasoning before the answer of PLAN fell from 7,000 to 70,000 characters (free text, v6a and v6b) to 3,000 to 23,000 (spec); and no problem of the test set did better than with free text (ball_sort 10/10 in 28 minutes with free text, 4/10 and 3/10 with the spec).

**One plan.** ANALYZE and PLAN are one conversation, and its answer is the plan. An answer without a plan does not count: the plan is asked again from the same analysis (without the answers before it), with another seed, up to `ERROR_FIXES` (3) more times (`<n>_direct_plan_1.json`, `_plan_2.json`, ...; the event `direct: PLAN (plan 2)`). Until 2026-12-18 `PLANS` (3) plans went on from one analysis, each with its seed and asked to differ from the one before, and a vote (`{"best": N}`, `VOTES` asks with short reasoning) chose the best. Why removed: in the benchmarks of 2026-12-18 the plans were written with `PLANS=1`, so the vote never ran.

The code writes the plan in `notes/direct.md`. The code steps start from the plan alone: WRITE starts from the system prompt and one message with the files, the text of the problem (`The problem (problem.md):`, since 2026-12-22; problem.md then counts as read, and `cat` does not reach it, nor, since the same night, the plan in `notes/direct.md`; the checklist of the files marks both `[x]`; since 2026-12-23 `grep` does not reach the plan either, by its path or in a search of the whole folder: on ball_sort, 5292484, WRITE read it again with the pattern `.`), the plan as text, the task of the step and what WRITE asks. From 2026-12-21 to 2026-12-22 (8251933-00141d9) WRITE went on from the conversation of ANALYZE up to its last result; removed because the analysis stayed in every code step: on campus_fence (validation, 57477e6) the notes written in ANALYZE were 26,000 characters with the design in them, and the 10 attempts of DEBUG all kept that design (0/5 in 597 minutes; v6g, from the plan alone: 5/5 in 36). The later code steps on the same piece (WRITE, FIX, DEBUG, GROUND) share one compact history (since 2026-12-16): that start, then for each finished step its subject (the first with the problem and the plan; after a run, the clingo error or the report of the wrong instances), its runs of clingo (since 2026-12-22) and the answer it gave (its code). The instructions of a finished step and its other tool calls are left out. Each run of clingo is one line: the instance, the outcome (status and ground rules, or the error), and what the program held against the encoding the step started from, by the AST of both (its statements compared as text), said by what the statements are, not by their lines (a model does not count lines): the rules of a predicate, the constraints on some predicates, with how many when not all: `9. on c2: SAT, 26,367 ground rules; the program: encodings/encoding_5.lp without: the rules of side, fence; the constraints on {admin, side}; #show fence/4.; and 2 rules of its own: #show hseg/2.; #show vseg/2.` ("only:" when it keeps less than it leaves out; at most 3 new rules shown, 160 characters each). Why: on campus_fence (3037f4c, validation) DEBUG ran 9 steps, each one rebuilding the encoding part by part with clingo (36, 43, 54, 59, 88 lines...) to find which part made it UNSAT; the results of a finished step were dropped, so the next one started the same search again, and read problem.md and the instances again (3 of its 12 calls). v6g had the same history but needed one DEBUG step. The step under way adds the files as they are now, its subject and what it asks. A new plan starts a new history. A `code` command on a folder that already has a plan (another process wrote it) starts from the system prompt and the plan, as before. The first step has the plan:

```
Your plan (saved in notes/direct.md): follow what it says of the problem; the templates it names are proposals.
## Predicates
- edge(Node, Node): input. an edge
...
```

Why: until 2026-12-21 WRITE started from the system prompt and the plan alone, and read again what ANALYZE had read. In the validation of 2026-12-20 (v6g), 140 of the 235 `cat` calls read a file the conversation had read before: 53 in ANALYZE, 66 in WRITE, 21 in DEBUG.

**Reason in words, write code in clingo** (since 2026-12-25). The task of every code step says to decide in words what the next rules must say and to write them straight in a run of the tool `clingo`, and to try with a few rules what the model does not know for sure. The procedure of WRITE builds the encoding in pieces, each run before the next; until then it said "Write a first version early and run it with clingo". Why: in the WRITE steps of the test benches of 2026-12-24 (v6ooff, v6p, v6q, v6r) the model drafted 90-100 rules in its reasoning before its first run (median of the problems), about a third of them identical to others already drafted, and 50-69% of its reasoning came before that run.

**The programs run with clingo count** (since 2026-12-25). A run of the tool `clingo` on an instance is checked as the run of an encoding is, and its result ends with the outcome:

```
checked as an answer, it is right; this program is right on example, c1 (it is kept, in case your answer does worse)
checked as an answer, it is wrong: an answer set is not a solution, the checker says: ...
```

Nothing is said of a program that does not show the output the problem asks for (a piece of the encoding), of one that is given the output, of one run without an instance, or when what the instance must give is not known. A program right on all the instances is said to be the answer. The framework remembers on which instances each program was right. When the answer of the step is right on fewer of them than the best program run in it, and that program is better than the encoding kept, the program is saved as the next encoding and run on every instance, and the next step works on it; a wrong answer it takes the place of is still a failed attempt. Why: on ball_sort (v6t, 2026-12-25) the model had, after 7 runs of clingo, a program that gave an answer on the two small instances, and spent the rest of the hour making it faster on the largest. That answer was wrong (the moves were numbered with gaps: scored afterwards, 0/10), and `status: SAT` was all it was told; its only encoding, delivered when the time was up, had the same mistake: 0/10.

**A program with the facts of an instance is not an encoding** (since 2026-12-26). The same holds for a program that has facts of a predicate the instance gives. Why: on crazy_frog (v7a) a trial with the size, the start and the obstacles of the example was right on it, ended `WRITE`, and on the other instances those facts were mixed with theirs.

**A test on a known solution is not an encoding** (since 2026-12-25). A program that writes down atoms of the output, as facts or each required by a constraint (`:- not reach(c).`; one alone only when it is the whole expected output), is a run as any other for the model, but it is not checked as an answer, saved, counted among the tries, nor does it end `WRITE`. Why: on buttons_and_scissors (v7a) DIAGNOSE gave the program the known solution of the example as facts and found the rule at fault; the program was "right" on the example, 1/3 against 0/3, so it was saved as the next encoding and the diagnosis was lost.

**A run of clingo can be watched and stopped** (since 2026-12-25). A run of the tool `clingo` that has not ended after 20 s (`CLINGO_LOOK`) goes on in the background and the model has the word:

```
clingo is still running on c9: the grounding ended in 2.3 s, it has been solving for 18 s. It goes on while you think. ...
- wait: Let the run of clingo go on: its result if it ends, else where it is after 30 seconds more. ...
- stop: Stop the run of clingo now, when it takes too long to be useful. ...
```

`wait` and `stop` are in the schema only while a run goes on, each with a `comment`: what the model makes of the run. A `wait` does not count among the `TOOL_CALLS`. The model can also use another tool meanwhile: when the run has ended, its result comes with that tool's. Another run of clingo, or the answer, stops it. The limits of a run stay (60 s of grounding, 120 s of solving). The runs of an answer on every instance are not watched: the framework needs their outcome. The same holds for another run of clingo and for `stop` (since 2026-12-25): when the run before has already ended, at its end or at the limits, its result and its causes come first, not `STOPPED`.

**A template is a proposal** (since 2026-12-25). PLAN says, under each part it names, on how many things it works in the largest example, and in words what it must obtain when they are very many. The code steps are told that the templates of the plan are proposals, and to write a part themselves when the template makes the largest instance too slow. Why: in four test benches of 2026-12-24 (v6ooff, v6p, v6q, v6r) the encodings of strawberry_vanilla with a template scored 2/5, 2/5 and 3/5 (3.2-4.6 million ground rules on c3) and the one without 5/5 (1.3 million); those of crazy_frog 4/10 and 4/10 with it, 8/10 without. They are few runs: a sign, not a measure.

**The difficulty of the plan** (until 2026-12-18). After the plan of the whole problem, a vote estimated how hard its encoding was to get right in one piece (`{"difficulty": 1..5}`, `VOTES` asks), and from `DECOMPOSE_FROM` (4) the problem was decomposed at once. With `DECOMPOSE_FROM=5` in the benchmarks of v4j and v4k no problem reached it (hot_pots, hashi, fortress [3, 3, 3]; slant [4, 3, 4]): the vote cost three calls per run and decided nothing. It is gone with the decomposition of the whole problem.

After the plan there is no way back to ANALYZE: the model goes on with the code. The conversation of ANALYZE and PLAN is saved apart (`<n>_direct_plan_<k>.json`), so the reset loses nothing on the page.

Why: on 2026-12-09 gemma4:31b, implementing a subtask of ball_sort, ran clingo with `"next_step": "ANALYZE"` right after the reset, wrote the same plan again and moved to WRITE. The reset gave the same history as before, the cache gave the same answer, and the count started again at every move: 2,200 rounds and 8,800 turns in 90 minutes, until the run was stopped. With the reset only on a new plan, gemma4:31b went back to ANALYZE and wrote a new plan for subtask S1 every few minutes, and never wrote its code. The plan was then a file the model wrote with `echo` during ANALYZE, and the choice between WRITE and DECOMPOSE its own `next_step`; now the plan is an answer of its own step.

**The failures stay until the new plan.** The task of every step lists the failed attempts of its code (`Failed attempts since your last plan:`), those after the last plan. A new plan drops the failures before it.

**Tool turns.** Each message of the agent is one JSON object: the call of one tool, or its answer (below, "Tool calls as JSON"). The LLM calls tools until it writes the answer, for at most `TOOL_CALLS` (24; 12 until 2026-12-25, when 59 of 106 conversations on the code reached it) calls. Then one more turn is sent, with the message:

```
You reached the limit of tool calls: answer now, with "tool": "answer". Its "code" is the whole encoding: your best one so far, not a program that tests a part of it.
```

(ANALYZE and PLAN keep "answer now, with what you have".) Why, since 2026-12-22: on campus_fence (3037f4c) every step reached the limit, and 6 of its 9 DEBUG answers were the test program the model had in hand ("Debugging: removing white constraints to test if they cause UNSAT"), each one an attempt.

**Time limit.** A command on a problem has `TIME_LIMIT` (60) minutes (0: no limit), counted from its start. Once they are up, the next turn offers no tool: `ANALYZE` moves to `PLAN`, and every step answers at once with the message:

```
The time for this problem is up: answer now, with "tool": "answer". Its "code" is the whole encoding: your best one so far, not a program that tests a part of it. It is your last answer.
```

(ANALYZE and PLAN: "The time for this problem is up: answer now, with "tool": "answer", with what you have.") Its code is saved and run as any answer; then, unless it is right, the agent moves to `STOP` and keeps the best encoding ("60 minutes are up: stop"). With no encoding yet, `WRITE` writes one in its first turn; after a failed run, the step that follows is the last one. A turn already running when the time is up ends as usual, so a command can take up to one LLM turn (`LLM_TIMEOUT`, 10 minutes), one answer turn and one run longer. Why, since 2026-12-22: in the test bench of 63ff822 ball_sort ran 2 h 25 min with 2 encodings, 5 turns lost to the 10-minute LLM timeout and 8 empty answers in DEBUG; v6a solved it in 28 minutes.

In that turn the schema allows only the answer. A tool result is cut at 6,000 characters (`cat` excepted).

**Reasoning.** Every turn of the agent, ANALYZE included, is sent with reasoning on at the level of `THINK` (`high` by default since 2026-12-21, before empty: the model's; the v6 benchmarks ran with `THINK=low`; on when it is not a level), and the model reasons as much as it wants, as Claude Code's adaptive thinking (`thinking: {"type": "adaptive"}`, `effort: high`), which Ollama turns into reasoning on for `/api/chat`. In `ANALYZE`, `PLAN` and `FIX` a turn has no limit of tokens: `MAX_TOKENS` is 0 by default, and only `LLM_TIMEOUT` (600 s) bounds it. In `WRITE`, `DEBUG` and `GROUND` the reasoning of a turn stops at `THINK_LIMIT` (8192) tokens, since 2026-12-24: only the reasoning is counted, never the answer. The stream is closed there, and the answer is asked at once from that reasoning, as for an empty answer (below). It needs a streamed answer of Ollama. Why: in the test run v6p, 46 of the 283 reasoning turns of these steps generated more than 8192 tokens (answer included), and on water_sort `GROUND` took 47 minutes with 7 empty answers. The reasoning is kept in the saved conversation, where the page shows it, and never sent to the LLM again.

Nothing the framework writes before WRITE names ASP or code (since 2026-12-22). ANALYZE and PLAN have their own system prompt ("You study a problem, working in its folder, and explain in plain words how its solutions are made."), with only these two steps and the tools `cat`, `grep` and `echo` (PLAN also has `search_parts`, in its task); their own subject ("The problem to understand is in problem.md."); and their own words for the files (instances: "examples of the input, ... what a solution of it must give (or that it has none)"). Both say: "Here you reason and write in plain words, as a person explains the problem to another". PLAN adds: "The only names you use are those of problem.md and of the parts below; everything else you say in words, with sentences." There is no prohibition of code, since it would name it. What remains is in the files: the `.lp` names, the facts of the instances, and the formats of the problem. The code steps start a new conversation with the full system prompt, and ASP comes in their task: "The code is Answer Set Programming (ASP), for clingo. In this step you also have these tools:", `clingo` and `search_templates`, then the rules on templates and code.

Why: until then the message of ANALYZE said "This step writes the encoding", the list of files "UNSAT when it has no answer set", the system prompt listed the steps on the code, and PLAN asked for "the parts of the code in the order you will write them" while forbidding code. In the 16 problems of the two benches of 2026-12-22 that reached PLAN, the model wrote rules (`:-`) in the reasoning of ANALYZE and PLAN in 13 (412 in remote_lights, 162 in buttons_and_scissors), and the plan of ball_sort named predicates of its own (`cnt(T,B)`, `col(T,B,P)`) and fixed the horizon at 12*F.

Why, and what came before. From 2026-12-18 to 2026-12-20 this was the setting `ADAPTIVE=on` (every bench of docs/v6.md ran with it); the flag and its other side were then removed. With `ADAPTIVE=off` the turns did not reason (`think: false`), every call had `num_predict` = `MAX_TOKENS` (8192), the system prompt held ASP and all the tools, and the agent reasoned only by calling a tool `think`: the conversation so far plus a question, with reasoning on and no tools, whose conclusions were the tool result. The limit of 8192 came from the runs of 2026-12-09 (v3f, ball_sort): 95% of the calls stayed under 4,000 tokens, and the few over 8,000 took hours and gave nothing (gemma4:31b repeated "I'm done. Wait, one more thing" for 48,551 tokens, twice; qwen3.8:27b reasoned 92,005 characters in circles in DEBUG). The limit was lifted because in the first bench with reasoning in every turn (v4h, 2026-12-18), on slant, 65 turns were cut at 8192 tokens after 16-26k characters of reasoning and came back empty. The `think` tool went because in v4c 85% of its results were unusable: cut at 8192 tokens (46%), or a JSON tool call instead of conclusions (39%). In v4i, with the plain-words sentence alone and a system prompt on ASP and templates, ANALYZE on hot_pots reasoned 22-23k characters writing 43-55 rules before a search of templates; hence a system prompt without ASP.

Until 2026-12-18 the decomposer, its checker and the test generator reasoned as `THINK` says, and the votes at `VOTE_THINK` (low). Until 2026-12-11 the votes did not reason (`think: false`), because on 2026-12-09 (v3j, ball_sort) gemma4:31b reasoned 10 minutes on the vote between writing directly and decomposing (removed in version 4); two of its three answers were cut at 8192 tokens and came back empty, an empty vote counts as `false`, and the run decomposed on the one readable vote, `true`. But gpt-oss cannot turn reasoning off: told `false`, it reasons at its default level, and on 2026-12-11 (ball_sort) one difficulty vote of three reasoned 8192 tokens and came back empty. With `low` its three votes answered ([5, 4, 4]). `low` turns reasoning on for qwen3, which with `false` did not reason.

**Repeated calls.** A call identical to an earlier one in the step runs again and gets its normal result. Until 2026-12-16 it was not run when no file was written since, and its result was "Not run: you made this same call before (and no file changed since), so its result is the same as above. Change the code or the arguments, or answer."; in v4c and v4cfreeze that reply came 121 times in 395 conversations, and the model still repeated the same call up to 9 times in a row. `TOOL_CALLS` bounds the calls of a step. A file read again with `cat` in the same step starts its result with how many times the step has read it: "(you have read this file 3 times in this step)". Every `cat` result ends with a checklist of the files of the folder as they are then, each marked `[x]` when the step has already read it with `cat` (its text is above in the conversation) or `[ ]`. Since 2026-12-21 a file whose text is in the conversation cannot be read again with `cat`: in every turn the schema gives `path` of `cat` as an enum of the files of the folder the conversation has not read (its `cat` calls, those of ANALYZE included when a code step goes on from it; the tool calls of finished code steps are left out of the shared history, so their files can be read again). `grep` keeps every file and folder, and `""` for all: a file cut at 20,000 characters is read on with it. When every file has been read, `cat` is not offered. The checklist:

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

Since 2026-12-23 the procedure also says: "What you #show has the arguments of the problem's output format, never the pairs of a template: here linked/3, not tc/2." Why: on latin_diagonal (5292484) the encoding showed `assign((R,C),V)`, as `@dumbo/guess grid values` gives it, where the output format is `assign(R,C,V)`: 2 of 5 instances. The agent judged it right on its 3 instances, since those with a solution had no expected answer, and there any answer set is accepted.

**An empty answer.** A message with reasoning and no content, or one stopped by `THINK_LIMIT` or by `LLM_TIMEOUT` (600 s), is not kept: the same turn is asked again at once, without reasoning (`think: false`), with the reasoning it did in one more message:

```
You reasoned as follows, and then wrote no message:
<the reasoning>

Write now the message that follows from this reasoning, as one JSON object, without reasoning again.
```

A reasoning stopped by `THINK_LIMIT` is not finished, and since 2026-12-25 its message says so (`reasoning_stopped.md`):

```
Your reasoning was stopped here because it was long, not because it was finished:
<the reasoning>

Do not reason again: write now, as one JSON object, the message that takes the work furthest from here. When this reasoning
is enough for a first version of the code, even a partial one, write it and run it: what clingo says settles the rest.
```

Why: in v6r the model answered 18 of the 45 stops by reading a file.

**Code drafted in the reasoning** (since 2026-12-25). In the steps that write code the reasoning also stops at the first new rule it writes: the stream is read line by line, and a whole line that is a rule (a head with `:-` or `:~`, a choice, a directive, a template applied) and is not in the messages above ends it. A rule quoted from them, one inside a sentence and a sketch with "..." do not. The turn is asked again without reasoning, under a schema whose only tool is `clingo`:

```
Your reasoning was stopped here because it began to write code, where nothing checks it:
<the reasoning>

Do not write the rest in your head: run now with the tool clingo what you have so far, even a few rules, on an instance or on
facts of your own. What it gives tells you how to go on.
```

A rule that stopped a reasoning once does not stop another. The last turn of a step, which can only answer, is not stopped; nor is a server that does not stream (only Ollama does). Why: in the code steps of v6s and v6t the first new rule comes after 2,000-2,700 characters (median), and 68-77% of all the reasoning comes after it.

**The best of the programs tried** (since 2026-12-25). `TRIES` (8) counts, within a step, the whole programs (they show the output) run with the tool clingo on an instance that are wrong, too slow or stopped, and no better than the best so far. Pieces, clingo errors and a program run again are not counted; a better program starts the count again. At the limit the best of the programs tried and not yet saved is the answer of the step. When it is wrong it is a failed attempt as any other, and the next step starts with a clean history from the best encoding.

The answer keeps that reasoning as its own, the extra message is not kept, and the turn counts as one (event `turn 3: an empty answer, asked again from its reasoning, without reasoning again (21345 characters of reasoning; not counted)`). Until 2026-12-22 the reasoning of a call stopped by the timeout was lost: the turn was asked again with nothing of it, without reasoning. On ball_sort (c4e3e00) 3 turns of 10 minutes, 30 of its 66, went this way. Now what was streamed until the timeout is that reasoning (with the answer it had begun, if any). Until 2026-12-21 an empty message was an unreadable one ("Your message could not be read as one JSON object (it was cut): nothing ran. Write it again, shorter."), and the model reasoned it all again; in v6g it happened 3 times.

**The reasoning stays within a conversation.** Every turn is sent with the reasoning of the turns before it, the newest first up to 1.5 characters for each token of `NUM_CTX` (196,608 characters, about 40% of the context); older ones are left out. The next code step starts without it: the shared history keeps subjects, answers and runs of clingo. Until 2026-12-22 only the reasoning of the last message was sent. On ball_sort (b937c58) WRITE reasoned 8.5 minutes, about 12,000 tokens, up to a whole encoding ("I think the encoding is correct"), then read two instances with `cat` instead of running it; at the second one that reasoning was gone, and it started again from nothing. Ollama puts all of it into the prompt: a conversation of 91 tokens is 1,182 with one reasoning and 2,273 with two. Since then the procedure of WRITE also starts with "Write a first version early and run it with clingo; settle by running it what you cannot settle by reasoning (a bound, the length of a sequence)."

**Reasoning loops, and the temperature.** In the test runs of 2026-12-20/21 (qwen3.8:27b, `THINK=low`, `TEMPERATURE=0.6`) almost every empty answer ended in a loop: one sentence said 4 to 100 times until the end, after 5,000-70,000 characters of reasoning (up to 10 minutes), e.g. "But I can't use recursive default negation." 77 times in a reasoning of 45,548 characters. They come in a row (55 of 81 empty answers come right after another one), and by step: ANALYZE and PLAN 0%, WRITE 12%, FIX 11%, DEBUG 9%, DECOMPOSE 30%. The call of a looping turn of ball_sort (70a9029), made again 10 times with 7 other seeds in the same context, looped about once in two, with or without the reasoning of the turn before in the prompt (Ollama puts it in the prompt, even before a message of the user). Every bench of v4-v6 ran at temperature 0.6, while the parameters of qwen3.8:27b on Ollama are `temperature 1`, `top_p 0.95`, `top_k 20`, `presence_penalty 0`. At 1.0 (57477e6, 2026-12-22) the empty answers fell in the validation (3 in its first 5 problems) but not in the test (14 in 3 problems), and the results got worse: validation 18/26 on the first 5 problems against 23/26 for v6g (campus_fence 0/5 in 597 minutes, 10 attempts of DEBUG on one design, against 5/5 in 36), test ball_sort 9/10 in 285 minutes and beer_jugs 5/10 (v6a: 10/10 in 28 and 26), with more reasoning per call (ball_sort 3,800 tokens against 2,400). `TEMPERATURE` is 0.6 again. Tried before and removed: stopping an answer whose reasoning says one sentence 6 times (20ac2ab); in the validation it stopped on a rule of the problem quoted again while the model checked the example.

Before the JSON schema, in the run of 2026-12-06 with reasoning on every turn, most steps of ball_sort ended empty. The model reasoned for 5–10 minutes (up to 60,000 characters) and the reasoning stopped mid-sentence, with no answer. Asked again without reasoning, the model called tools instead of answering. Every empty answer became an encoding that does not run, and some counted as attempts:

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
| `grep` | a regular expression, an optional path | `path: text` for each match, the text alone when the path names one file; no line numbers (since 2026-12-23: with them, half of the characters of a result were not the file's) |
| `echo` | a path, the whole text | written, or the reason it is refused |
| `clingo` | code or a file (also when the name of the file is written as the code, since 2026-12-23), an optional instance | status, seconds, ground rules, clingo's messages, up to 3 answer sets (the optimal ones when the code optimizes) |
| `search_parts` | keywords (PLAN only) | the 8 library templates closest to the keywords: name and sentence, nothing of ASP |
| `search_templates` | keywords (code steps) | the 8 library templates closest to the keywords (6 by embedding, 2 by words), named as they are applied (`@dumbo/...` or `@lib/...`), and how to adapt their arguments |

**The folder `notes/` is written and never read** (since 2026-12-23). In `ANALYZE` the model writes there what it wants, under any name. Its files (and a `notes.md` outside it) are never in the list of the files, in `cat` or in `grep`, in any step: up to the plan the text of the notes is in the conversation (`PLAN` goes on from the messages of `ANALYZE`), and the code steps have the plan (`notes/direct.md`) in their first message. They stay in the folder, for who reads the run. Why: in 149 problems of 2026-12-22 and 2026-12-23 `WRITE` read the notes again 94 times, though the plan already has what counts of them (about 65% of their words), and they often hold step-by-step algorithms (Kruskal, backtracking) rather than what an ASP program says.

**Only the folder.** The tools read and write only the folder, and never its hidden files (the checker's pointer, the hidden templates): `cat` and `grep` say "there is no file" for them, also when the path names one. Code with `#include` or `#script` (outside its comments) does not run, in the clingo tool or as an encoding: "#include is not allowed: the code is ASP rules alone (the framework adds the facts of the instance); write the rules here instead". Since 2026-12-20; before, `grep` with an explicit path read a hidden file and an `#include` could read any file. In the saved runs no tool call reached outside the folder. Code with `#program` does not run either (since 2026-12-23): "#program is not allowed: the code is one program, all of it run at once; write its rules without parts". Only the part `base` is run, and the facts of the instance, written after the code, ended in its last part: on crazy_frog (9bbf894) a program in two parts ran without its facts, `SAT` with no atoms, and the model sent it seven times in 16 minutes. The clingo reminder, which listed `#program` among the directives, now forbids it.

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
| templates | WRITE; FIX of an error in a template call | how to call a template, rename its predicates, convert their arguments, check it |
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
| WRITE | after the plan; or from the plan, when the last encoding did not run or had no code | the shared history | write and templates | no |
| FIX | clingo or dumbo-asp error; new rules of a portion that cannot take its place | the shared history | fix; templates for a template call; both for an error inside a template's rules | no (`ERROR_FIXES` in a row) |
| DEBUG | wrong results | a clean one: a failed attempt closes the history | debug | yes |
| GROUND | an instance whose grounding or solving takes too long, and none wrong in time (§6) | a clean one: a failed attempt closes the history | ground | yes |
| DONE | right; tests pass | none | none | – |

**A failed attempt starts a clean history** (since 2026-12-24). After a wrong run the next step does not go on with the conversation: it starts from the system prompt and one message with the files, the problem, the plan, the list of the attempts with their outcomes, and the code and the report of the encoding kept (the best so far). Until then WRITE, DEBUG and GROUND shared one history since the plan. A clingo error is not an attempt: FIX goes on with the history it came from.

ANALYZE ends its task with this message:

```
This is the step ANALYZE: read what you need to understand the problem, its input and its output (cat, grep). Each
message is one command: with "next_step": "ANALYZE" you stay in this step. As soon as you understand the input (what
each line of it says) and the output (what a solution must show), move on with "next_step": "PLAN".
Here you reason and write in plain words, as a person explains the problem to another: what the input says, what a
solution chooses, what follows from it, what is forbidden.
```

Why "as soon as": in the runs of 2026-12-09, in ANALYZE, gemma4:31b and qwen3.8:27b (then with a `think` tool) worked out the whole encoding in their reasoning (gemma4:31b 11,500 tokens in 7 minutes, qwen3.8:27b 17,800 tokens in 6 minutes) before any plan.

When the model moves to PLAN, the next message is:

```
This is the step PLAN: explain the problem to someone who will solve it, in these sections, each under its own heading:
## Input
what the input gives, the meaning of each value and its range, as you read them;
## Output
what a solution must show, and the meaning of each of its values;
## Choices
what a solution decides: for each decision, the options the input allows;
## Derived
what follows from the input and the choices without deciding anything more: counts, what holds at each moment, what
can be reached;
## Conditions
each rule of the problem as "it is wrong when ...", with its exact scope;
## Check
how a person, given a solution, would check that it is right.
Here you reason and write in plain words, as a person explains the problem to another. The only names you use are those
of problem.md and of the parts below; everything else you say in words, with sentences.
Many problems share some parts, and these are already solved. Those closest to this problem:
- "@lib/hamiltonian cycle": Chooses one single closed loop that goes through every place exactly once and comes back to where it began.
- ... (6 in all)
You can search other parts that many problems share with this tool, as many times as you need:
- search_parts: Search the parts already solved, common to many problems: ...
Where one of these parts does what a decision, something derived or a condition says, name it there, exactly as written
(with its @), and say what of the problem it is used on. A plan can join several parts, one working on what another
gives; what no part does, you explain in words as the rest.
You can still read what you need. Then answer, with "tool": "answer", "plan": the sections and "next_step": "PLAN".
The plan is saved in notes/direct.md, for who will solve the problem.
```

**The library in PLAN.** The parts in this message are the templates of the library, and nothing says so: PLAN reads them as parts already solved, each with its name and one sentence in plain words, without predicates or code. The sentences are kept apart from the templates, which stay as they are, and a test checks that every template has one and that none names ASP. The framework searches the 6 to propose with the sentences of the problem (25 characters or more): the closest template to each, the best 6 different ones. The model searches others with `search_parts`, which compares its keywords with the same plain sentences and returns the 8 closest. The plan names the parts it uses inside Choices, Derived and Conditions, and the code steps get the interfaces of those it names ("The templates under the plan", §6). An embedder that does not answer leaves the message without the proposals. Why, since 2026-12-23: with the templates only in the code steps, none was applied and none searched in the first 19 problems of ce9e7e7, nor, with the framework proposing them under the plan, in the first 4 of 87b6ea9; WRITE started from a plan already explained without them.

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

`notes/` stays the agent's own folder, which `echo` can write and no tool reads (since 2026-12-23). The plan is saved there.

**The code chooses the first state from the folder.**
- ANALYZE and PLAN when there is no plan;
- else DEBUG or GROUND when the last encoding ran with wrong results (as after a run);
- else WRITE.

Inside a step, a clingo error leads to FIX, and an answer without code to WRITE again.

**The seed.** Every conversation on the code has the same seed, `SEED` + the number of the run of the bench. Only a step asked again because its answer had no code adds 1 for each such answer in a row: its task is the same, and with the same seed the same answer can come back. Until 2026-12-22 every conversation had a seed of its own, the seed + the number of encodings written before. After a failed encoding the message already differs (the error or the wrong instances, and the last code), so the new seed changed nothing that could be measured, and it made two runs with near seeds share most of them.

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

The answer has the fields of the step: `plan` for PLAN, `strategy` and `code` for a step that writes code. The system prompt says the format and the steps, and lists the tools as text:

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

The code reads the object, runs the tool and sends the result in a user message, as it is (until 2026-12-23 it opened with `Result of cat:`). These are the first turns of gemma4:31b on ball_sort (2026-12-09, `THINK=low`), each a few seconds:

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

1. It saves the code as the next encoding, with its strategy and the templates it applies. `\=` and `=<`, comparisons of Prolog, become `!=` and `<=`, here and in the code the tool `clingo` runs (since 2026-12-23): clingo never accepts them, so no right program changes. Why: on centered_door the first encoding of two runs did not run because of `W \= V`, though the clingo reminder forbids it.
2. It expands the templates and runs the encoding on every instance of the folder: 60 s of grounding and 120 s of solving. A program that optimizes enumerates its optimal answer sets; any other enumerates up to 3. Since 2026-12-26 an instance on which no answer is proven optimal in the 120 s is too slow, as in the scoring: before, it passed when the expected output was an answer set, or when a checker judged the answers. Why: in the benches from 2026-12-24 on, 9 encodings ended the work this way, and each time that instance was wrong in the final score.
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

Why: on 2026-12-09 (v3k, centered_door) qwen3.8:27b wrote 18 final encodings in 11 minutes, 10 of them with the same unsafe rule `node(X) :- entrance_chips(Ne), X < Ne.`; each fix, and each final encoding written again, started as if the error were new. An answer without code (an empty `code`, or JSON that cannot be read) counts as an error ("your answer has no code"), but it is not fixed like one: the step is asked its own task again, with another seed (§3, "The seed"), since the same seed can give the same empty answer. The fix prompt only says that the encoding has no code, so the task was lost: on sudoku (gpt-oss:120b, 2026-12-06) the final step from the templates answered empty twice, and the fix rewrote from scratch the direct encoding that had already failed.

**The rules it breaks** (2026-12-15 to 2026-12-20, removed). A clingo error also brought, right under it, the rules of the clingo reminder it breaks. The reminder is a list of named rules (`- Names: ...`, `- Bodies: ...`, `- Safety: ...`, 17 in all, the grounding ones included), and the same text is still whole in the system prompt. The rules are found in the lines the error names: patterns of the usual mistakes give them first (a name with an uppercase letter before `(`, `=<`, `//`, `min(`, a group of literals in parentheses, an aggregate inside arithmetic or as the head of a rule, `unsafe` in the error, prose in the code); when no pattern matches, the embedder of the template search gives the closest rules, at most 2, with a cosine of at least `CLINGO_RULES_CLOSE` (0.65). Errors that are not clingo's (no code, the wiring, dumbo-asp) get none. A real one, from g1D on centered_door:

```
Your encoding encodings/encoding_13.lp does not run:
line 13: error: syntax error, unexpected (
The rules of clingo it breaks:
- Names: a predicate or a constant starts with a lowercase letter; a variable starts with an uppercase letter and
  never takes arguments:
    ns(N) :- N = #count{ V : node(V) }.     (never Ns(N): clingo reads Ns as a variable)
    fits(J,M) :- job(J), machine(M).        (never fits(j,m): j and m are constants, not variables)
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
Failed attempts:
- F1: encoding 1, a try -> wrong, 0/1 instances right; ...
```

The task also shows the last wrong encoding with its run, and asks for a fix that is right on every instance.

**When to decompose.** Until 2026-12-18, after `DIRECT_ATTEMPTS` (3) wrong direct encodings the agent decomposed the whole problem. Why 3: in v3m (qwen3.8:27b, 2026-12-10), with 5 and a vote after each wrong encoding, the vote said "continue" every time in 4 runs, which spent 38 to 66 minutes each on direct attempts. Now a wrong encoding goes on to DEBUG, GROUND or DECOMPOSE (§6) until `MAX_ATTEMPTS` (5) attempts, then STOP.

**The best encoding.** The steps work on the encoding kept: after each run, the new encoding is kept when it is right on more instances than the one kept. When both are right on as many (at least one), the newer is kept, unless it is clearly slower: at least 1 second and twice the seconds of clingo, grounding and solving, on the instances both got right. With no instance right, the newer. Why: until 2026-12-25 the newer was always kept, and on crazy_frog the fourth of four encodings right on 2 of 3 instances took the place of the first, 8 times faster: 4/10. For a few hours the lighter was kept, by ground rules: on ball_sort it chose an encoding that was light because it allowed 16 moves in place of 32, and slower: 5/10, where the first found an answer on two more hidden instances. Then the faster was kept, by any difference: on crazy_frog (v7a) the first encoding won twice by some hundredths of a second on tiny instances, so DIAGNOSE looked into it three times, and the fourth encoding was almost the second again. A round that stops ends with the encoding kept, not with the last one; when others are right on as many instances (at least one), with the fastest of them, by any difference (since 2026-12-26). Where to go on from and what to hand over are two choices: the newer holds the last idea, the faster is more likely to end on the large instances.

Since 2026-12-21 the steps also go back to it. When a failed attempt is right on fewer instances than the encoding kept, or on as many and clearly slower (event `encoding 5 is right on fewer instances than encoding 3: the next step works on encoding 3`), the next step works on the encoding kept: the code chooses it from the run of the kept one (DEBUG, GROUND or DECOMPOSE), its task shows that encoding with its run, and says:

```
Encoding 5, your last change, was right on fewer instances than encoding 3: this step
starts again from encoding 3.
Your last encoding, encodings/encoding_3.lp, runs but gives wrong results (runs/encoding_3.json):
...
```

A clingo error is not a step back: FIX fixes the last encoding, and only an encoding that still fails after `ERROR_FIXES` fixes goes back. Until 2026-12-21 the next step worked on the last encoding, even when it was worse than the kept one.

---

## 6. The rules that ground most (GROUND)

The encoding is always written and corrected whole: nothing is decomposed. When a grounding takes too long, the framework finds the rules that ground most and tells them to GROUND.

**When.** After a run, DEBUG comes first when an instance that grounds in time is wrong, even if another instance's grounding or solving takes too long; else GROUND, when the grounding or the solving takes too long. An UNSAT where an answer set must be stays in DEBUG, however many attempts it takes.

**No DECOMPOSE** (removed on 2026-12-23). From 2026-12-22, an UNSAT that 3 DEBUG attempts in a row did not fix went to DECOMPOSE: the constraints without which the instance had an answer set, and the rules defining what they read, were rewritten alone and put back. From 2026-12-18 to 2026-12-21 it rewrote the rules that ground most. It was a step with a prompt, a history and an answer of its own; what it told the model, the constraints at fault, is in the report of the run that DEBUG reads (§7).

**The portion.** It comes from the run (§7, "Ground rules by rule of the encoding"): on the instances whose grounding was stopped, the ground rules counted in 10 s by key (the predicate of a head, `:-p` for a constraint on `p`) are summed, and the heaviest keys are taken, at most 3, until they make 80% of them. The portion is every rule of the encoding with one of those keys, and every rule that reads a heavy predicate: so the predicate whose atoms explode is inside it, and its interface is what the rest reads of it. From the rest of the encoding the code derives what the portion reads (the predicates its rules use and do not define) and what it defines for the rest (its predicates that the rest reads, shows, or that an instance's expected output names). A run whose heaviest keys are not rules of the encoding (a template's, the facts) has no portion. Neither has a run that counts fewer than `HEAVY` (100,000) ground rules: the count reads 10 s of `clingo --text`, where a recursive component still grounding prints nothing and choice rules come out as `#p_...`/`#delayed`, not counted, so the keys it names are not what explodes. On centered_door (a2563c0, encoding 2, instance c5) they were `eedge` 10,000, `xedge` 2,998, `enode` 2,000, while `in_subtree/2` (1,500² pairs) never printed; DECOMPOSE asked to rewrite rules that do not weigh, and the model looped 6 turns in a row on "rewrite the portion to ground far less". In the runs since v4, 27 of about 40 portions counted 3,000-31,000 ground rules, the right ones 240,000 or more. Such a run goes to GROUND without a portion. A toy example:

```
num(1..300).
pair(X,Y,Z) :- num(X), num(Y), num(Z), X < Y.      <- pair: 900,000 of 950,000 ground rules
sum(X,Y) :- pair(X,Y,_).                            <- reads pair: in the portion
:- sum(X,Y), X+Y > 1000.
out(X) :- sum(X,_).
#show out/1.

portion P1: lines 2, 3; reads num/1; defines sum/2
```

GROUND stays in the history it shares with WRITE, FIX and DEBUG and answers the whole encoding; its subject ends with the portion:

```
The grounding of encodings/encoding_3.lp takes too long on big. The rules that make most of its ground rules, and those that
read what they define, are lines 2, 3:
pair(X,Y,Z) :- num(X), num(Y), num(Z), X < Y.
sum(X,Y) :- pair(X,Y,_).
Their ground rules, counted on those instances:
- pair: 900000 ground rules
They grow from: pair (900,000 ground rules)
These rules read num/1 and define sum/2, which the rest of the encoding reads, shows or must give. Change these
rules; your answer is still the whole encoding.
```

**Where the grounding grows** (since 2026-12-24). The heaviest rule is often not the one to change: it only joins a predicate that is already too large. On the smallest instance whose grounding was stopped the framework counts ground rules and atoms for 10 s more (choices without their bounds, because clingo writes those only at the end), and goes from the heaviest predicate back through the largest one its rule joins, to one under 1,000 atoms or given by the instance. GROUND reads the chain, here on crazy_frog, cut:

```
1. pos, 51,667 atoms, 4,304,833 ground rules. The rule that joins most: pos(Y,(P+1)) :- path(X,Y); pos(X,P); P < F; free_count(F).
2. path, 242,046 atoms, 242,046 ground rules. The rule that joins most: { path(X,Y): link(X,Y), node(X), node(Y), X != Y }.
3. link, 242,046 atoms, 242,046 ground rules. The rule that joins most: link((I,J),(I2,J2)) :- free(I,J); free(I2,J2); I = I2; ...
4. free, 2,720 atoms, 2,720 ground rules. ...
```

The history keeps one line of it, in the subject: `They grow from: pos (4,304,833 ground rules) <- path (242,046 ground rules) <- link (...) <- free (...)`. Nothing is said when fewer than 100,000 ground rules were counted, or none of the predicates makes 40% of them: clingo was held inside one rule, and the counts do not tell which. On 21 stopped groundings of the test benchmark, 14 have a chain.

**How to write the heavy rules again** (since 2026-12-24). When every wrong instance was stopped by the time limits, GROUND also reads how to shrink the rules that ground most (at least 50,000 ground rules and 10% of those counted, or in the chain above), worked out from their form in the AST:

- a rule of 4 variables or more is split: a variable the head does not have goes, with the literals that read it, into a rule of its own that keeps only what the rest needs; one that a single atom reads becomes `_`. The split is written out and has the same answer sets. When none of the heavy rules can be split, the rules that read them are tried, since clingo may be held inside one that no count names;
- a number counted by a template along chosen links: the call goes, since the code of a template never changes;
- a choice that is itself the heaviest predicate gets fewer values, or something smaller is chosen.

Since 2026-12-26 two other forms are no longer said (a total that reads its own totals, a recursion that carries its start): they came from one problem of the benchmark, centered_door, and gave a part of its solution. For the same reason the clingo reminder has three other examples, in place of those that looked like reversible_ledger, centered_door and water_sort, and the message on a total of chosen atoms no longer says to compute it from the facts.

```
    in place of  ball_in(T2, S2+1, C, T) :- step(T), move(T, F, T2), size(T2, S2, T-1), size(F, S, T-1), ball_in(F, S, C, T-1).
        part1(F,T,C) :- size(F,S,(T-1)); ball_in(F,S,C,(T-1)).
        part2(T,T2,C) :- move(T,F,T2); part1(F,T,C).
        ball_in(T2,(S2+1),C,T) :- step(T); size(T2,S2,(T-1)); part2(T,T2,C).
```

A total of chosen atoms given to a variable of a constraint is said too, among the causes of a stopped grounding: with `S = #sum{ ... }, S > M` clingo writes the constraint once for every value `S` could have, and the message asks to compare the #sum itself. On an encoding of centered_door the grounding went from more than 50 s without an end to 72,378 rules.

Two more checks on what runs (2026-12-24): a `#sum` whose first term is the number of an element and not its value, as in `#sum{ I,S : position(I,P), score(I,S) }` (the first term joins two atoms of the case, and one other term is in one atom only; on 235 encodings of the test benchmark it speaks twice, both on wrong ones); and a condition that matches no atom is no longer said when only its number is one the instance has not, and other rules make the head true.

Measured on wrong encodings of the test benchmark, all their rules split: ball_sort from 2,293,211 to 288,840 ground rules and from 1,607,942 to 127,113; crazy_frog and centered_door gain nothing from it. The recursive total of centered_door did not end in 40 s on its largest instance, and the running sum takes 0.04 s. The history does not keep this text.

Why no full decomposition: until 2026-12-18 a hard problem was split into subtasks, each implemented and tested as a template before a final encoding wrote the rest (a vote on the difficulty of the plan, or `DIRECT_ATTEMPTS` wrong direct encodings, decided it). In the benchmarks with `DECOMPOSE_FROM=5` (v4j, v4k) no problem was decomposed, and the full decomposition rewrote the whole problem even when only one part of the encoding was at fault.

**The library.** It holds 161 templates of dumbo-asp, read from the catalogue of the installed version (0.26.1; until 2026-12-23 a copy of 30), applied as `"@dumbo/<name>"`, each with its topic, its description and the meaning of each predicate. Left out: those that do no part of a problem (utilities, debugging), those the runs cannot execute (external theories, clingo's incremental mode, preferred answer sets) and six written from runs on the benchmark's own problems. The sentences of a description that begin with "Typical uses" are cut, since they name puzzles, some of them in the benchmark. A supplementary template with the name of a dumbo-asp one is not proposed (11 of them). It also holds, since 2026-12-13, 21 supplementary templates (`core/library/supplementary.yaml`, applied as `"@lib/<name>"`): common modelling patterns of ASP, each written in the generate-define-test style of its source and naming it (the Potassco guide, *Answer Set Solving in Practice*, Lifschitz's *Answer Set Programming*, the primer of Eiter, Ianni and Krennwallner, Gebser and Schaub in AI Magazine). They are assignments (exactly one value, distinct values, a bijection, a subset with bounded size, an order respecting precedences), graph patterns (colouring, Hamiltonian cycle and path, independent set, vertex cover, clique, matching, distances from a start), grid adjacency (4 and 8 neighbours), actions and change (one action per step, a STRIPS state transition with inertia and a goal at the horizon) and resources (knapsack, bin packing, minimum set cover, no overlap on one resource). Each has tests written by hand from its description (`core/library/supplementary_tests.yaml`: facts and all the answer sets, the optimal ones when it optimizes), which a subtask applying it alone runs like dumbo-asp's. A supplementary template is defined in the program that applies it (`__template__("@lib/<name>") ... __end__.` before the call), as the templates of the subtasks are. `LIBRARY_SUPPLEMENTARY=off` leaves them out (dumbo-asp's only), for the comparisons. Why: dumbo-asp's library covers closures, paths, sets and a few puzzles, but none of the generate-and-test patterns that most encodings start from; the supplementary ones come from textbooks and guides, not from the benchmark problems, so that the library stays general (a template used by one benchmark problem only would be suspect).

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

**How templates are searched.** The text of a template that is embedded is its name, topic, description and the meaning of its predicates. `search_templates` and `search_parts` give the 6 closest by meaning, then up to 2 of the best by shared words that are not among them. The templates proposed for a problem or a plan are searched for each of its sentences: at most 2 for a sentence, only with a cosine of at least `TEMPLATE_SIMILAR` (0.6), first the closest of every sentence, then the second ones, 6 in all. When none is close enough, none is proposed. When the embedder does not answer, both searches are by words, and the history says so.

**The templates under the plan.** Since 2026-12-23 the framework searches the library for the code steps. The templates the plan names come first, all of them; the search fills the list up to 6. Each line of the sections Choices, Derived and Conditions of the plan (25 characters or more) is a query; for each one the closest templates are taken (above), and the best different ones go under the plan, in the form `search_templates` gives them:

```
Templates of the library: those your plan names, then others close to parts of it (each sentence of it was searched):
- "@lib/reachability": Compute the nodes reached (`reach/1`) from the start nodes (`start/1`) along the links (`link/2`, from, to), the start nodes included. Reads link(X,Y), start(X); defines reach(X).
Apply those that fit; several can work together, each on its part, and what one defines another can read. They are only a
start: before you write by hand a part they do not cover, search another template for it with search_templates (keywords
of that part), as many times as there are parts.
```

The plan is in the history WRITE, FIX, DEBUG and GROUND share, so they stay there; the search is made once for a plan, and an embedder that does not answer leaves the plan without them. The message asks the model to search the parts they do not cover with `search_templates`, and the procedure for applying a template is always in WRITE.

Why: from 2026-12-22 to 2026-12-23 PLAN did not see templates (their interfaces are predicates), and with the search left to the model in the code steps it never searched: 0 searches and 0 templates applied in the first 14 problems of ce9e7e7, against 11 of 13 problems with a search and 4 with a template applied in 63ff822, when PLAN searched too. leaper_tours, right in 6 minutes with `@lib/hamiltonian cycle`, was without an encoding after 28. Why a query for each sentence: a solution often joins different templates, and the plan searched whole gives templates all alike (on a grid: Sudoku, Latin Square, generate grid). On the plans of ce9e7e7 the sentences also found `@dumbo/connected graph` for discrete_tomography, and the cycle, the adjacency and the count bounds together for campus_fence. From 2026-12-20 to 2026-12-22 the templates under the plan were those the plan named.

---

## 7. Runs and their measures

**Expansion, call by call.** Each `__apply_template__` call of the library is expanded alone by dumbo-asp (0.26.1, with its parser; until 2026-12-18 an older one, patched) without registering anything. Each call's `__` helpers get a name of their own, the same at every expansion of the same code (`__step_h<16 hex>_<n>`). The encoding's own rules are appended unchanged. From the same expansion the code records the origin of every predicate:

```
reach -> reachability, ok -> encoding, (facts) -> instance
```

**Ground rules by origin.** The program is grounded with clingo's text output for at most 10 s. Each ground statement is attributed to the predicate of its head, or for a constraint to its first local predicate, and then to that predicate's origin. The run therefore reports, per instance, how many ground rules each library template, the encoding and the instance's facts make. Times cannot be split by origin: only the counts can.

**Ground rules by rule of the encoding.** The counts are also tied to the encoding's own rules. The encoding file is parsed with clingo's AST:

- each rule is keyed like the ground counts: the predicates of its head, or `:-p` for a constraint on each predicate `p` of its body;
- the `__apply_template__` calls are left out;
- each rule keeps its line in the file.

The report then lists, per instance, the 5 keys with the most ground rules, with their lines and the first rule. The own rules have one origin, so this is what shows the agent, and GROUND (§6), where the grounding goes. Encoding 17 of ball_sort on instance c1 (747,895 ground rules in all):

```
the encoding's rules with most ground rules: content (lines 18, 32, 34, 36: content(0,B,P,X) :- ball(B,P,X).): 402531;
constraints on top (line 51: #false :- mv(K,F,T); cnt((K-1),T,C); C > 0; top((K-1),T,YT); top((K-1),F,XF); YT != XF.): 134536;
top (lines 20, 42, 44, 46: top(0,B,X) :- content(0,B,P,X); cnt(0,B,C); P = C.): 90134; cnt (lines 19, 24, 26, 28: ...): 78966; ...
```

A choice rule with a bound is printed by clingo as `#delayed(n) <=> ...`, with no head predicate, so its ground rules are not counted under any key.

**Why the expected output is rejected** (since 2026-12-23, the idea from Alviano's tiger). When the program has answer sets on an instance, but the expected output is not one of them, the run takes the smallest such instance, fixes the output to the expected one and leaves out the optimization. It then says which case it is:

- constraints without which the expected output is an answer set, each with the values that violate it;
- when no one alone is enough, the constraints that reject it on their own;
- when it is not an answer set even without constraints, the atoms of it that the other rules never derive, with what the rules defining them read; or, when all are derived, the atoms that come with them.

Each run has 10 s of grounding and 10 s of solving; what clingo does not decide is not said. Only the instances of the folder are used, with the expected output the agent already reads there: never the reference encoding or the hidden instances. Where a checker judges, or no answer is given (the problems scored on a reference encoding), nothing is said: it works on 3 of the 18 test problems (centered_door, hot_pots, reversible_ledger) and 8 of the 18 of validation. On hot_pots (ce9e7e7, encoding 1), the directions were written as strings:

```
On c1, why the expected output is not an answer set: no constraint is the cause: even without constraints, the other rules
(choices and definitions) do not give it. Of its 10 atoms they never derive 10 atoms: move(1,l,4), move(10,u,2), ....
- it needs move(1,l,4), which is never derived in any answer set. move derives 40 atoms: move(1,'d',2), move(1,'d',5), move(1,'l',4), ....
```

**The answer set the checker does not accept** (since 2026-12-24). With the checker's words the report gives the atoms of the output of that answer set (at most 40, in the order of their numbers), or says that it is empty; the `clingo` tool writes `(empty: this answer set shows no atom)` where it left a blank line. Why: on ball_sort (00da114) `{ n(N) : num(N) } 1` also allowed no N, so no moves. The checker rejected that answer set, the model read only its complaint on the final state, and it looked for the mistake elsewhere until the 60 minutes were up.

```
an answer set is not a solution: it is empty, it has no atom of the output. The checker says: Wrong final state: bottle 1 is
neither empty nor filled with the same color.
```

**The statistics only when an instance is slow** (since 2026-12-25). The seconds, the ground rules by origin and the heaviest rules are in the report the model reads only when the grounding or the solving of an instance takes too long; else each instance has its status and its errors. The page, the console and `runs/encoding_K.json` always have them. Why: they were about 3,600 characters of every DEBUG message, with the sentence "show the part that grounds too much", also for a grounding of 0.03 s.

**A fix keeps the conditions of the problem** (since 2026-12-25). The procedure of DEBUG says that the report names where the error shows, not always where it is, and that after a fix each condition of the plan still has its rule. Why: on hashi (v6r) two rules were named, the model removed the right one, and the last encodings had lost a condition of the problem (2/10). The procedure of WRITE says to optimize only when the problem asks for the least or the most: on ball_sort (v6q), where any solution is accepted, the encoding scored 3/10 with a `#minimize` of its own, and without it clingo finds an answer on 7 of the 10 instances in 75 s. Since 2026-12-26 the procedure DIAGNOSE follows for a slow encoding says it too, and the model reads a note (`note: this program optimizes ...`) whenever a program of its own optimizes, in the result of the tool `clingo` and in the report of an encoding. Why: on water_sort (v7b) DIAGNOSE added a `#minimize` "to guide the solver"; the encoding scored 5/10, and without that line clingo finds an answer on each of the 5 lost instances in less than 60 s.

**Whether the encoding admits a known valid output** (since 2026-12-23). The statements of the LPCP contests show the answer of their example, and the folder now has it. When it is the only answer, or the optimum, it is `example.expected`, compared like the others (4 test problems, 8 of validation; for minizinc_derby by the score of the order, not by its atoms). When the checker accepts many answers it is `example.possible`: one of them, not always the best (11 test problems, 8 of validation). It never decides whether an instance is right. When a run is wrong, the output is fixed to it, the optimization is left out, and the report says one of two things:

- it is an answer set: the rules do not forbid too much there. When the run is only too slow, what lacks is time, as for crazy_frog;
- it is not: what rejects it, found as for an expected output, with the warning that this is no mistake when the encoding leaves it out on purpose. When the only errors are time limits this is not looked for or said: a correct ball_sort encoding rejects it to break symmetries.

```
On example, the known valid output (example.possible) is an answer set of the encoding, its optimization aside: its rules do
not forbid too much there.
```

Every answer was converted from the contest's text and verified, by the checker where there is one. No answer is given for sudoku, latin_diagonal and graeco_latin, which are not from the LPCP, nor for remote_lights and street_builder, whose example is also a hidden instance: it would give away one that is scored.

**Why a program is UNSAT.** When the program is UNSAT on an instance that must have an answer set, the run takes the smallest such instance and removes the program's constraints one at a time (rules with an empty head, from the AST of the program with its templates expanded; all of them since 2026-12-22, at most 30 before; each run with 10 s of grounding and 10 s of solving). The report says without which constraints the program has an answer set: an own constraint with its line in the encoding, a template's constraint with the template's name. If no constraint alone does it, every two are removed together (since 2026-12-22), and the report names the pairs without which it has one; if none does, the report says so: the cause is in the rules or the choices. On sudoku, encoding 6 counted over every block at once, because `B` occurs only inside the `#count`:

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

**How a violation comes about** (since 2026-12-24). In the same answer set the framework goes from the constraint back, rule by rule, to what the choices take, without the LLM. On an encoding whose diagonals make cycles (slant):

```
#false :- cycle(_).
  cycle((1,1)): by cycle(X) :- link(X,Y); __path(Y,X), from link((1,1),(2,2)), __path((2,2),(1,1))
  link((1,1),(2,2)): by link((R,C),((R+1),(C+1))) :- bridge(R,C,b); cell(R,C), from bridge(1,1,b)
  __path((2,2),(1,1)): by __path(X,Y) :- link(X,Y), from link((2,2),(1,1))
  link((2,2),(1,1)): by link(((R+1),(C+1)),(R,C)) :- bridge(R,C,b); cell(R,C), from bridge(1,1,b)
  bridge(1,1,b): chosen by 1 <= { bridge(R,C,b); bridge(R,C,f) } <= 1 :- cell(R,C)
```

One diagonal, linked in both directions, is already a cycle: the rule to fix is the one of the links, not the constraint. It is a list and not a tree, to stay short: what only the instance decides is left out, a recursive rule is said once ("39 times in a row, from ..."), an aggregate shows 4 of the elements it counts, the atoms of one choice are on one line, and at most 8 atoms a constraint are followed; an atom that is not true names the one condition it lacks, when it lacks only one. All of it is cut at 4,000 characters (on 20 UNSAT encodings of the test benchmark: at most 1,600). It is in what DEBUG asks, not in its subject, so the history does not keep it: there only the constraint with its values stays. When every line is as meant, the constraint itself is wrong.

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

At a terminal, solve and code show the round on a screen instead of the log (`--plain`: the log). The screen reads the same progress events, in the same process, with the arguments and the result of every tool call uncut; the live log keeps them cut. A box takes notes for the model: before each turn the loop asks for the new ones and appends them to the conversation as a user message:

```
The user, who is following your work, wrote:
- the edges are directed
```

The notes are also kept in the history the code steps share, and in the first message of a step that starts from the plan. With no note, the messages are those of a run without the screen.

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

The encoding the round ends with is scored on **every** instance, with 60 s of grounding and 120 s of solving, the same limits as the runs of the agent and the tool `clingo` (since 2026-12-23; before, the tool had 30 and 30, the runs 30 and 120, the scoring 60 and 180, so scores from before may be higher on slow encodings). It is the right encoding, or the best one kept (§5), taken as it ran, with its templates expanded as they were then:

| criterion | an instance is correct when |
|---|---|
| checker | the contest's checker accepts the first answer set |
| reference | the projected answer sets equal those of the reference encoding (up to 1,000; beyond that the result is inconclusive) |
| official | there is a unique answer set, equal to the official solution |
| derby | every answer set is an order whose entertainment equals the official optimum |

Results are given for all instances and for the hidden ones.

**Statistics.** Every call that reaches the LLM server adds a record to the usage of the run. The record carries:
- the piece of code it was for (`direct`) and the step (`ANALYZE`, `PLAN`, `WRITE`, `FIX`, `DEBUG`, `GROUND`);
- the tokens read (`prompt_eval_count`: the whole conversation, sent again at every call) and generated (`eval_count`, reasoning included);
- the seconds, whether it reasoned, and whether it was cut (by `MAX_TOKENS` when set, or by the server), empty, timed out or not readable by the server.

The agent also times its tools and the runs of its code on the instances under the same tags. Each run keeps its records in `usage.jsonl`, one JSON object per line:

```
{"where": "direct", "state": "WRITE", "kind": "llm", "seconds": 41.2, "reasoning": false, "read": 9393, "generated": 612, "cut": false, "empty": false}
{"where": "direct", "state": "WRITE", "kind": "tool", "seconds": 3.1, "tool": "clingo"}
{"where": "direct", "state": "WRITE", "kind": "run", "seconds": 12.4}
```

`summary.md` ends with a section "Statistics", summed from them and from the folder of each run:
- the portions told to GROUND;
- the answers cut (by `MAX_TOKENS` when set, or by the server), the empty ones, the timeouts, the tool calls the server could not read;
- one row per run: encodings, failed attempts, portions, tokens read and generated, the mean and the largest prompt, the largest as a share of the context window (`NUM_CTX`, or the model's maximum as Ollama's `/api/show` gives it: 262,144 for qwen3.8:27b), the calls over half of it;
- per step: LLM calls, tokens, the largest prompt, and the seconds (LLM, tools, runs);
- the tool calls by tool.

Why: the run v3l (qwen3.8:27b, 2026-12-09) was stopped for its cost (ball_sort 2.2 M tokens, centered_door 1.8 M), and the summary gave one total of tokens and seconds per run. It could not say which step spent them, whether they were read or generated, or how close the prompts came to the window.

---

## 11. The LLM layer

- **API.** Native Ollama API, streamed, with progress events every 4 s. Transport errors and 5xx answers are retried after 30, 120 and 300 s.
- **Seeds.** The conversations on the code have one seed (§3, "The seed"); a plan asked again has seed + its number. (Until 2026-12-18 the votes were independent calls with seed, seed + 1, ...)
- **Limit.** None by default: `num_predict` = -1, and only `LLM_TIMEOUT` (600 s) bounds an answer; `MAX_TOKENS` sets one, reasoning included (§3, "Reasoning"). `THINK_LIMIT` (8192) stops the reasoning alone, in `WRITE`, `DEBUG` and `GROUND`.
- **Models.** The code defaults are the sampling Qwen advises with reasoning (`qwen3.8:27b`: 0.6, 0.95, 20). The benchmark now runs `gpt-oss:120b` on laia-1 gpu-0, with its own advised sampling passed in the environment: `TEMPERATURE=1.0 TOP_P=1.0 TOP_K=0`. On sudoku (2026-12-06), Qwen had no right encoding after more than 20 minutes: its hidden reasoning was long, and some answers came back empty after 7 minutes or more. gpt-oss:120b solved 4/4 instances in 15 minutes. gpt-oss also answers empty at times, but after 10–70 s.
- **Time.** The target is about 20 minutes per problem on average, with no hard limit: a problem can take longer, and the round always ends with an encoding. The first run of the 9 problems on gpt-oss:120b (2026-12-06) took 51 minutes on ball_sort (0/10, 355 LLM calls, 1.8 M tokens) and 55 minutes on buttons_and_scissors (0/10, 265 calls) before it was restarted with the changes of §3 (templates without their wrapping) and §5 (the encoding kept).

---

## 12. Configuration

| setting | default | effect |
|---|---|---|
| `--workers` | the LLM of the settings | servers and strategy |
| `TIME_LIMIT` | 60 | minutes of a command on a problem: then the step in progress answers at once (no tools), its code runs, and STOP with the best encoding (0: no limit) |
| `MAX_ATTEMPTS` | 10 | failed attempts of the encoding (wrong, too slow, grounding too long), then STOP with the best one (5 until 2026-12-19: in v4l hashi, solved at the 5th attempt in one run, stopped at 5 in the next; on 2026-12-17 hashi with 10 attempts was right at the 5th) |
| `HIDE_TEMPLATES` | (none) | templates the agent neither sees (search, PLAN) nor applies (a run or a clingo call that applies one does not run): names or glob patterns, comma-separated; a folder adds its own in `.hide_templates`, which the bench writes from `hide_templates` in a problem's `meta.yaml`: sudoku, latin_diagonal and graeco_latin hide the five dumbo-asp templates that solve them whole (Sudoku, Latin Square, Diagonal Latin Square, Graeco-Latin squares, Diagonal Graeco-Latin squares), since 2026-12-20 |
| `ERROR_FIXES` | 3 | clingo-error fixes in a row |
| `TOOL_CALLS` | 24 | tool calls in one step (only a new plan starts the count again) before only the answer can be written |
| `TEMPLATE_SIMILAR` | 0.6 | the least cosine between a sentence of the problem or of the plan and a template proposed for it |
| `LIBRARY_SUPPLEMENTARY` | on | the supplementary templates (`@lib/`) in the library; `off`: dumbo-asp's only |
| `TRIALS` | on | the runs of the tool `clingo` are checked as answers, and the best program run is saved when the answer of its step does worse; `off`: neither |
| `CLINGO_LOOK` | 20 | seconds of a run of the tool `clingo` after which the model has the word while it goes on; 0: it waits for the end |
| `TEMPLATES` | on | `off` (an ablation): no templates, neither proposed, nor searched, nor applied |
| `AST_HINTS` | on | `off` (an ablation): nothing that the parsed code says: causes of an error, of a wrong answer, of a heavy grounding; what clingo says, the check of the answers and the seconds stay |
| `PLANNING` | on | `off` (an ablation): no ANALYZE and PLAN; WRITE starts from the problem, and has no templates proposed for a plan |
| `CNL` | off | `on`: DEBUG reads the wrong encoding in words, and the clingo reminder says each form of rule with the same sentences (`clingo.md`); `off`: no words, and the reminder as it was before them (`clingo_plain.md`), to measure whether they help |
| `MAX_TOKENS` | 0 | tokens of one LLM answer, reasoning included (0: no limit, only `LLM_TIMEOUT`) |
| `TRIES` | 8 | whole programs run with clingo in a step, in a row, wrong or too slow and no better than the best: then the best one is the answer of the step (0: no limit) |
| `LOOK_RUNS` | 6 | runs of clingo in `DIAGNOSE`, then it answers |
| `THINK_LIMIT` | 8192 | tokens of reasoning of a turn of `WRITE` and `DIAGNOSE`, then the answer is asked from it (0: no limit) |
| `RESULT_CHARS` / `CAT_CHARS` | 6000 / 20000 | a tool result is cut at this length / `cat` gives a file whole up to this |
| `TOOL_GROUND` / `TOOL_SOLVE` | 60 / 120 | seconds of grounding / of solving of the tool `clingo` |
| `THINK` / `TEMPERATURE` / `TOP_P` / `TOP_K` / `SEED` | `true` / 0.6 / 0.95 / 20 / 0 | reasoning of every turn of the agent; sampling |
| `NUM_CTX` | 131072 | context size of Ollama, in tokens (qwen3.8:27b: up to 262144, in 17 GB of VRAM) |
| `LLM_TIMEOUT` | 600 | seconds per LLM call |

Every variable is read where it is used, as `env("NAME", default)  # meaning`, and those of the LLM in one table of the LLM layer (variable, default, meaning). The console's `help` lists them all from the code: `NAME=default  meaning`, one per line; `env` shows the value each one has for the next command and where it comes from.
