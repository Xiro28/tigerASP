# tigerASP: how the pipeline is implemented

This document follows one run from the problem text to the scored program, stage by stage. For each stage it shows what the stage receives, what it must return, and what the code derives from it.

The examples come from a real run of version 52 on **Hashi**: verified in one round, 10/10 instances correct. Everything shown is real data from that run, except a few excerpts marked as shortened. In expanded code, only the random suffixes of local predicates change from run to run.

---

## 0. For the paper

### Method in one paragraph

tigerASP generates an ASP encoding from a natural-language problem statement with one open-weight LLM, used in several roles.

1. **Decompose.** A decomposer splits the problem into small, **neutral** subtasks. A neutral subtask is a generic pattern with its own predicate names, plus a renaming onto the problem's predicates. For each subtask, the decomposer may retrieve a matching template from a library by embedding search.
2. **Test.** Every subtask gets executable tests before any code exists: small facts plus *all* expected answer sets.
3. **Write.** An independent writer implements each subtask without seeing the problem. It runs its code through a tool that applies exactly the acceptance criteria: syntax, interface, tests, and measured grounding size.
4. **Template and assemble.** Accepted code becomes a stateless dumbo-asp template. The program is assembled purely from templates and renamings, run with clingo on the seen instances, and judged by an LLM validator that may report only problems it has demonstrated with clingo.
5. **Repair.** Each problem goes back where it lies: to the subtask's writer for its code, or to a restricted fixer for the wiring. Subtasks that still fail are decomposed again, each as a problem of its own, while the rest of the program is kept.

### Key design choices and why

| choice | rationale |
|---|---|
| **Neutral subtasks + renaming** | Code written without the story of the problem can be checked against its interface, tested on made-up facts, and reused (the same template applied twice with different renamings). It also stops the LLM from solving the whole problem in one place. |
| **Retrieval of library templates** (embedding search, the catalogue never in the prompt) | It reuses verified encodings: graph connectivity, grid generation, Latin squares. The prompt stays small as the library grows. |
| **Tests before code, with all answer sets** | Comparing *every* answer set (projected on the outputs) catches both missing and spurious solutions. A single example answer would not. |
| **Acceptance = the writer's own tool** | The writer sees, before answering, exactly what will accept or reject its code. Its final answer is re-run, and that run decides. |
| **Measured size feedback** | Grounding blow-ups are the main failure of LLM-written ASP. The writer gets the ground-rule counts of its own predicates, measured by clingo on the largest seen instance, not a vague "too slow". Code still too big is rewritten specifically for the problem, then sent back to the decomposer. |
| **Programs made only of templates** | Every helper predicate is local (fresh name per application), so subtasks cannot clash. Costs are tagged per subtask, so weak constraints of different subtasks add up instead of merging. |
| **Evidence-only validator** | The LLM judge may report only problems it has shown with clingo, and it must say where each one is. This reduces hallucinated objections and makes repair local. |
| **Localized repair** | Code problems go to the writer who owns the code and remembers its attempts. Wiring problems go to a fixer limited to small changes of renamings and adapters. Only failing subtasks are decomposed again. |
| **Bounded conversation memory** | Each role keeps only its task and its last turn, and a writer keeps only its last tool run. This cuts the prompt tokens processed per call. |

### Terminology

| term | meaning |
|---|---|
| subtask | one pattern of the problem: goal, description, `in` (predicates read), `visible` (predicates defined) |
| neutral | written with generic predicate names, independent of the problem's story |
| renaming | the map from a subtask's predicate names to the problem's predicates |
| adapter | rules that build a subtask's `in` from an instance input of another shape |
| wiring | the renaming plus the adapters of a subtask |
| template | a dumbo-asp template; library templates are `@dumbo/...`, generated ones `tiger/Sk` |
| attempt | one answer of a writer (up to 3 per subtask) |
| fix round | one assemble–run–validate–repair cycle of the composer (up to 2) |
| round | one pass of the whole pipeline; a failed round re-decomposes only the failing subtasks (up to 3) |
| seen / hidden instances | the 2 instances the pipeline may run on (smallest, largest) / the instances used only for scoring |

### Algorithm

```
solve(problem P, library L):
  D ← Decompose(P, search(L))                    # subtasks with renaming, adapters, templates
  D ← Review(P, D)                               # each subtask alone, then the whole; ≤ 3 rounds
  for round = 1..3:
    for s ∈ D not yet written:  T[s] ← tests(s) # library template's tests, else template designer
    for s ∈ D in dependency order (2 in parallel), not yet written:
      for attempt = 1..3:
        code ← Writer(s, T[s]) using run_code   # checks + tests + size, before answering
        if checks(code) ∧ tests(code) ∧ size(code): break
        if too big twice: rewrite code specific to P; if still too big: mark s failing
    for fix = 1..2:
      Π ← assemble(templates(D), wirings(D))     # dumbo-asp expansion
      R ← clingo(Π, example + seen instances)
      V ← Composer(P, Π, R) with clingo tools    # rewires itself (≤ 6 rules per subtask), then OK | problems at S_k | WRONG
      if V = OK: return Π
      route problems: code → Writer(S_k) continues
    F ← failing subtasks (named by the composer, too big, rejected)
    if F = ∅: D ← Decompose(P, errors) entirely
    else for s ∈ F: D ← D[s ↦ Review(Decompose(s as a problem: in as facts, visible as output, failure))]
  return Π
```

### Experimental setup (current)

**Model.**
- `qwen3.8:27b` for every role, served by Ollama, with reasoning on, temperature 0, and seed = run number.
- Template retrieval uses `qwen3-embedding:8b`.

**Problems: 18 problems, 136 instances.**

| group | problems | criterion |
|---|---|---|
| contest problems with many solutions (LP/CP Programming Contest) | ball_sort, beer_jugs, buttons_and_scissors, crazy_frog, fortress, hashi, pipes, robeep, slant, strawberry_vanilla, water_sort | the contest's checker accepts the first answer set |
| coverage problems | sudoku, latin_diagonal, graeco_latin | projected answer sets equal to a reference encoding's (up to 1,000) |
| problems with an official unique solution | centered_door, hot_pots, reversible_ledger | exactly one answer set, equal to the official one |
| optimization | minizinc_derby | every answer set reaches the official optimum |

The three coverage problems are in the benchmark **on purpose**: each has a matching library template, and they test whether the decomposer maps the problem directly onto it.

**Seen vs hidden.** For each problem the pipeline may run only the smallest and the largest instance. All other instances are hidden and only scored, and results are reported both on all instances and on hidden ones only. Problem texts contain only the definition, with no hints; only ambiguities of the original texts were fixed.

**Baseline.** agentic-asp-solver, unchanged, is a solver agent and a validator agent iterating on one program through clingo tools. It runs with the same model, decoding, server and context. A second configuration adds tigerASP's short clingo reminder to its solver prompt. The baseline sees no instance, so all of its instances are hidden; compare on hidden instances.

**What is recorded per run:**
- correct instances, all and hidden;
- outcome;
- rounds;
- the state of each subtask;
- LLM calls, tokens and wall time.

**Caveats for the paper:**
- **These are development results.** The system was built looking at these scores, hidden instances included. A final evaluation needs problems or instances not used during development.
- **Single runs are noisy.** At temperature 0 different runs still differ (the server is not deterministic, and timeouts depend on load). Report several runs per problem.
- **Cached runs are not independent trials.** The LLM answer cache can replay earlier answers, so independent trials must run with the cache off.

---

## 1. Overview

```
problem text
  │
  ▼
decomposer (LLM + search_templates) ──► checker (LLM: each subtask alone, then the whole) ──┐
  ▲                                                                                       │ up to 3 reviews
  └───────────────────────────── corrected decomposition ◄────────────────────────────────┘
  │
  ▼
tests per subtask: library template tests, or template designer (LLM)
  │
  ▼
writers (LLM + run_code), 2 in parallel, in dependency order
  │  code that passes → templater (code only) → stateless dumbo-asp template "tiger/Sk"
  ▼
composer: assemble (code) → clingo on the examples → its LLM (+ clingo tools)
  │           ▲               ▲                        │
  │           │               └── rewire: the composer changes calls and adapters itself, the program runs again at once
  │           └── problem in a subtask's code ─────────┘→ that subtask's writer continues its conversation
  │  still failing after 2 fix rounds
  ▼
next round: only the failing subtasks are decomposed again (up to 3 rounds)
  │
  ▼
program → scored on every instance (most of them hidden from the pipeline)
```

| stage | who works | tools | sees the problem? | limit |
|---|---|---|---|---|
| decomposer | LLM | `search_templates` | yes | asked again once if unreadable |
| checker | LLM | none | yes | 3 review rounds |
| template designer | LLM | none | no | asked again once if a test is unusable |
| writer | LLM | `run_code` | no (yes when rewriting *specific*) | 3 attempts, 12 tool turns each |
| templater | code | n/a | n/a | n/a |
| composer | code + clingo + LLM (one agent) | `run_clingo`, `run_program`, `rewire` | yes | 30 s grounding, 120 s solving per example; 12 tool turns; 6 wiring rules changed per subtask |
| whole pipeline | n/a | n/a | n/a | 3 rounds; 2 fix rounds per round |

A single model plays every LLM role: `qwen3.8:27b` through the native Ollama API, with reasoning on, temperature 0, and seed equal to the run number. Each role has its own system prompt and its own conversation.

---

## 2. Running example: Hashi

**The problem.** Islands sit on a grid. One or two bridges connect islands in the same row or column. Bridges may not cross each other or pass over islands. Each island needs exactly its number of bridges, and all islands must be connected.

**Instance format:**

```
grid_size(7,7).
island(1,1,3). island(1,3,2). island(1,5,3). island(1,7,3). island(2,2,1). island(2,6,2). ...
```

**Output:** `bridge(R1,C1,R2,C2,N)`.

**What the pipeline sees and what it doesn't:**

- It sees the problem text and two instances of the benchmark, the smallest and the largest (50×40 here).
- The other 9 instances are hidden; they are used only for scoring.
- The problem text has no hints added. Only ambiguities of the original contest text were fixed.

---

## 3. Decomposer

**Idea.** The decomposer splits the problem into the smallest independent pieces, one pattern each, as if handing them to a team of ASP developers who never see the problem. Each piece is a **neutral subtask**: generic predicate names, plus a renaming onto the problem's predicates. Neutral code can be checked, tested and reused on its own, without the story of the problem.

**What it receives.** The system prompt holds the rules of the decomposition and the answer format. The user message is the problem text.

**The `search_templates` tool.** The library catalogue (30 templates: dumbo-asp's library plus a few added for tigerASP) is never in the prompt. The decomposer queries it with keywords instead:

- The query and each template's description are embedded with `qwen3-embedding:8b`. The query is embedded with an instruction prefix, and the templates' embeddings are computed once per server.
- The tool returns the 8 closest templates, one line each: name, description, and the predicates read and defined.

In the Hashi run the decomposer issued four searches in one turn:

```
>>> search_templates {"keywords": "grid, same row, same column, no obstacle between, candidate"}
>>> search_templates {"keywords": "graph, degree, exactly, bridges, selection"}
>>> search_templates {"keywords": "crossing, segments, horizontal, vertical, no cross"}
>>> search_templates {"keywords": "graph, connectivity, connected, reachability"}
<<< search_templates:
- "connected graph": Verify that the directed graph encoded by predicates `node/1` and `link/2` is
  connected (i.e., every node reaches all other nodes). Reads link(X,Y), node(Y); defines nothing.
- ...
```

**What it must return.** Tagged blocks, with one JSON object per subtask:

```
<output>bridge/5</output>
<example></example>
<expected></expected>
<subtask>
{
  "goal": "For every candidate pair, select 0, 1, or 2 bridges so that each island ...",
  "description": "candidate(R1,C1,R2,C2): a valid pair of islands ... bridge(R1,C1,R2,C2,N): N bridges ...",
  "in": "candidate/4, island/3",
  "visible": "bridge/5",
  "rename": {"candidate": "candidate", "island": "island", "bridge": "bridge"},
  "adapters": ""
}
</subtask>
...
```

A subtask with the same pattern as an earlier one is written as `{"reuse": "S1", "rename": ...}`: the same template is applied again with another wiring.

**What the code derives.** The blocks are parsed into a list of subtask records, and the interface is computed from them:

- **Instance inputs:** the predicates read and never defined.
- **Output:** the predicates the problem shows.

Structural checks run on the result. A failure is sent back to the decomposer with the reason. The checks:

- every `in` and `visible` is renamed onto a predicate of the problem;
- every `in` is an input of the instance, the `visible` of another subtask, or what an adapter defines;
- no two subtasks define the same predicate;
- every output of the problem is defined by exactly one subtask;
- adapters parse and never define what a subtask defines.

---

## 4. Checker of the decomposition

A second conversation reviews the decomposition, in up to 3 rounds. Each round has two passes:

1. **Each subtask alone.** One call per subtask, with only the problem and that subtask. The question is whether a developer can write it from its description alone, with neutral names and the exact scope of the problem's rule. The answer is OK or the issues of that subtask.
2. **The whole decomposition.** One call, headed by the evaluations from pass 1. The checker reconsiders each evaluation with the whole in view; an issue may be handled by another subtask, and coverage and interfaces show only here. It answers either OK or the complete corrected decomposition, in the decomposer's format.

A corrected decomposition replaces the previous one and is reviewed again. One that cannot be read is discarded.

In the Hashi run, round 1 objected to the story vocabulary:

> **Neutrality:** the goal, description, and predicate names use story-specific vocabulary ("island", "bridge", ...). A neutral subtask should speak of a generic pattern, e.g. `node/3` and `pair/4`, and the rename should map `node → island`, `pair → candidate`.

The review history was `corrected → OK`. The final decomposition:

```
S1 goal: Given nodes placed on a grid, compute all unordered pairs of distinct nodes that share a row
         or a column with no other node strictly between them.
   in: node/3   visible: pair/4          rename: node -> island, pair -> candidate
S2 goal: For every candidate pair, select a multiplicity of 0, 1, or 2 so that each node is incident
         to exactly its required total.
   in: pair/4, node/3   visible: link/5  rename: pair -> candidate, node -> island, link -> bridge
S3 goal: Ensure that no two selected axis-aligned grid segments share any interior cell.
   in: link/5   visible: -              rename: link -> bridge
S4 goal: Ensure the graph defined by the selected links over the nodes is connected.
   in: link/2, node/1   visible: -      rename: link -> bridge_link, node -> bridge_node
   adapters: bridge_link((R1,C1),(R2,C2)) :- bridge(R1,C1,R2,C2,_).
             bridge_link((R2,C2),(R1,C1)) :- bridge(R1,C1,R2,C2,_).
             bridge_node((R,C)) :- island(R,C,_).
   templates: connected graph
```

The decomposer never says how to write a subtask, and it writes no tests and no code.

---

## 5. Tests of each subtask

Tests exist before any code is written. A test is:

- facts over the subtask's `in`;
- **all** the expected answer sets, projected on its `visible`. For a subtask that optimizes, these are the optimal answer sets.

Tests come from one of two sources:

- **Library tests.** A subtask that applies exactly one library template gets that template's tests: dumbo-asp's own, or tests written for tigerASP where dumbo-asp has none. They are renamed the way the writer renames the template.
- **The template designer.** Every other subtask gets 2–3 tests from the template designer, which sees only the subtask, never the problem. Its answer for S2:

```
<tests>
[
{"case": "two nodes, one pair, both need 1: unique link with N=1",
 "facts": "pair(1,1,2,2). node(1,1,1). node(2,2,1).", "answers": ["link(1,1,2,2,1)"]},
{"case": "two nodes, one pair, need 1 and 2: infeasible",
 "facts": "pair(1,1,2,2). node(1,1,1). node(2,2,2).", "answers": []},
{"case": "two pairs sharing a node: sum constraint forces N=1 on each",
 "facts": "pair(1,1,2,2). pair(1,1,3,3). node(1,1,2). node(2,2,1). node(3,3,1).",
 "answers": ["link(1,1,2,2,1) link(1,1,3,3,1)"]}
]
</tests>
```

**Reading and running the tests.**

- One string is one whole answer set, and `[]` means no answer set.
- A test that cannot be used, such as atoms outside the interface, unparsable facts, or facts that repeat an atom (`val(3). val(3).` is one fact, so a total of 6 can never be reached), is sent back once with the reason. The usable tests are kept.
- **Running a test:** up to 50 answer sets of the code are enumerated (the optimal ones under `#minimize`/`#maximize`), projected on `visible`, and compared as a set with the expected ones.

---

## 6. Writers

**What a writer sees.** A writer gets one subtask and never the problem, because the code must stay neutral. Its message:

```
Subtask: For every candidate pair, select a multiplicity of 0, 1, or 2 so that each node is incident to
exactly its required total.
Description: pair(R1,C1,R2,C2): a candidate connection between two nodes. node(R,C,V): ...
In: pair/4, node/3
Visible: link/5
```

A subtask with library templates also gets each template: its code, its predicates, and how to apply it. The writer applies it with `__apply_template__("@dumbo/name", (template_pred, new_name), ...)`, plus *adapter* rules with plain helper names.

**The `run_code` tool.** The writer works in a conversation with one tool. `run_code` runs on the given code exactly what decides acceptance:

1. **Syntax and interface checks.**
   - The code parses, through dumbo-asp, which expands the template calls.
   - It defines every `visible`, and never defines an `in`.
   - It uses only its `in`, its `visible` and its own helpers.
   - In every `#sum`, weak constraint and `#minimize` element, the tuple keeps the variables of the condition, so that equal tuples are not counted once.
   - It grounds with the `in` predicates declared `#defined`, without errors or warnings.
2. **The tests** of the subtask.
3. **The size check**, described below.

Real call and result:

```
>>> run_code {"code": "0 { link(R1,C1,R2,C2,1) ; link(R1,C1,R2,C2,2) } 1 :- pair(R1,C1,R2,C2).\n
                       incident(R,C,N,R1,C1,R2,C2) :- link(R1,C1,R2,C2,N), R = R1, C = C1. ..."}
<<< run_code:
The code passed the syntax and interface checks.
Test 1: two nodes, one pair, both need 1: unique link with N=1: facts pair(1,1,2,2). node(1,1,1).
node(2,2,1).; it must have exactly 1 answer set: {link(1,1,2,2,1)}.
...
The tests passed.
```

**What the writer must return.** Its explanation in `<how>`, then the code:

```
<how>
For every candidate pair, choose at most one of the two possible link atoms (multiplicity 1 or 2) ...
A helper `incident/7` records each link for each of its endpoints while keeping the full link identity,
so sums count distinct links correctly. ...
</how>

```asp
0 { link(R1,C1,R2,C2,1) ; link(R1,C1,R2,C2,2) } 1 :- pair(R1,C1,R2,C2).
...
```
```

The final answer goes through the same checks once more, and that run decides. On failure, the writer gets what the checks found, and a new attempt continues the same conversation, up to 3 attempts. After 12 tool turns, the writer is asked for its final answer without tools.

**Size check.** It runs after the tests pass:

1. The writer's code, together with the subtasks it reads from, is assembled and grounded on the largest seen instance, with a 30 s limit.
2. If grounding is stopped, clingo grounds again for 10 s, and the ground rules are counted by head predicate.
3. If one of the writer's predicates reached 100,000 ground rules, the writer gets those counts, never the instance, and must rewrite.

After 2 "too big" measurements, the subtask's template is set aside, and the writer rewrites the code *specific* to this problem: it now gets the problem text and the problem's predicate names. If the code is still too big, it is marked for the decomposer (section 9).

**Scheduling.** Up to 2 writers run in parallel. A subtask starts when every subtask it reads from has been written.

**States.** Each subtask ends in one state:

| state | meaning |
|---|---|
| passed | checks and tests pass |
| untested | checks pass, and there are no tests |
| kept: tests fail | checks pass, a test fails; the code is kept |
| kept: too big | checks pass, still too big after the specific rewrite; the code is kept |
| rejected | the code never passed the checks; the program cannot be assembled without it |

---

## 7. Templater (code, no LLM)

Accepted code becomes a **stateless** dumbo-asp template named `tiger/<id>`. It is defined and applied inside the same program and never registered.

How the code is transformed:

- **Helper predicates become local.** Every predicate other than `in` and `visible` is prefixed with `__`. dumbo-asp then gives local predicates a fresh UUID at every application. The writer never hears of `__`.
- **Cost tagging.** The id of the subtask is appended to every weak-constraint and optimization tuple, so `[1@1,X]` becomes `[1@1,X,s3]`. clingo counts equal tuples once, so without the tag, two subtasks penalizing the same `X` would pay only once in total.

S1, written from scratch:

```
__template__("tiger/S1").
__doc__("Given nodes placed on a grid, compute all unordered pairs of distinct nodes that share a row or a column ...").
__left(R,C,L) :- node(R,C,_); 0 < #count { X: node(R,X,_), X < C }; L = #max { X: node(R,X,_), X < C }.
__below(R,C,R2) :- node(R,C,_); 0 < #count { X: node(X,C,_), X > R }; R2 = #min { X: node(X,C,_), X > R }.
pair(R,L,R,C) :- __left(R,C,L).
pair(R,C,R2,C) :- __below(R,C,R2).
__end__.
```

S4, which applies a library template:

```
__template__("tiger/S4").
__doc__("Ensure the graph defined by the selected links over the nodes is connected: ...").
__apply_template__("@dumbo/connected graph", (link, link), (node, node)).
__end__.
```

The template is stored with its tests, so the same subtask can be reused later.

---

## 8. Composer

### 8.1 Assembly (code)

The program is built only from templates. For each accepted subtask, in order:

1. its template;
2. the call that applies it, with its `in`/`visible` renamed onto the problem's predicates (the decomposer's `rename`);
3. its adapters.

The program also declares `#defined` for the instance inputs and `#show` for the output. The renaming plus the adapters of a subtask is its **wiring**. dumbo-asp then expands the program, and the expanded program is what clingo runs and what is scored.

From the Hashi program:

```
#defined island/3.

% ---- S2: For every candidate pair, select a multiplicity of 0, 1, or 2 ... (agent)
__template__("tiger/S2").
0 <= { link(R1,C1,R2,C2,1); link(R1,C1,R2,C2,2) } <= 1 :- pair(R1,C1,R2,C2).
__incident(R,C,N,R1,C1,R2,C2) :- link(R1,C1,R2,C2,N); R = R1; C = C1.
__incident(R,C,N,R1,C1,R2,C2) :- link(R1,C1,R2,C2,N); R = R2; C = C2.
#false :- node(R,C,V); S != V; S = #sum { N,R1,C1,R2,C2: __incident(R,C,N,R1,C1,R2,C2) }.
__end__.
__apply_template__("tiger/S2", (link, bridge), (node, island), (pair, candidate)).
...
__apply_template__("tiger/S4", (link, bridge_link), (node, bridge_node)).
bridge_link((R1,C1),(R2,C2)) :- bridge(R1,C1,R2,C2,_). bridge_link((R2,C2),(R1,C1)) :- bridge(R1,C1,R2,C2,_).
bridge_node((R,C)) :- island(R,C,_).

#show bridge/5.
```

After expansion, the local `__incident` becomes `__incident_bd8ce7b9_4a5f_43a6_8c7f_141a4f3dcffd`, one name per application.

### 8.2 Run on the examples (clingo)

The program runs on the problem's example (if the text has one) and on the two seen instances, with 30 s for grounding and 120 s for solving each. The run report records the status, the answer sets, and the errors.

If grounding is stopped, the report adds the ground rules clingo made in 10 s, by subtask and head predicate. This tells the composer and the writers which subtask grounds too much.

### 8.3 The composer's LLM

The composer is one agent: the code assembles and runs the program, its LLM judges it and fixes its wiring. Until version 53 this role was called Validate.

**What it receives:**

- the problem;
- the program of templates;
- the run report.

**Its tools:**

- `run_clingo` runs any snippet with chosen facts.
- `run_program` runs the composed program on chosen facts.

**What it checks,** even when clingo finds no error:

- the program runs;
- every output is defined;
- every rule of the problem is implemented with its exact scope;
- the wirings connect;
- the output is plausible.

It may report only what it has shown with clingo. It may not object to anything clingo accepts. On grounding it may judge only from what clingo measured.

**Answer format:**

```
OK
```

or one problem per line, each naming where it is:

```
- S2: the sum counts a link once per endpoint pair ...
```

Since version 53 it also fixes the wiring itself (until version 52 a second LLM, the shallow fixer, did it from lines such as `S4 wiring: ...`). It writes each changed wiring in a block:

```
<wiring id="S2">
__apply_template__("tiger/S2", (edge, link), (reach, visited)).
link(A,B) :- road(A,B,_).
</wiring>
```

With the tool `rewire` the program is assembled and run again at once, and the composer sees the new run in the same turn. Blocks written in its answer are applied after it, and it checks the program again in its next round.

or, when the program is wrong beyond wiring and small mistakes:

```
WRONG:
- S1: ...
```

In the Hashi run the composer built a small instance, ran S2's code on it with `run_clingo`, and answered `OK`.

### 8.4 Routing the problems

- **A problem in a subtask's code** (`S2: ...`) goes back to that subtask's writer, which continues its own conversation and therefore remembers what it did. Problems in a reused subtask go to the writer of the original.
- **A wiring changed by the composer** (calls and adapters only) is kept only when all three hold:
  - it still connects;
  - it changes at most 6 renamings and rules;
  - it does not break a program that already passed the examples.

  Otherwise the previous wiring stays.
- **A `WRONG`** follows the same routing for its lines; its wiring blocks are applied too.
- **A round in which nothing was done** for the composer's problems (no subtask named, no wiring written) ends the composer.

Then the program is assembled, run, and validated again, for at most 2 fix rounds.

**When the program fails:**

- a `WRONG` that names no subtask;
- a `WRONG` still present at the last fix round;
- errors left;
- a rejected subtask.

The pipeline then moves to the next round.

---

## 9. Next round: only what failed

**The failing subtasks are:**

- those the composer named;
- those clingo measured too big;
- those rejected.

Each failing subtask is decomposed again **as a problem of its own**. A new decomposer conversation, with the same system prompt and the same checker, receives:

- the subtask's goal and description;
- its `in`, given as facts;
- its `visible`, as the outputs to define;
- why its code failed.

**Fitting the new subtasks back in:**

- The new subtasks take its place on the same interface, and their renamings are composed with its renaming.
- A new internal predicate whose name the rest of the program already uses gets a suffix (`name_s2`).
- Subtask ids continue from the last one (S5, S6, ...).
- The other subtasks are **kept** with their code, tests, templates and writer conversations, and are not written again.

**When no subtask is named** (the wiring failed), the original decomposer conversation continues with the errors, and the whole problem is decomposed again.

**Limits and records.** There are at most 3 rounds. The last round's program is the result. Each failed round, with its decomposition, code, errors and failing subtasks, is kept in the run record and drawn above the current graph in the debugger.

---

## 10. Conversations and the LLM layer

**What each role keeps of its conversation:**

- **Every role** keeps only its **first message** (the task) and its **last turn** (the last message sent, with its tool calls and results).
- **A writer keeps less.** Inside a turn it keeps only its latest `run_code` call and result. Between turns it keeps its subtask, the last message it received, and its last answer with the code, without that turn's tool calls.
- **A writer conversation over 120,000 characters** restarts from the task plus the current code.
- **With `WRITER_THINK=plan`** (version 53; default `all`) a writer reasons only at the first call of each turn (the strategy: its task, what the checks found, the composer's problems). Its calls after a `run_code` result go without reasoning and write the code from that strategy. In the cache of 1 December those calls were 56% of the writers' time. gpt-oss cannot turn reasoning off.
- **Tool results** are cut at 4,000 characters.
- **An empty answer** (everything stayed in the reasoning) is asked again once, with reasoning off.

**LLM calls:**

- **Native Ollama API**, streamed.
- **Context:** `num_ctx` is sent only when set; otherwise the server's default applies (262,144 tokens on Ollama 0.40.11).
- **Retries:** transport errors and 5xx answers are retried after 30, 120 and 300 s.
- **Cache:** answers are cached in SQLite.
  - The key hashes model, temperature, seed, reasoning setting and the full prompt (all messages and tools).
  - The record keeps the whole call, with tokens and seconds.
  - Empty answers are never cached.

---

## 11. Scoring

The final program runs on **every** instance, with 60 s for grounding and 180 s for solving. Results are reported for all instances and for the hidden ones. The criterion depends on the problem:

| criterion | an instance is correct when | problems |
|---|---|---|
| checker | the first answer set is accepted by the contest's checker | the 11 LPCP problems |
| reference | the projected answer sets equal the reference program's (up to 1,000; beyond, inconclusive) | sudoku, latin_diagonal, graeco_latin |
| official | there is a unique answer set, equal to the official solution | centered_door, hot_pots, reversible_ledger |
| derby | every answer set is an order whose entertainment equals the official optimum | minizinc_derby |

Hashi uses the contest checker: 10/10 instances correct, 8/8 of the hidden ones.

---

## 12. Configuration

| variable | default | effect |
|---|---|---|
| `ATTEMPTS` | 3 | writer attempts per subtask |
| `COMPOSER_ATTEMPTS` | 2 | composer fix rounds |
| `ROUNDS` | 3 | rounds of the whole pipeline |
| `DECOMPOSER_REVIEWS` | 3 | checker rounds (0: no checker) |
| `DECOMPOSER_RETRIES` | 1 | re-asks of an unreadable decomposition |
| `SIZED` | 1 | size check of each writer's code |
| `WRITERS` | 2 | writers in parallel |
| `TOOL_CALLS` | 12 | tool turns before the final answer is forced |
| `CONVERSATION` | `last` | `all`: keep whole conversations |
| `WRITER_THINK` | `all` | `plan`: a writer reasons only before its first tool result of each turn |
| `THINK` / `TEMPERATURE` / `SEED` | `true` / 0 / 0 + run | reasoning and sampling |
| `NUM_CTX` | 0 | context size; 0 uses the server's default |
| `LLM_CACHE` | SQLite file | `off` disables the cache |
| `LLM_TIMEOUT` | 600 | seconds per LLM call (the benchmarks use 3600) |
