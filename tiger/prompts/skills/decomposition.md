---
description: How to cut a problem into parts that are written and tested alone (what is a part, its interface, when not to split). Before planning a program with more than a few concerns.
---
# Decomposition

A part is something you can say in one sentence and test on two or three facts, without the rest of the problem.

## Where to cut

- The usual parts, in this order: shape the input; the guess; what follows from it; one constraint or one family of
  constraints; the objective.
- Cut where few predicates cross. A part that needs six inputs is not a part yet.
- Logic needed twice (rows and columns, two teams, each day) is one part applied twice, never two copies.
- A part that a library template does is a call, not a part to write.
- Do not cut a rule or two that are clear as they are, nor a pair of parts that can only be tested together.

## The interface

State a part in its own words, as general as it is: "two events of a group are at least D apart", not "the exams of a
student". Its input is all the data it reads, bounds included; its output is what it defines. A part made only of
constraints has no output: its tests say whether an answer set remains.

```asp
exam(a;b;c;d). slot(1..4).
attends(x,a). attends(x,b). watches(kim,b). watches(kim,c). watches(kim,d).
{ at(E,S) : slot(S) } = 1 :- exam(E).

__template__("events of a group apart").
    __input__(in_group, 2, "(Event,Group)").
    __input__(at, 2, "(Event,Time)").
    __input__(gap, 1, "optional (Distance): the least between two events of a group (default 1)").
    distance(D) :- gap(D).
    distance(1) :- not gap(_).
    :- in_group(E,G), in_group(F,G), E < F, at(E,S), at(F,T), distance(D), |S-T| < D.
    __test__("too close").
        in_group(e,g). in_group(f,g). at(e,1). at(f,2). gap(2).
        __apply_template__("events of a group apart").
        __expect__(unsat).
    __end_test__.
__end__.

by_student(E,P) :- attends(P,E).    student_gap(2).
by_teacher(E,T) :- watches(T,E).
__apply_template__("events of a group apart", (in_group, by_student), (gap, student_gap)).
__apply_template__("events of a group apart", (in_group, by_teacher)).
% => 36 answer sets
```

`at` has the same name inside and outside, so it is not mapped; the second call leaves out the optional `gap`.

## Putting it together

- Write the parts in the order above and look at each before the next: `run` with `show` on what it defines.
- Every part right alone and the whole wrong: a mapping, or the shape of the data between two parts. Look at the
  predicates that cross.
- Decide a shared shape once (cells as `(R,C)`, times from 0 or from 1) and keep it in every part.
