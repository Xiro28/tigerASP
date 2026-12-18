# Diagonal Latin square

Fill an N x N grid with the numbers 1..N so that every row, every column and both main diagonals
contain each number exactly once. Some cells are given (clues) and must keep their number.
The main diagonal goes from cell (1,1) to cell (N,N); the anti-diagonal from cell (1,N) to cell (N,1).
Rows and columns are numbered from 1.

Input format (facts):
- size(N): the grid is N x N.
- clue(R,C,V): the cell in row R and column C contains the number V.

Output format: assign(R,C,V) for every cell, meaning that the cell in row R and column C contains V.
If no grid satisfies the rules, there is no solution.
