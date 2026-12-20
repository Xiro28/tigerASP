# Aquarium

Your friend Neptune asks for your help to start a new business in the town.

You are given a square grid divided into blocks, and with numeric clues on each row and column.
Water can be put into cells, obeying gravity and a beauty criterion: the water level in each block is one and the same across its full width.
Clues are there to impose the number of filled cells in each row and column of the grid, as required by the customer who commissioned the work.

Help Neptune to decide where the water should go.

The rules, precisely: every cell is either filled with water or empty.
Within a block, if a cell is filled, then every cell of the same block that lies in the same row or in a lower row (a row with a larger index) is filled too.
In other words, each block is filled from its bottom up to some level (possibly empty, possibly full), and the level is the same in all its columns.
Each row and each column contains exactly the number of filled cells given by its clue.


## Input Format (facts)

- `size(S)`: the grid has `S` rows (`1..S`, from top to bottom) and `S` columns (`1..S`, from left to right).
- `col_count(C,N)`: column `C` contains exactly `N` filled cells.
- `row_count(R,N)`: row `R` contains exactly `N` filled cells.
- `block(R,C,B)`: cell `(R,C)` belongs to block `B`. Every cell belongs to exactly one block; the cells of a block are connected.


## Output Format

`water(R,C)`: cell `(R,C)` is filled with water. One atom for every filled cell, none for the empty cells.

The instances have a unique solution.


## Constraints

Instances are guaranteed to satisfy the following constraints:

- `S` between 6 and 30
- at most 100 blocks
