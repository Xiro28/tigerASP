# Stitches

Your friend Giorgio Arcani is asking for your help to run his business.

You are given a square grid divided into blocks, and with numeric clues on each row and column.
Each block must be connected with all its neighbor blocks with exactly `N` stitches, where a stitch connects 2 orthogonally adjacent cells from different blocks, causing two holes on those cells.
Different stitches cannot share a hole: every cell holds at most one hole.
Clues are there to impose the number of holes in each row and column of the grid, as required by the stylist.

Two blocks are neighbors when a cell of one is orthogonally adjacent to a cell of the other.
For every pair of neighbor blocks, exactly `N` stitches join a cell of one with a cell of the other.


## Input Format (facts)

- `size(S)`: the grid has `S` rows (`1..S`, from top to bottom) and `S` columns (`1..S`, from left to right).
- `stitches(N)`: every pair of neighbor blocks is joined by exactly `N` stitches.
- `col_count(C,H)`: column `C` contains exactly `H` holes.
- `row_count(R,H)`: row `R` contains exactly `H` holes.
- `block(R,C,B)`: cell `(R,C)` belongs to block `B`. Every cell belongs to exactly one block.


## Output Format

`stitch(R,C,D)`: one atom for every stitch, where `D` is its direction:

- `h` (horizontal): the stitch joins cell `(R,C)` and cell `(R,C+1)`;
- `v` (vertical): the stitch joins cell `(R,C)` and cell `(R+1,C)`.

The two cells of a stitch belong to different blocks, and each of them gets a hole.

The instances have a unique solution.


## Constraints

Instances are guaranteed to satisfy the following constraints:

- `S` between 5 and 20
- `N` between 1 and 5
- at most 50 blocks
