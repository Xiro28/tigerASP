---
description: "When a problem is worth splitting into subproblems, and how: the same logic applied several times, a general problem inside a specific one, a transition applied at every step, a feasible solution then its cost; and when not."
---
# Decomposition

A subproblem pays off when it is a concern that can be stated alone, in predicates of its own, and tested on small
inputs of its own; best of all when the node applies it more than once. The node keeps what puts the parts together:
the domains, the output, the calls with their mappings.

## Worth splitting

- **The same rule on several views of the data.** A roster where each employee's sequence of shifts and each day's
  sequence of shifts obey the same kind of limit (at most K nights in a row, no one twice): one subproblem on a
  sequence, `seq_item(S,P,V)` with `length(N)`, applied twice; the node derives the employees' weeks as sequences
  and the days as sequences (`seq_item((day,D),P,E) :- shift(E,D,P).`). The same for several copies of a
  structure (each of K teams is a valid team) and for every pair of copies (any two teams share at most one
  member): one subproblem on one, or on two, applied per copy or per pair.
- **A general problem inside a specific one.** A hiking map whose chosen trails must connect every hut without a
  loop; a lecture plan where each topic comes after those it needs: connectivity, acyclicity, a path, an order,
  distances within a bound are each a subproblem (or a template) on a graph of its own (`node/1`, `link/2`), and
  the node maps its own relation onto it.
- **A transition, applied at every step.** A process over time (a bank of lifts, a vending machine, a cache): the
  effect of one action on a state (`before/2`, `action/1` → `after/2`) is a subproblem, tested on single actions;
  the node chains it over the steps, with the guess of the actions and the goal.
- **A feasible solution, then its cost.** A roster: the hard constraints (every shift covered, rest between two
  shifts, no one over their hours) are one subproblem; the preferences (requested days off) are another, weak
  constraints only, whose examples test a cost.

## Not worth splitting

- One concern, a few rules: a selection with a guess and two or three kinds of conflict (meetings that may not
  overlap, people who may not sit together) is one program of the node.
- A part that a template does, with a rule or two around it: apply the template.
- The glue: the calls of the parts and the rules that connect them are never a subproblem. The guess may be one
  (a choice with the rules that restrict it, tested alone), or stay in the node.

## How

- Give each subproblem an interface in its own terms: what it reads (all the data it needs, the extent too: a size,
  the positions) and what it computes (nothing, for a check). Not the node's names: `seq_item/3`, not `night_shift/3`.
- Two parts that differ only in names (the employees' weeks and the days) are one subproblem, applied twice.
- The node's own part lists its steps: the domains, the reshaping of its data for each call, the calls (and the
  guess, unless it is a subproblem).
