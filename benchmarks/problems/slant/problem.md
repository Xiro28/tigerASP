# Slant

Hello Great Builder!
One last mission for you, again regarding islands and bridges.
This time, we will be as much anti-green as possible.
We will cover the map with bridges, all of them diagonals, and not necessarily connecting islands.
The only requirements regard the number of bridges reaching islands, and the avoiding of cycles.
Can you do such an environmental monster for us?

The map is a square of `S`x`S` cells, and its `(S+1)`x`(S+1)` points are the corners of the cells.
Every cell is covered by exactly one bridge, along one of its two diagonals, joining two opposite corners of the cell.
Some points are islands, each marked with the number `B` of bridges that must reach it (i.e. that have that point as an endpoint).
The bridges must not form any cycle (a closed path of bridges through their endpoints).


## Input Format (facts)

- `size(S)`: the map has `S` rows of cells (`1..S`, from top to bottom) and `S` columns of cells (`1..S`, from left to right); its points have rows `1..S+1` and columns `1..S+1`, and cell `(R,C)` has corners `(R,C)` (top-left), `(R,C+1)` (top-right), `(R+1,C)` (bottom-left) and `(R+1,C+1)` (bottom-right).
- `island(R,C,B)`: point `(R,C)` is an island that must be reached by exactly `B` bridges (`B >= 0`). A point without an `island` fact is an empty point.


## Output Format

`bridge(R,C,X)`: one atom for every cell `(R,C)` (`R` and `C` in `1..S`), where `X` is the diagonal of the bridge built on that cell:

- `b` (backslash, `\`): the bridge joins the top-left corner `(R,C)` and the bottom-right corner `(R+1,C+1)`;
- `f` (forward slash, `/`): the bridge joins the top-right corner `(R,C+1)` and the bottom-left corner `(R+1,C)`.

The bridges must satisfy all rules: every island `(R,C)` with `island(R,C,B)` is an endpoint of exactly `B` bridges, and the bridges, seen as edges between points, form no cycle.


## Constraints

Instances are guaranteed to satisfy the following constraints:

- `S` does not exceed 20
- `B` does not exceed 4
