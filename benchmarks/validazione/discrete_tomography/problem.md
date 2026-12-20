# Discrete Tomography

You need to find out what is inside a box, but are not allowed to open it. You can, however, measure densities across the box, like a tomograph. We have done this for one slice - can you reconstruct the object inside? Assume that the object slice inside is connected (one piece, diagonal connections are OK) and has no holes. All densities (measured and in the object) are non-negative integers. The sums of the reconstructed object densities in each row and column must match the measurements.

The rules, precisely:

- Every cell of the slice gets a non-negative integer density; the object is made of the cells with a non-zero density.
- The densities of each row sum to the measurement of that row, and the densities of each column sum to the measurement of that column.
- The object is connected: any two of its cells are joined by a path of object cells, each horizontally, vertically or diagonally adjacent to the next.
- The object has no holes: from every cell with density zero there is a path of zero cells, each horizontally or vertically adjacent to the next, that reaches a cell on the border of the slice (the first or last row, or the first or last column).


## Input Format (facts)

- `slice(R,C)`: the slice has `R` rows (`1..R`) and `C` columns (`1..C`).
- `row_sum(I,S)`: the measured density of row `I` is `S`.
- `col_sum(J,S)`: the measured density of column `J` is `S`.


## Output Format

`density(I,J,V)`: cell `(I,J)` has density `V > 0`. One atom for every cell with a non-zero density; a cell without atom has density zero.

Any solution is accepted.
