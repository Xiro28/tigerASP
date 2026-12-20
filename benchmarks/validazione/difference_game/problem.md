# Difference Game

Given a sequence of positive integers, repeatedly select a pair of integers and replace them with their absolute difference, until you are left with one integer.
What is the smallest integer you can obtain?

With `N` initial integers, the game takes exactly `N-1` steps: at each step, two of the integers left (two different elements of the collection, possibly with equal values) are removed and their absolute difference is added.
We want a sequence of steps that ends with the smallest integer that can be obtained (any one of the sequences reaching it).


## Input Format (facts)

- `number(I,V)`: the `I`-th initial integer is `V` (`I` from 1 to `N`; different `I` may have the same value).


## Output Format

`step(K,A,B)`: at the `K`-th step, two integers left with values `A` and `B` are replaced by `|A-B|`. The steps are numbered `1..N-1`, with exactly one atom for each `K`; the order of `A` and `B` is not meaningful.

The last integer left must be the smallest integer that can be obtained.


## Constraints

Instances are guaranteed to satisfy the following constraints:

- The input consists of 6 or 7 integers.
- Each initial integer is at least 1 and at most 38.
