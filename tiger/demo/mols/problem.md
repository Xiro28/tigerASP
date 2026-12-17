---
input: [size/1, clue/4]
output: [square/4]
hide_templates: ["@dumbo/*Latin*", "@dumbo/Sudoku"]
---
# Three mutually orthogonal Latin squares

Fill three N x N squares (`size(N)`; squares, rows, columns and values are numbered from 1) so that:
- each square is a Latin square: every value 1..N appears exactly once in each row and in each column;
- every two of the three squares are orthogonal: placed on top of each other, every ordered pair of values (A,B)
  appears in exactly one cell.

Some cells are given: `clue(K,R,C,V)` says that square K has value V in row R and column C. The answer is
`square(K,R,C,V)` for every square and cell. If no three squares satisfy the rules, there is no answer.

Why it is split: a Latin square and the orthogonality of two squares are general problems, each solved and tested
once (`sub/latin`, `sub/orthogonal`) and applied three times, with different mappings: three squares, three pairs.
