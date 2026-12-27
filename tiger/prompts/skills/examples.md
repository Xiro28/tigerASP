---
description: How to write small examples that test each constraint, and what the expectations mean (contains, rejects, all, models, optimum, brave, cautious, never). When a constraint is tested by no example.
push: untested
---
# Examples

An example is a few input facts and what the answer sets must be. Work out the expected answer by hand from the text,
never by copying what the program prints: that only tests that the program does what it does.

## A constraint that no example tests

The program passes also without it. Decide which case it is:

- The text requires it: write an example where only this constraint decides. Take an answer that is right except for
  this one rule, and expect it in `rejects` (or `sat: false`, when the input leaves nothing else).
- The text does not require it, and the other rules imply it: remove it, unless it makes the search shorter.
- The text does not require it, and it cuts right answers: it is a mistake.

## Expectations

Each is about the output predicates only; when the program optimizes, about its optimal answer sets only.

| Key | Meaning |
|---|---|
| `sat: false` | there is no answer set |
| `models: 4` | exactly 4 different outputs |
| `contains: ["at(a,1). at(b,3)."]` | each of these is the whole output of an answer set |
| `rejects: ["at(a,1). at(b,1)."]` | none of these is |
| `all: ["at(a,1). at(b,3).", "at(a,3). at(b,1)."]` | the outputs are exactly these |
| `optimum: 2`, `optimum: [2, 7]` | the best cost, one number for each level, highest level first |
| `brave: "at(a,1)."` | each atom is true in some answer set |
| `cautious: "at(c,2)."` | each atom is true in all of them |
| `never: "at(b,2)."` | each atom is true in none |

`contains` and `rejects` take whole outputs. For a part of an output use `brave`, `cautious` and `never`.

## Small and sharp

For "a student never has two exams in the same slot", with the input
`exam(a). exam(b). slot(1..2). attends(x,a). attends(x,b).` expect `models: 2` and
`rejects: ["at(a,1). at(b,1)."]`. The program:

```asp
exam(a). exam(b). slot(1..2). attends(x,a). attends(x,b).
{ at(E,S) : slot(S) } = 1 :- exam(E).
:- attends(P,E), attends(P,F), E < F, at(E,S), at(F,S).
% => 2 answer sets
```

Without the constraint there are 4: the example notices. If nobody attended both exams it would not.

Write one example for each rule of the text, then the edge cases: nothing to do (no exam), one item, a bound met
exactly and missed by one, equal weights in a sum, an input with no solution, data in another order. Give an input of a
few facts: one you can solve by hand.
