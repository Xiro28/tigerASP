# Crazy Frog

You have the control of a little frog, capable of very long jumps, and today is your lucky day!

The little frog just woke up in an `S`x`S` land, with few obstacles and a lot of insects: every cell of the land that is not an obstacle holds insects.
Time to eat them all!
The frog can jump as long as you want, but only in the four cardinal directions (up, down, left, right), and it cannot land on any obstacle or on an already visited place (the place where it woke up counts as visited).
Don't leave any insect alive: at the end, every cell that is not an obstacle must have been visited.

Your task is to find a sequence of jumps that visits every cell of the land that is not an obstacle.


## Input Format (facts)

- `size(S)`: the land has `S` rows (`1..S`, from top to bottom) and `S` columns (`1..S`, from left to right).
- `start(I,J)`: the frog wakes up in cell `(I,J)` (row `I`, column `J`).
- `obstacle(I,J)`: cell `(I,J)` holds an obstacle. A cell without an `obstacle` fact is free (it holds insects).


## Output Format

`jump(K,I,J)`: the `K`-th jump of the frog lands in cell `(I,J)`. The jumps are numbered `1..N`, where `N` is the number of jumps, with exactly one atom for each `K` in `1..N`.

The sequence of jumps must satisfy all rules: each jump moves the frog from its current cell along a row or a column, it never lands on an obstacle or on an already visited cell, and at the end every free cell has been visited.

Any solution is accepted.


## Constraints

Instances are guaranteed to satisfy the following constraints:

- `S` between 4 and 60
