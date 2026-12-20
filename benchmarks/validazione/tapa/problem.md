# Tapa

Your friend Minos is asking for your help to build some nice labyrinth-like structures.

Actually, you have to build a polyomino in a square grid, that is, make some cells of a grid black so that all blacks are connected orthogonally.
To save concrete, 2x2 black areas must be avoided.
Moreover, some cells are marked with numeric clues (from 1 to 4 numbers), indicating the length of consecutive black blocks in the neighboring cells;
blocks can appear in any order and are separated by at least one white cell.

The rules, precisely:

- Every cell is black or white. Cells with clues are white.
- The black cells form one region connected through horizontally or vertically adjacent cells.
- No 2x2 square of cells is entirely black.
- The neighboring cells of a clue cell are the (up to 8) cells around it, horizontally, vertically and diagonally, read in circular order around it; cells outside the grid count as white. The black neighboring cells form maximal runs of consecutive cells in this circular order, and the lengths of these runs are exactly the numbers of the clue (as a multiset, in any order).


## Input Format (facts)

- `size(S)`: the grid has `S` rows (`1..S`, from top to bottom) and `S` columns (`1..S`, from left to right).
- `clue(R,C,K,V)`: cell `(R,C)` holds a clue whose `K`-th number is `V` (`K` from 1 to the number of numbers of the clue; the order of the numbers is not meaningful). A cell without `clue` facts holds no clue.


## Output Format

`black(R,C)`: cell `(R,C)` is black. One atom for every black cell, none for the white cells.

The instances have a unique solution.


## Constraints

Instances are guaranteed to satisfy the following constraints:

- `S` between 6 and 35
- at most 300 cells with clues
