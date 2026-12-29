---
description: Choice rules and aggregates (exactly one value each, subsets, at most K, totals), given values, and what makes answer sets appear twice. For the guess of almost any program.
---
# Choices and aggregates

A program guesses with choice rules, defines the rest from the guess, and rejects with constraints. Guess only what
the problem leaves open; everything that follows from it is defined by rules.

## Exactly one value for each item

```asp
exam(math). exam(art). exam(bio). slot(1..2).
conflict(math,art).
{ at(E,S) : slot(S) } = 1 :- exam(E).
:- conflict(E,F), at(E,S), at(F,S).
% => 4 answer sets
```

The body says *for each what* (`exam(E)`), the braces *out of what* (`slot(S)`). `{ at(E,S) } = 1 :- exam(E), slot(S).`
is another program: one choice for each pair, each forced to hold.

<!-- with templates -->
`@dumbo/guess total function` is this rule, `@dumbo/graph coloring` this program; `@dumbo/guess one-to-one assignment`
and `@dumbo/guess permutation` give every item a value of its own.
<!-- end -->

## Subsets with bounds, totals

```asp
person(ann;bob;eve;joe). dept(ann,it). dept(bob,it). dept(eve,hr). dept(joe,hr).
wage(ann,3). wage(bob,2). wage(eve,2). wage(joe,1). budget(6).
{ hired(P) : person(P) } = 3.
:- dept(_,D), #count { P : hired(P), dept(P,D) } < 1.
:- budget(B), #sum { W,P : hired(P), wage(P,W) } > B.
% => 3 answer sets
```

- An aggregate counts **distinct tuples**. `#sum { W : hired(P), wage(P,W) }` adds the wage 2 once, though two people
  earn it: write the element after the weight, `W,P`.
- Keep the aggregate inside a constraint with a comparison. `total(T) :- T = #sum { ... }.` grounds one rule for each
  total that is possible: write it only when the total itself is needed, over small numbers.
- A variable of the aggregate that also occurs outside it is fixed from outside (`D` above); the others are local.
- `#min` and `#max` of nothing are `#sup` and `#inf`, `#count` and `#sum` of nothing are 0: say what an empty group
  means.
<!-- with templates -->
- In templates: `@dumbo/at most k per group`, `@dumbo/exactly k per group`, `@dumbo/capacity per group`,
  `@dumbo/count per group` (a group with no element has no count), `@dumbo/sum per group`.
<!-- end -->

## Given values and allowed values

Put what is known in the condition of the choice, not in a constraint after it: the forbidden atoms are then never made.

```asp
task(t1;t2;t3). worker(ann;bob). can(ann,t1). can(ann,t2). can(bob,t2). can(bob,t3).
fixed(t2,bob).
option(T,W) :- fixed(T,W).
option(T,W) :- task(T), can(W,T), not fixed(T,_).
{ does(T,W) : option(T,W) } = 1 :- task(T).
% => 1 answer set
```

An item with no option makes the program unsatisfiable, which is right when each item needs a value.

## Too many answer sets, or too few

- The same output comes back several times: a helper is guessed that the output does not fix. Define it by a rule.
  (tiger counts answer sets on the output predicates only, but the search still goes through all of them.)
- An output no rule supports: an atom that is in no head is false. Outputs that hold for given items too need a rule
  for those items.
- `a(X) ; b(X) :- c(X).` is a disjunction, not a choice: use `1 { a(X); b(X) } 1 :- c(X).`
- Symmetry (interchangeable colours, bins, teams): break it only when the examples ask for one answer set or an
  optimum. If they list or count answer sets, the ones you cut are missing.
