---
description: A program that times out or slows down as inputs grow. Whether grounding or search is the cause, how to write rules with fewer instances, and how to help the search.
push: timeout
---
# Grounding and search

clingo first grounds (writes every instance of every rule), then searches. The result of a timeout says which of the two did
not end: they need different cures. Change one thing, then measure again on the same input.

## Grounding did not end

The size of a rule is the number of values its variables take together. Count the variables of each rule and the size
of their domains: three variables over 1000 values are too many, whatever the rule says.

- **Numbers without a bound.** `dist(Y,D+1) :- dist(X,D), edge(X,Y).` never ends on a graph with a cycle. Bound it
  (`D < N`).
- **Pairs of times or positions.** Compare through a chain instead of pairwise. "b starts after a ends", over H
  possible times, takes about H*H/2 instances for each pair of tasks when written with `S2 < S1+D`. As a chain it takes about 3*H:

```asp
task(a;b). before(a,b). dur(a,3). dur(b,2). time(0..6).
{ start(T,S) : time(S) } = 1 :- task(T).
done(T,S+D) :- start(T,S), dur(T,D).
done(T,S+1) :- done(T,S), time(S+1).
:- before(A,B), start(B,S), not done(A,S).
% => 10 answer sets
```

<!-- with templates -->
  `@dumbo/task precedences` does this when `time` is mapped.
<!-- end -->
- **Count, do not compare pairs.** `:- at(E,S), at(F,S), E < F.` is quadratic in the exams;
  `:- slot(S), #count { E : at(E,S) } > 1.` is linear.
- **A variable used once** in a body with many others: project it away first. `busy(P,S) :- at(E,S), attends(P,E).`
  and then a rule on `busy`, not the join of everything in one body.
- **Totals.** `total(T) :- T = #sum { ... }.` has an instance for each possible total: compare inside the constraint.
- **Narrow the domains first.** Rules over the input alone cost nothing in the search: compute there which options are
  possible, and choose among those only.

## Search did not end

- **Guess less.** Choose one predicate and define the others. `{ f(X,Y) : d(Y) } = 1` is better than a free choice with
  a constraint that repairs it.
- **Say what is implied.** A constraint that every solution meets anyway may cut the search early: a total that must fit, a
  lower bound on the number of bins.
<!-- with templates -->
- **Break symmetry**, when only one answer set or an optimum is asked. Interchangeable colours, bins or teams:
  `@dumbo/value precedence`, `@dumbo/ordered interchangeable groups`.
<!-- without templates -->
- **Break symmetry**, when only one answer set or an optimum is asked. Interchangeable colours, bins or teams: a new one
  is opened only after those before it.
<!-- end -->

```asp
item(1..4). bin(1..3).
{ in(I,B) : bin(B) } = 1 :- item(I).
:- bin(B), #count { I : in(I,B) } > 2.
<!-- with templates -->
__apply_template__("@dumbo/value precedence", (value, bin), (assign, in), (element, item)).
<!-- without templates -->
:- in(I,B), B > 1, not in(J,B-1) : item(J), J < I.
<!-- end -->
% => 9 answer sets
```

  Without the last rule there are 54, the same nine with the bins renamed.
- **Optimization that finds the best cost and does not prove it**: skill `optimization`.
- **Search options** are written in the program, as `__clingo_option__("--configuration", "handy").` (also `trendy`,
  `jumpy`, `crafty`). Try them last: they change the time by a factor, a better encoding by orders of magnitude.

## Measuring

Try inputs that double in size (`run` on facts such as `task(1..20).`, then `task(1..40).`). Time that grows by four is a pair
somewhere, by eight a triple. The other instances may be larger than the examples: leave a margin.
