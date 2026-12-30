---
templates: only
description: How to find and apply templates (arguments that differ from yours, tuples, one template used twice, several together), what goes wrong in a call, and a template of your own.
---
# Templates

A template is a tested piece of a program with an interface. Applying it copies its rules, with its predicates renamed to
yours.

## Finding one

Search for one step at a time, by what it computes or requires, in general words: "nodes reachable from a start", "at
most k chosen in each group", "tasks on one machine do not overlap" (`find_templates`). Not the whole problem and not
its story: "exam timetable" brings templates that have nothing to do with the step. If nothing does the whole step, try
a second wording, then search for its parts: a guess, what is derived from it, each requirement. Several templates, or
templates and a few rules, often make a step that no single one does. Then read its documentation (`template`): what it
guesses, what it only checks, whether links are directed, and for each predicate the names of its arguments: `weight/2
(optional (Element,Weight): ...)` is an input you may leave out, element first.

## Applying it

```asp
exam(math;art;bio). slot(1..3). attends(ann,math). attends(ann,art). attends(bob,art). attends(bob,bio).
clash(E,F) :- attends(P,E), attends(P,F), E < F.
__apply_template__("@dumbo/graph coloring", (node, exam), (link, clash), (color, slot), (assign, at)).
% => 12 answer sets
```

- A pair is (the template's predicate, yours). A predicate left out keeps its own name: here every one is mapped.
- **The same number of arguments, in the same order.** This is the most common mistake: a template that reads `node/1`
  cannot be given your `lecture/2`. Write a rule that makes the shape it wants, and map that: `clash(E,F)` above;
  `talk(L) :- lecture(L,_).` to drop an argument; `in_group(E,P) :- attends(P,E).` for (element, group).
- A pair or a cell where one argument is wanted is a tuple: `on((R,C)) :- lit(R,C).`
- A name the template does not have, or a pair written backwards, is an error that says what to write.
- An input that nothing defines, or that the instance gives with another number of arguments, is only reminded of: the
  call runs, and may restrict nothing. Leave out optional inputs only.
- The same template twice needs different outputs: map each to a name of its own.
- A template whose name says `guess` makes the choice: do not write a choice rule for its output too. The ones that
  say `Require` need the guess from you.
- Templates work together through your predicates: map the output of one and the input of the next to the same name, or
  put a rule between them when the shapes differ.
- When a call does not do what you expect, `run` it alone (`solution_too: false`) on two or three facts.

## One of your own

Only for several rules that you need more than once, on different predicates. Define it before you apply it:

```asp
plays(ann,1). plays(ann,2). plays(bob,1). plays(bob,3).

__template__("consecutive pairs").
    __input__(on, 2, "(Group,Position)").
    __output__(pair, 3, "(Group,Position,Next)").
    next(P,P+1) :- on(_,P).
    pair(G,P,Q) :- on(G,P), next(P,Q), on(G,Q).
__end__.

__apply_template__("consecutive pairs", (on, plays), (pair, in_a_row)).
% => has in_a_row(ann,1,2)
```

Declare every predicate that crosses, as input or output. The others (`next`) are private to each application: one that
is read, but neither declared nor defined inside, is empty.

## Not every rule is a template

One or two clear rules are usually better left as rules, also when they are written once for rows and once for columns.
A program that is right does not need its rules turned into templates.
