# Nine Cells

Oops!
We got the math exercise :(

Luckily, it is a puzzle!

We are given 9 cells in a 3x3 grid, each cell containing a digit.
Our goal is to make all of them being 9.
To this aim, we can increment cells by an amount between 1 and 5 as many times we want.
As a side effect, every time we increment a cell, adjacent cells are also incremented by 1.
Two cells are adjacent if they are in the same row and their column indices differ by 1, or in the same column and their row indices differ by 1.

At the end, the value of a cell is its initial digit, plus the amounts of all the increments made on it, plus 1 for every increment made on an adjacent cell; every cell must end with value 9.


## Input Format (facts)

- `cell(R,C,V)`: the cell in row `R` (`1..3`, from top to bottom) and column `C` (`1..3`, from left to right) initially contains the digit `V`.


## Output Format

`increments(R,C,A,N)`: cell `(R,C)` is incremented by the amount `A` (`1..5`) exactly `N` times (`N >= 1`). For each cell and amount there is at most one atom; a cell and amount without an atom are never used.

Any solution is accepted.


## Constraints

Instances are guaranteed to satisfy the following constraints:

- Each of the nine cells initially contains a digit that is at least `0` and at most `8`.
