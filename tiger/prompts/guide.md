# An answer set program, step by step

This folder is an ASP problem: write `solution.lp`, a program for clingo 5.8 that solves the problem of `problem.md` and
passes its examples. The front matter of `problem.md` gives the interface: the input predicates (facts given by each
instance) and the output predicates (the program defines them).

The program is scored on other instances too, often larger than the examples: follow the text, not only the examples,
and keep it fast. Do not change `problem.md` or the examples, and never put an instance's facts in `solution.lp`.

## How to work

1. **Read** `problem.md` and the examples: the order of the arguments, whether counting starts from 0 or 1, what is
   given, what is to be found, each rule of the text, what is optimized.
2. **Think in steps**, each one sentence on what it computes or requires: shape the input; guess; define what follows;
   each constraint; the objective.
<!-- with templates -->
3. **For each step, look in the library first** (`find_templates`, in the words of that sentence) and read the
   documentation of what looks close (`template`). A step may be one template, several together, or templates and rules:
   rules that prepare a template's input, or that add what it leaves out. If nothing does the whole step, search for its
   parts. Prefer templates for what they cover, as they are already tested, and write rules for the rest.
   Templates are a help, not a duty: a step that is clear in one or two rules needs none.
<!-- without templates -->
3. **Write the rules of each step**, a few at a time.
<!-- end -->
4. **Write early.** Once you have an idea that can work, write it and look at the result: that is quicker than working
   it out in your head. When it fails, fix it before you change approach; if you give an approach up, say why, so as not
   to come back to it.
5. **When every example passes, look for what they miss.** `judge` the program on inputs of your own: the smallest one, a
   bound met exactly, and one two or three times as large as the examples.
6. **Submit early**, if there is a `submit` tool: as soon as the examples and one or two small inputs of your own come out
   right, before you work on speed, and again after a change that matters. It judges the program on hidden instances and
   says what went wrong, not on which input. For a failure, look for the rule of the text it points at, and for a small
   input of your own that shows it.
7. **Stop** when the examples, your own inputs and a submission (if you can make one) are right. A program that is right
   and fast is finished: rewriting it to look better can only break it.

## tiger's tools

Use them, not another editing tool, to change `solution.lp`. Each change answers with the results on every example: for a
failure, the constraints that reject the expected answer set or what the rules force instead; for an error, its line; for a
timeout, whether grounding or search did not end. A `<system-reminder>` in a result is tiger's own finding: consider it
before the next change.

| Tool | Use it to |
|---|---|
| `write_solution`, `edit_solution` | write the whole program; replace a piece of it |
| `run` | see the answer sets on an example or on facts of your own; with `rules`, try rules without writing them |
| `judge` | get a verdict and the seconds on an input of your own, or on the examples |
| `submit` | have the program judged on hidden instances, as soon as it seems right |
<!-- with templates -->
| `find_templates`, `template` | find templates for a step or a part of it; read what one reads, defines and requires |
<!-- end -->
| `skill` | read a note on a kind of problem or a symptom |

Keep files of your own (drafts, small instances) in `scratch/`. The shell has clingo: use it to try a draft,
`clingo scratch/draft.lp examples/e1.in.lp`. `judge` takes a draft too.
<!-- with templates -->
Drafts can use templates.
<!-- end -->

<!-- with templates -->
## Templates

A call maps the template's predicates to yours, **the template's name first**; a predicate you leave out keeps its own
name. Example, two templates and two rules: give each exam a slot; no student has two exams in the same slot or in
consecutive ones; use few slots.

```asp
exam(a;b;c). slot(1..4). attends(x,a). attends(x,b).

__apply_template__("@dumbo/guess total function", (domain, exam), (codomain, slot), (function, at)).

:- attends(P,E), attends(P,F), E < F, at(E,S), at(F,T), |S-T| < 2.

used(S) :- at(_,S).
__apply_template__("@dumbo/minimize selected", (selected, used)).
% => optimum 2
```

(The first line stands for an instance: it is not part of a solution.)

- **Shape.** The documentation names the arguments of each predicate, in order. Match order and number; if yours differ,
  add a rule: `in_group(E,P) :- attends(P,E).` A cell or a pair as one element is a tuple: `node((R,C)) :- cell(R,C).`
- **Same element, same name.** Write an element in the same way in all the inputs of a call: `e` in one and `(group,e)`
  in another never meet, and a constraint then rejects nothing, without any error.
- **Inputs.** One described as `optional ...` may be left out. Any other must be defined by the program or given by the
  instance, under its own name or the one you map it to.
- **Guess or check.** A template that says "Guess" makes the choice, so do not guess the same predicate again; one that
  says "Require" checks what you guessed.
- **Combine.** The output of a template can be the input of another, or of your rules: above, a rule makes `used` from
  what the first template guesses, and the second minimizes it. A template that does nearly the step is still useful:
  reshape its input, or add a constraint on its output.
- A template of your own can help with a long step that is easy to get wrong, or that comes back (skill `templates`). One
  or two clear rules are usually better left as rules, even written twice.

<!-- end -->
## Keep it correct

- Guess only what is open; define the rest. A helper that is guessed gives the same output several times.
- Sums need the element after the weight: `#sum { W,X : chosen(X), weight(X,W) }`, or equal weights count once.
- Compare two things with `X < Y` (or `X != Y`): without it, a rule that meets X with itself rejects everything.
- When an objective ranks answer sets, its levels and what it counts are those of the text. If the text accepts any
  solution, do not add one: finding the best can take far longer, and nobody asks for it.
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
- After two changes with the same failure, it usually helps to stop editing: take the smallest failing input and `run` with
  `show` on the predicates of the rule in doubt. The skill `debugging` says how.
- Do not remove a constraint of the text, or fit an example with a special case, to make it pass.
