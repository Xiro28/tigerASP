# An answer set program, step by step

This folder is an ASP problem: write `solution.lp`, a program for clingo 5.8 that solves the problem of
`problem.md` and passes its examples. Its front matter gives the interface: the input predicates (facts given by
each instance) and the output predicates (the program defines them).

The program is judged on other instances too, often larger than the examples: it must follow the text, not only the
examples, and finish in time. Do not change `problem.md` or the examples. Never put an instance's facts in
`solution.lp`.

## How to work

1. **Read** `problem.md` and the examples. Note the order of the arguments, whether counting starts from 0 or 1,
   what is given, what is to be found, each rule of the text, and what is optimized. If an example and your reading
   disagree, read the text again.
2. **Cut the program into steps**, each one sentence on what it computes or requires:
   shape the input; guess; define what follows; each constraint; the objective.
3. **For each step, look for a template first** (`find_templates`, in the words of that sentence, one step at a
   time), read its documentation (`template`), and apply it if it does the step. If none does after two wordings:
   - logic you need twice, or a step you can get wrong: a template of your own, with tests;
   - one or two clear rules: just the rules.
4. **Add one step at a time** and read the result before the next. Examples fail until the last step: what matters
   on the way is that the program runs, that the step's own tests pass, and that `run` with `show` gives the atoms
   you expect from it.
5. **When every example passes, look for what they miss**: `run` the program on inputs of your own: the smallest
   one, a bound met exactly, no solution, several solutions, and one two or three times as large as the examples.
   With a `judge` tool, have it judge each of them. Fix what is wrong or slow.
6. **Stop** when the examples pass, your own inputs come out right, and the large one ends in a few seconds.

Run, never simulate: do not work out answer sets in your head when a call gives them.

## tiger checks your work

tiger's tools (an MCP server) write and check `solution.lp`: use them, never another editing tool, to change it. Each
change answers with the results on every example: which pass; for a failure, the constraints that reject the expected
answer set or what the rules force instead; for an error, its line; for a timeout, whether grounding or search did not
end. A `<system-reminder>` in a result is tiger's own finding: consider it before the next change.

| Tool | Use it to |
|---|---|
| `find_templates`, `template` | find the template for a step; read what it reads, defines and requires |
| `apply_template` | add a call of a template, its mapping checked first |
| `step` | write one step as a template with inputs, outputs, rules and tests; the same name again replaces it |
| `check_step` | run one step's tests again |
| `write_solution`, `edit_solution` | write the whole program; replace a piece of it (plain rules, a call to fix) |
| `run` | see the answer sets on an example or on facts of your own; with `rules`, try rules without writing them |
| `judge` | get a verdict and the seconds on an input of your own, where the problem has a judge, or on the examples |
| `compare` | see how an answer set, or those of the program, differ from what an example expects |
| `add_example` | keep a case of your own that you worked out from the text; every change then runs it |
| `check`, `skill` | the results again; a note on a kind of problem or a symptom |

**No `step`, `apply_template`, `judge`, `compare` or `add_example` among your tools?** Work in the same way with the others:
write the calls and your own templates into the program as shown below, with `write_solution` and `edit_solution`; try
a call or a template alone with `run` (`solution_too: false`, the template and its call in `rules`, facts in
`input`); and keep your own cases as inputs that you `run` again after a change.

## Templates

A call maps the template's predicates to yours, **the template's name first**; a predicate you leave out keeps its own
name:

    __apply_template__("@dumbo/reachable nodes", (start, depot), (link, road), (reach, served)).

Example: give each exam a slot; no student has exams in the same slot or in consecutive ones; use few slots. Steps:
guess (a template), rest between a student's exams (no template: a step of one's own), slots in use (a rule),
objective (a template).

    apply_template(name="@dumbo/guess total function",
                   mapping={"domain": "exam", "codomain": "slot", "function": "at"})
    step(name="students rest", inputs=["attends/2: (Student,Exam)", "at/2: (Exam,Slot)"], outputs=[],
         rules=":- attends(P,E), attends(P,F), E < F, at(E,S), at(F,T), |S-T| < 2.",
         tests=[{"name": "next slot", "input": "attends(p,a). attends(p,b). at(a,1). at(b,2).",
                 "expect": {"sat": false}},
                {"name": "a slot between", "input": "attends(p,a). attends(p,b). at(a,1). at(b,3).",
                 "expect": {"sat": true}}])

The program they make, with the last two steps, and with the facts of a small instance on top to run it:

```asp
exam(a;b;c). slot(1..4). attends(x,a). attends(x,b).

__apply_template__("@dumbo/guess total function", (domain, exam), (codomain, slot), (function, at)).

__template__("students rest").
    __input__(attends, 2, "(Student,Exam)").
    __input__(at, 2, "(Exam,Slot)").
    :- attends(P,E), attends(P,F), E < F, at(E,S), at(F,T), |S-T| < 2.
    __test__("next_slot").
        attends(p,a). attends(p,b). at(a,1). at(b,2).
        __apply_template__("students rest").
        __expect__(unsat).
    __end_test__.
__end__.
__apply_template__("students rest").

used(S) :- at(_,S).
__apply_template__("@dumbo/minimize selected", (selected, used)).
% => optimum 2
```

- **Order.** `apply_template` refuses an input that nothing defines yet: write the rules that shape the data first.
- **Shape.** The documentation names the arguments of each predicate, in order: `link/3 ((From,To,Weight): ...)`. Match
  them, order and number; if yours differ, add a rule: `in_group(E,P) :- attends(P,E).` A cell or a pair as one element
  is a tuple: `node((R,C)) :- cell(R,C).`
- **Optional inputs.** One described as `optional ...` may be left out of the call, as `weight` and `level` above. Any
  other must be defined by the program or given by the instance, under its own name or the one you map it to.
- **Guess or check.** A template that says "Guess" makes the choice; one that says "Require" checks what you guessed.
  Do not guess the same predicate twice.
- **Your own.** Declare all that a template reads and defines, in the form above, with the names of the arguments first in
  the description; start it with `optional` when the rules work without that input. Every other predicate is private to
  the template. No outputs: constraints only.
- **Tests.** One case that must be accepted, one that must be rejected, two or three facts each.
- **Twice.** Rows and columns, two teams, each day: one template, applied twice with two mappings, never two copies.
- A template that does nearly the step is still useful: reshape its input, or add a constraint on its output. One that
  computes far more than you need is not: write the rules.

## Keep it correct

- Guess only what is open; define the rest. A helper that is guessed gives the same output several times.
- Sums need the element after the weight: `#sum { W,X : chosen(X), weight(X,W) }`, or equal weights count once.
- Compare two things with `X < Y`, never without: a rule that meets X with itself rejects everything.
- When an objective ranks answer sets, its levels and what it counts are those of the text.
- Break symmetries only when one answer set or an optimum is asked, not when answer sets are listed or counted.

## Keep it fast

- Count the variables of each rule: its instances are the product of their domains. Four over a grid, or two times and
  two tasks, are already many. Join less, count with `#count` instead of comparing pairs, relate only neighbours.
- A number that grows in a recursion needs a bound in the rule.
- Put what is impossible in the condition of the choice (`{ at(E,S) : free(E,S) } = 1 :- exam(E).`), so that it is never
  made.
- On a timeout, cure what the result names: grounding (fewer instances) or search (a smaller guess, implied constraints,
  symmetry). The skill `grounding` has both.

## When it does not work

- Change one thing at a time, and undo what did not help.
- After two changes with the same failure, stop editing: take the smallest failing input, `run` with `show` on the
  predicates of the rule in doubt, or test that step alone. The skill `debugging` says how.
- Do not remove a constraint of the text, or fit an example with a special case, to make it pass.

Skills: `choices`, `grids`, `reachability`, `planning`, `optimization`, `grounding`, `debugging`, `examples`,
`templates`, `decomposition`. Read the one for your kind of problem before you write.
