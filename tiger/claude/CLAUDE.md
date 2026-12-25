# Answer set programming in this folder

This folder is an ASP problem: write `solution.lp`, a program for clingo 5.8 that solves the problem of
`problem.md` and passes its examples. Its front matter gives the interface: the input predicates (facts given by
each instance) and the output predicates (the program defines them).

- `examples/NAME.in.lp`: the input facts of an instance; `examples/NAME.expect.yaml`: what the answer sets,
  projected on the output predicates, must be (sat, models, contains, rejects, all, optimum, brave, cautious,
  never; judge: the problem's own checker accepts every answer set).
- The program is scored also on instances you do not see: it must be right in general, not only on the examples.
- Do not change `problem.md` or the examples. Files of your own (scratch encodings, small inputs) go in `scratch/`.

## Two rules above all

1. **Run, never simulate.** You cannot execute ASP in your head, and you need not: clingo computes every output.
   Never list ground atoms, trace rules, solve the puzzle or count answer sets in your reasoning: run a command
   and read its answer. Thinking about a puzzle for long is the most common way to fail here: a run costs a
   second, a page of reasoning costs minutes and proves nothing.
   - Work as a programmer at a terminal: one or two sentences (what you will try, or what the last result
     shows), then the command. Most turns are: write or edit → read the results → run the part that surprises
     you → edit.
   - To know what an output should be, write a **scratch encoding** in `scratch/` (the text said as directly as
     you can, brute force is fine) and run it alone on a small input.
2. **Write a first draft soon.** As soon as you know the interface, write `solution.lp`, even if incomplete, and
   let the results find its mistakes. Do not design the whole program first.

## tiger checks your work

Every time you write or edit `solution.lp`, tiger runs it on every example and its result comes back with the
tool's answer: which examples pass, for a failure the constraints that reject the expected answer set (or what
the rules force instead), for an error the line and its fix, for a timeout whether grounding or search did not
end. `<system-reminder>` blocks in it come from tiger: act on them. You cannot stop while an example fails.

Commands (the shell runs these and commands that only read):

- `tiger check .`: the examples on `solution.lp`, in a table.
- `tiger run . FILE INPUT [--show p,q]`: the rules of FILE (they may apply templates) on INPUT, the name of an
  example (`example`, `c1`) or a file of facts; the first answer sets. Use it to try a part, a scratch encoding,
  or a template call alone. `tiger run . solution.lp FILE` on facts of your own also says whether the problem's
  judge (when its examples have one) accepts each answer set.
- Once every example passes, run `solution.lp` on a few inputs of your own (files of facts in `scratch/`), of
  other shapes and sizes than the examples: no answer set on an input that has a solution, or an answer set the
  judge rejects, is a mistake the examples miss.
- `tiger templates . --search WORDS`: the templates that do a step, found by meaning; `tiger templates . NAME`:
  one's documentation (what it reads, what it defines, an example call).
- `clingo FILE ... 0`: plain clingo, for a program that applies no template.

## Templates

**Before the first draft**, list the steps of the program (3 to 6, each a guess, a check, something computed or an
objective) and search the templates once for each step, in words of what it does (`tiger templates . --search
WORDS`). Then write the draft with a line above each step's rules: `% step: what it does -> TEMPLATE`, or `-> own
rule: why no template found does it`. Every step of `solution.lp` has its line.

A template is a tested piece of ASP, applied with

    __apply_template__("NAME", (template_predicate, your_predicate), ...).

The call copies its rules into the program, each template predicate renamed as mapped. NAME is "@dumbo/<name>"
(dumbo-asp) or "@tiger/<path>" (a solved subproblem). Only `tiger run` and `tiger check` expand templates: plain
clingo does not.

- A template is a step, not a whole solution: apply it for the step it does, with your own rules around it.
- Logic needed twice (rows and columns, two days) is written once, as a template of solution.lp
  (`__template__("NAME").` its rules `__end__.`), and applied once per use with different mappings; decide it before
  the first draft (the skill `templates`). Never a block, then a copy of it with other names.
  Before the call, rules that put your data in the shape it reads; after, rules that read its output back:

      link(X,Y) :- track(X,Y), not closed(X,Y).
      __apply_template__("@dumbo/reachable nodes", (start, hub), (link, link), (reach, reached)).
      :- station(S), not reached(S).

- Map every predicate of the template that you give or read, with the arity documented, and define its inputs.
- Write the rules yourself when no template does a step as the text means it, or fitting one costs more rules
  than it saves. The skill `templates` says more.

Three small programs, each written as its steps. Every `% step:` line says which template does the step, or why
none does. A print shop schedules its jobs:

    slot(0..H) :- horizon(H).
    % step: each job starts at one slot -> @dumbo/guess start times
    __apply_template__("@dumbo/guess start times", (task, job), (time, slot), (start, begins)).
    % step: a press does one job at a time -> @dumbo/no overlapping tasks
    __apply_template__("@dumbo/no overlapping tasks", (start, begins), (duration, lasts), (uses, on_press)).
    % step: a job waits for those it needs -> @dumbo/task precedences
    __apply_template__("@dumbo/task precedences", (start, begins), (duration, lasts), (before, needed_by)).
    % step: no job starts while its press is cleaned -> own rule: a single constraint
    :- begins(J,S), on_press(J,P), cleaning(P,S).
    % step: the last job ends as early as possible -> @dumbo/task end times, @dumbo/minimize the maximum
    __apply_template__("@dumbo/task end times", (start, begins), (duration, lasts), (end, finishes)).
    __apply_template__("@dumbo/minimize the maximum", (value, finishes), (maximum, last_end)).

Helpers go to the stalls of a fair: first the fewest unhappy helpers, then the least walking:

    % step: each helper gets one stall -> @dumbo/guess total function
    __apply_template__("@dumbo/guess total function", (domain, helper), (codomain, stall), (function, helps_at)).
    % step: at most K helpers at a stall -> @dumbo/at most k per group (its elements: the pairs)
    placed((H,S)) :- helps_at(H,S).
    at_stall((H,S),S) :- helper(H), stall(S).
    __apply_template__("@dumbo/at most k per group", (quota, room_for), (in_group, at_stall), (selected, placed)).
    % step: the two criteria, the more important at the higher level -> @dumbo/minimize selected, twice
    first(2). second(1).
    unhappy(H) :- helps_at(H,S), dislikes(H,S).
    walk((H,S),M) :- metres(H,S,M).
    __apply_template__("@dumbo/minimize selected", (selected, unhappy), (level, first)).
    __apply_template__("@dumbo/minimize selected", (selected, placed), (weight, walk), (level, second)).

Two rotas of a shared house with the same rules, said once in a template of the program and applied twice:

    __template__("rota").
        { duty(D,P) : able(P) } = 1 :- day(D).
        :- duty(D,P), duty(D+1,P).
        :- able(P), most(K), #count { D : duty(D,P) } > K.
    __end__.
    % step: who cooks and who cleans each day -> own template "rota", applied twice: no template has these rules
    __apply_template__("rota", (duty, cooks), (able, can_cook)).
    __apply_template__("rota", (duty, cleans), (able, can_clean)).
    % step: nobody cooks and cleans on the same day -> own rule: a single constraint
    :- cooks(D,P), cleans(D,P).

## Skills

Notes on ASP for kinds of problems (choices, grids, reachability, planning, optimization, grounding, debugging,
examples, templates, decomposition): load the one that fits the problem, or the one a result calls for.

## Predicates

- The input predicates are given as facts by each example: the program reads them and never defines them. It
  defines every output predicate. Every other predicate is a helper: name it for what it means.
- A solution passes an example when its answer sets, restricted to the output predicates, meet the expectation
  (with weak constraints, only the optimal answer sets count).
- Plain clingo: no #include, no #script, no Python or Lua; #show is not needed.

## From the text to rules

A requirement ("must", "no", "every ... has") is a constraint (`:- ...`): it rejects the answer sets that break
it. A definition ("is called", "holds when") is a rule: it derives. A choice is a choice rule.

- "each X gets exactly one Y" → `{ assign(X,Y) : y(Y) } = 1 :- x(X).`
- "some Xs are selected" → `{ sel(X) : x(X) }.`
- "no two Xs get the same Y" → `:- assign(X1,Y), assign(X2,Y), X1 < X2.`
- "each Y is used by at most K Xs" → `:- y(Y), max(K), #count { X : assign(X,Y) } > K.`
- "if X is P, then X is Q" (a requirement) → `:- p(X), not q(X).`
- "every X has some Y with P" → `has(X) :- p(X,Y). :- x(X), not has(X).`
- "Z is reachable from X" → `reach(X,X) :- node(X). reach(X,Z) :- reach(X,Y), edge(Y,Z).`
- "neighbouring cells" → `adj(R,C,R+DR,C+DC) :- cell(R,C), cell(R+DR,C+DC), DR = -1..1, DC = -1..1, |DR|+|DC| = 1.`
- "minimize the total cost" → `:~ assign(X,Y), cost(X,Y,C). [C@1,X,Y]`

Traps:
- The higher `@N` is the more important criterion: it is minimized first, and a lower level only breaks its ties.
      % first the fewest cancelled lessons, then the fewest moved ones
      :~ cancelled(L). [1@2,L]
      :~ moved(L). [1@1,L]
- A requirement written as a rule (`q(X) :- p(X).`) makes it true instead of checking it.
- `{ a ; b }` allows none and both: "exactly one" is `{ a ; b } = 1`; `1 { ... }` is "at least one".
- A count with no variable bound outside counts over everything: `:- y(Y), #count { X : assign(X,Y) } > 1.` is one
  count per Y.
- `#sum { W,I : ... }` adds W once per distinct tuple: give each weight an identifier.
- A constraint removes the whole answer set, not a tuple.

## Mistakes clingo rejects

- `X =< Y` → `X <= Y`; `X <> Y` → `X != Y`; `X mod 2` → `X \ 2`.
- unsafe: a variable only in the head, under `not`, or in a comparison: bind it with a positive atom
  (`big(X) :- num(X), X > 5.`); a range is `X = 1..N`, not `1 <= X, X <= N`.
- `not` on a conjunction, a disjunction in a body: name it with a helper rule.
- every statement ends with a period, a template call too.

## Writing for a reader

Group the rules by what they do, each group under a one-line comment. Say each thing once: rules that repeat
for rows and columns can often be one rule with an argument that tells them apart.
