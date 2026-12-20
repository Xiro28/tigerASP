# Tile Them All

Consider a rectangular 4x5 grid such that each of its cells contains a number: 0, 1, 2, or 3.
The goal is to group horizontally or vertically adjacent cells into ten disjoint pairs such that all ten of the combinations {0, 1, 2, 3} x {0, 1, 2, 3} are represented by a pair, also called tile.

A combination is an unordered pair of numbers, so there are ten of them: {0,0}, {0,1}, {0,2}, {0,3}, {1,1}, {1,2}, {1,3}, {2,2}, {2,3} and {3,3}.
Every cell belongs to exactly one tile, and every combination is the pair of numbers of exactly one tile.


## Input Format (facts)

- `cell(R,C,N)`: the cell in row `R` (`1..4`, from top to bottom) and column `C` (`1..5`, from left to right) contains the number `N` (`0..3`).


## Output Format

`tile(R1,C1,R2,C2)`: cells `(R1,C1)` and `(R2,C2)` are horizontally or vertically adjacent and form a tile. The format is symmetric: for every tile, both `tile(R1,C1,R2,C2)` and `tile(R2,C2,R1,C1)` are in the answer set.

The instances have a unique solution.
