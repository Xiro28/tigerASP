# Hashi

Hello Great Builder!
Now that you had a couple of beers, it's time to work again on some construction project.

We have islands, and we have to connect them with bridges.
One or two bridges can connect islands that are in the same row or in the same column.
Bridges cannot go above islands, and cannot cross each other.

Look at those numbers in each island...
they tell us how many bridges are expected to reach those islands!
And we expect that after the bridges are built, inhabitants of each island will have the possibility to reach all other islands with their cars (i.e. there must be at least one path of bridges connecting each pair of islands).


## Input Format (facts)

- `grid_size(R,C)`: the map has `R` rows (`1..R`, from top to bottom) and `C` columns (`1..C`, from left to right).
- `island(R,C,B)`: cell `(R,C)` is an island that must be reached by exactly `B` bridges (`B > 0`). A cell without an `island` fact is water.


## Output Format

`bridge(R1,C1,R2,C2,N)`: one atom for every pair of connected islands, stating that `N` bridges (`1` or `2`) connect the island in `(R1,C1)` and the island in `(R2,C2)`. Each pair of islands appears in at most one atom (in one order only).

The bridges must satisfy all rules:

- The two islands of a bridge are different and lie in the same row or in the same column.
- A bridge does not pass over any cell holding an island, and does not cross (or share a cell with) another bridge.
- At most two bridges connect the same pair of islands.
- Every island `(R,C)` with `island(R,C,B)` is reached by exactly `B` bridges (a double connection counts as two bridges).
- Every island can be reached from every other island through a path of bridges.


## Constraints

Instances are guaranteed to satisfy the following constraints:

- `R` and `C` do not exceed 50
- `B` does not exceed 8
