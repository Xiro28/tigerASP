---
description: Minimize or maximize a cost (weights, several objectives, makespan, number of used things), and what to do when the optimum is found but not proved in time. For examples with an optimum.
push: optimum
---
# Optimization

First make the program right without the objective, then add it: with an objective only the best answer sets are left, and a wrong
constraint is harder to see.

## A cost

```asp
item(1..4). size(1,3). size(2,3). size(3,2). size(4,2). bin(1..4). capacity(5).
{ in(I,B) : bin(B) } = 1 :- item(I).
:- bin(B), capacity(C), #sum { S,I : in(I,B), size(I,S) } > C.
used(B) :- in(_,B).
#minimize { 1,B : used(B) }.
% => optimum 2
```

- The tuple after the weight says what is paid for once. `#minimize { W,I : chosen(I), cost(I,W) }.`: without `I`, two
  items of the same cost pay once.
- `#maximize { V,I : ... }` is a minimization of `-V`: clingo reports the cost with the sign changed, and an
  `optimum` in an example is that number (a best value of 15 is `optimum: -15`).
- `:~ chosen(I), cost(I,W). [W,I]` is the same as an element of `#minimize`.
<!-- with templates -->
- Templates: `@dumbo/minimize selected` (with its optional `weight` and `level`), `@dumbo/maximize selected`,
  `@dumbo/knapsack`, `@dumbo/bin packing`, `@dumbo/minimize the maximum`.
<!-- end -->

## Several objectives

`@` gives the level, and a higher level comes first. Fewest late tasks, then smallest total delay:

```asp
task(a;b;c). len(a,2). len(b,2). len(c,1). due(a,2). due(b,3). due(c,1).
{ start(T,0..4) } = 1 :- task(T).
:- start(T,S), start(U,V), T != U, len(T,D), S <= V, V < S+D.
delay(T,S+D-E) :- start(T,S), len(T,D), due(T,E), S+D > E.
#minimize { 1@2,T : delay(T,_) }.
#minimize { L@1,T : delay(T,L) }.
% => optimum 1, 3
```

A cost has a number for each level, highest first. The levels, and what each one counts, must be those of the text when
an example gives the optimum.

## The largest value (a makespan)

Pay one unit for each time point that is still in use, not the total itself:

```asp
task(1..4). len(1,3). len(2,2). len(3,2). len(4,1). machine(m1;m2). time(0..7).
{ on(T,M) : machine(M) } = 1 :- task(T).
<!-- with templates -->
__apply_template__("@dumbo/guess start times", (start, begins)).
__apply_template__("@dumbo/no overlapping tasks", (start, begins), (duration, len), (uses, on)).
__apply_template__("@dumbo/task end times", (start, begins), (duration, len), (end, ends)).
<!-- without templates -->
{ begins(T,S) : time(S) } = 1 :- task(T).
ends(T,S+D) :- begins(T,S), len(T,D).
:- ends(T,E), not time(E).
busy(T,S+I) :- begins(T,S), len(T,D), I = 0..D-1.
:- on(T,M), on(U,M), T < U, busy(T,S), busy(U,S).
<!-- end -->
reached(E) :- ends(_,E).
reached(E-1) :- reached(E), E > 1.
#minimize { 1,E : reached(E) }.
% => optimum 4
```

<!-- with templates -->
`@dumbo/minimize the maximum` applied to `ends` does the last three rules.

<!-- end -->
## Found, not proved

The best cost comes quickly and the proof does not end:

1. Bound it: compute a lower bound from the input (the total size divided by the capacity, rounded up) and state it as
   a constraint.
2. Shorten the domains: a horizon no longer than needed, no more bins than items.
3. Break symmetries (skill `grounding`): the proof visits every renaming of the bins.
4. Try the other strategy: `__clingo_option__("--opt-strategy", "usc").` helps when many small costs add up and most
   are avoidable; the default is better for a few large ones.
<!-- with templates -->
5. See whether the best can be computed: `@dumbo/shortest distance`, `@dumbo/computed minimum spanning tree`.
<!-- end -->

Do not answer with a cost that is only good: an answer set counts when it is optimal.
