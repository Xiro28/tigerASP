# Fence for Fans

Consider a `W`x`H` grid of width `W` and height `H` such that, for each cell `c`, a non-negative cost `cost(c)` and a (possibly negative) reward `reward(c)` is given.
The goal is to set up a fence, forming a nonempty and non-trivial cycle, which must not include any cell with a negative reward (`reward(c) < 0` is not permitted for cells `c` belonging to the cycle) and maximizes the following quality function: the sum of `reward(c) - cost(c)` over the cells `c` belonging to the cycle.

Moreover, given limits on the length of the cycle, i.e., the number of contained cells, and the budget for setting up the cycle, i.e., the sum of costs `cost(c)` over the cells `c` belonging to the cycle, must not be exceeded.

The cycle is a closed path through horizontally or vertically adjacent cells that visits each of its cells exactly once: every cell of the cycle is connected by the fence to exactly two other cells of the cycle, and all of them form one single closed path.

Beware of non-optimal solutions, as we are not interested into them: we want a cycle of maximum quality (any one of the optimal cycles).


## Input Format (facts)

- `width(W)`, `height(H)`: the grid has columns `1..W` (from left to right) and rows `1..H` (from top to bottom); cell `(X,Y)` is in column `X` and row `Y`.
- `cost(X,Y,C)`: cell `(X,Y)` has cost `C >= 0`.
- `reward(X,Y,R)`: cell `(X,Y)` has reward `R` (possibly negative).
- `length(L)`: the cycle contains at most `L` cells.
- `budget(B)`: the sum of the costs of the cells of the cycle is at most `B`.


## Output Format

`fence(X1,Y1,X2,Y2)`: the fence connects the horizontally or vertically adjacent cells `(X1,Y1)` and `(X2,Y2)`, consecutive on the cycle. The format is symmetric: for every connection, both `fence(X1,Y1,X2,Y2)` and `fence(X2,Y2,X1,Y1)` are in the answer set.
