---
input: [clue/4, size/1]
output: [cell/4]
hide_templates: ["@dumbo/*Latin*", "@dumbo/Sudoku"]
---
# Graeco-Latin square

Fill an N x N grid where every cell holds an ordered pair (A,B) of numbers in 1..N, so that:
- the first components A form a Latin square: each number appears exactly once in every row and every column;
- the second components B also form a Latin square;
- every ordered pair (A,B) appears in exactly one cell.
Some cells are given (clues) and must keep their pair. Rows and columns are numbered from 1.

Input format (facts):
- size(N): the grid is N x N.
- clue(R,C,A,B): the cell in row R and column C contains the pair (A,B).

Output format: cell(R,C,A,B) for every cell, meaning that the cell in row R and column C contains the pair (A,B).
If no grid satisfies the rules, there is no solution.
