# Hot Pots

You are given a rectangular grid. Some cells of the grid are grouped into disjoint "pots" (gray areas), each pot being a connected region of cells. On some cells of the grid there are numbered dumplings (circles).

You must move every dumpling so that it ends up inside some pot, according to the following rules.
- Each dumpling moves along a straight line either horizontally or vertically.
- The "destination" pot of a dumpling is the pot where it ends; any pot can be chosen. On its way a dumpling may cross empty cells and cells of pots other than its destination; it must stop at the first cell of its destination pot that it reaches, and it cannot leave the grid.
- The path of a dumpling cannot pass through any other dumpling, and paths of different dumplings cannot cross or share cells.
- At the end, every dumpling must lie in a pot cell, and every pot must contain at least one dumpling.
- Some pots have a number written in one of their cells. For each such pot, the sum of the numbers of all dumplings that end in that pot must be exactly equal to that number.
- Pots without a number may contain any positive total sum of dumpling numbers, but still must contain at least one dumpling.

Your task is to find, for each dumpling, a direction and a number of steps describing a valid movement that satisfies all the above conditions.


## Input Format (facts)

- `grid_size(R,C)`: the grid has `R` rows (`1..R`, from top to bottom) and `C` columns (`1..C`, from left to right).
- `dumpling(I,R,C,V)`: dumpling `I` (dumplings are numbered `1..N`) starts in cell `(R,C)` and has the number `V` written inside.
- `pot_target(A,S)`: one fact for every pot `A` (pots are numbered `1..A`); `S > 0` means that the numbers of the dumplings that end in pot `A` must sum exactly to `S`; `S = 0` means that pot `A` has no specified total (any positive sum is allowed, but it must still contain at least one dumpling).
- `pot_at(R,C,A)`: cell `(R,C)` belongs to pot `A`. A cell with no `pot_at` fact is empty. The cells of a pot form one connected region via horizontal and vertical adjacency, and different pots are disjoint.


## Output Format

`move(I,X,K)`: one atom for every dumpling `I`, where `X` is the direction and `K` the number of steps:

- `u` = up (towards decreasing row index)
- `d` = down (towards increasing row index)
- `l` = left (towards decreasing column index)
- `r` = right (towards increasing column index)

The meaning of `move(I,X,K)` is that dumpling `I` is shifted from its initial position by exactly `K` cells in
direction `X`, one cell at a time, so that the final cell belongs to its destination pot, the paths of different
dumplings do not cross or share cells, no dumpling passes through the initial position of another dumpling, and all
the rules above are satisfied. When all moves are applied simultaneously, all the rules described in the problem
statement must hold. If no solution exists, there must be no answer set.
