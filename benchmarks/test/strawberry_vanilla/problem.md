# Strawberry vs Vanilla

You are given a rectangular grid of cells. Each cell must be filled with exactly one of two flavors: **strawberry** or **vanilla**.

Cells of the same flavor that touch orthogonally (up, down, left, right) form a **block** of that flavor. Your task is to assign a flavor to every cell so that strawberry blocks are very regular, while vanilla blocks are deliberately irregular.

The constraints are:

- Every **strawberry block** must form a perfect axis-aligned rectangle (including squares). That is, if you look only at strawberry cells, each connected component must be a solid `h`x`w` rectangle, with no holes and no missing corners.

- Every **vanilla block** must *not* be a rectangle. Any connected component consisting only of vanilla cells must have a non-rectangular shape. It can bend, have "bites" missing, or snake around the grid, but it must not coincide with any full `h`x`w` rectangle.

- Some cells contain **clues**. A clue is a positive integer written in a cell. Each clue specifies the size of the block (strawberry or vanilla) that contains that cell.
    - The number counts *all* cells in that block (including any other clue cells in the same block).
    - A block may contain several clues; in that case all those clues must show the same number, equal to the block size.
    - A block may also contain no clues at all.

Your task is to determine which cells are strawberry and which are vanilla, satisfying all the above conditions.


## Input Format (facts)

- `grid_size(R,C)`: the grid has `R` rows (`1..R`, from top to bottom) and `C` columns (`1..C`, from left to right).
- `clue(R,C,V)`: cell `(R,C)` holds a clue stating that the block containing it has exactly `V` cells. A cell without a `clue` fact has no clue.

The input always describes a valid puzzle; in particular, there is at least one solution.


## Output Format

`flavor(R,C,F)`: one atom for every cell `(R,C)` of the grid, where `F` is `1` if the cell is strawberry and `0` if it is vanilla.

The resulting grid must satisfy all rules:

- Every connected block of `1` cells is a rectangle.
- No connected block of `0` cells is a rectangle.
- For every clue, the number equals the total number of cells in the block (of either flavor) that contains that cell.

Any solution is accepted.
