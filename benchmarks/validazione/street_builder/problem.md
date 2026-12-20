# Street Builder

Great news!
Our proposal to build a street connecting point A with point B is approved.
The only problem is that we have to satisfy a few crazy conditions that we threw in at submission time, and the reviewer asked to reuse some existing road parts.

In short, each row and each column of a square grid is associated with an integer, being the number of cells that must contain a road part (what a crazy condition from us).
Point A is on the left of the grid, and point B is on its bottom.
To keep it easy, we can use 6 types of road parts, each joining two sides of its cell:

- type 1 is `╗`: it joins the left side and the bottom side;
- type 2 is `║`: it joins the top side and the bottom side;
- type 3 is `╝`: it joins the left side and the top side;
- type 4 is `╚`: it joins the top side and the right side;
- type 5 is `╔`: it joins the right side and the bottom side;
- type 6 is `═`: it joins the left side and the right side.

Time to shape the street we promised!

The street, precisely, is one single path of road parts: it enters the grid from point A, through the left side of the leftmost cell of row `A`; it leaves the grid towards point B, through the bottom side of the bottom cell of column `B`; along the way, every road part is joined to the next one through the side they share. Every road part of the grid belongs to the street, and the existing road parts are used as they are.


## Input Format (facts)

- `size(S)`: the grid has `S` rows (`1..S`, from top to bottom) and `S` columns (`1..S`, from left to right).
- `entry_row(A)`: point A is on the left of row `A`.
- `exit_col(B)`: point B is below column `B`.
- `col_count(C,N)`: column `C` contains exactly `N` road parts.
- `row_count(R,N)`: row `R` contains exactly `N` road parts.
- `given(R,C,T)`: cell `(R,C)` contains an existing road part of type `T`, which must be used as it is.


## Output Format

`road(R,C,T)`: cell `(R,C)` contains a road part of type `T` (`1..6`). One atom for every cell with a road part, none for the cells that are not used.

Any solution is accepted.


## Constraints

Instances are guaranteed to satisfy the following constraints:

- `S` does not exceed 15
