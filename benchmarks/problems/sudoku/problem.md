# Sudoku

A Sudoku grid is N x N with N = K*K, divided into N subgrids of K x K cells (for K = 3: the usual 9 x 9
grid with nine 3 x 3 boxes). Fill the grid with the numbers 1..N so that every row, every column and
every subgrid contains each number exactly once. Some cells are given (clues) and must keep their number.
Rows and columns are numbered from 1; the subgrids are the blocks of rows (b-1)*K+1..b*K and columns
(d-1)*K+1..d*K.

Input format (facts):
- subgrid(K): the subgrids are K x K and the grid is (K*K) x (K*K).
- clue(R,C,V): the cell in row R and column C contains the number V.

Output format: assign(R,C,V) for every cell, meaning that the cell in row R and column C contains V.
If no grid satisfies the rules, there is no solution.
