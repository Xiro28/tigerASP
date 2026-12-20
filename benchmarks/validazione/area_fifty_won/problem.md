# Area Fifty Won

Consider a 5x5 grid such that some of its cells contain positive numbers and the remaining cells are empty.
The goal is to partition the grid into as many disjoint areas as there are cells with positive numbers, where each area consists of exactly one cell with a positive number `N` and `N-1` empty cells.
Moreover, the cells of each area must form a connected region, i.e., there is a path via horizontally or vertically adjacent neighbors between any two cells belonging to the same area.

Every cell of the grid belongs to exactly one area.


## Input Format (facts)

- `cell(R,C,N)`: the cell in row `R` (`1..5`, from top to bottom) and column `C` (`1..5`, from left to right) contains the number `N`; `N = 0` marks an empty cell.


## Output Format

`area(R1,C1,R2,C2)`: cell `(R2,C2)` belongs to the area of the numbered cell `(R1,C1)`. One atom for every cell `(R2,C2)` of the grid; a numbered cell belongs to its own area, so `area(R1,C1,R1,C1)` holds for every numbered cell `(R1,C1)`.

The instances have a unique solution.
