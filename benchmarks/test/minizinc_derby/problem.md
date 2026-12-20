# MiniZinc Derby

You are one of the organizers of this year's MiniZinc Challenge.
Although many excellent solvers compete in the challenge, watching them
process hundreds of benchmark instances is not particularly interactive
for conference participants.

You therefore decide to introduce the **MiniZinc Derby**.

The idea is inspired by the traditional CADE ATP System Competition
sweepstake, in which conference participants try to predict which prover
will perform best on selected problems. Unlike Geoff, however, you are
not brave enough to run the entire competition live during the conference.

Fortunately, the MiniZinc Challenge is organized impeccably. All solver
results are available well before the conference. You can therefore reveal the
benchmark results gradually. On each day of the conference, you present
several instances and update the cumulative ranking of the competing solvers.

Since the results are already known, you may choose the order in
which the instances are revealed. Your goal is to choose an order
that makes the Derby as entertaining as possible.

After each revealed instance, the solvers are ranked according to
their cumulative scores (the sum of their scores on the instances revealed so far).
Several solvers may be tied for first or last place.

Let `L_i` be the set of solvers in first place after the first
`i` instances have been revealed, and let `T_i` be the set of
solvers in last place.

For every `i > 1`:
* the leading position changes if `L_i != L_{i-1}`;
* the trailing position changes if `T_i != T_{i-1}`.

A **change of the leading position** contributes **2** entertainment
points, while a change of the **trailing position** contributes **1**
entertainment point. A change is counted whenever the corresponding
set changes, including cases in which one solver enters or leaves
a tied position.

## Goal

Determine an **ordering** of the instances that **maximizes** the total
number of entertainment points.


## Input Format (facts)

- `score(I,T,S)`: solver (team) `T` scored `S` points on instance `I` (one fact per instance and solver).

The instances are the distinct values of `I`, the solvers the distinct values of `T`.


## Output Format

`position(I,P)`: instance `I` is revealed at position `P`, for every instance; the positions are `1 .. n`,
where `n` is the number of instances, each used exactly once.


## Constraints

Instances are guaranteed to satisfy the following constraints:

* at most 15 instances and 5 solvers;
* scores are non-negative integers; a solver without a `score` fact on an instance gets 0 points on it.
