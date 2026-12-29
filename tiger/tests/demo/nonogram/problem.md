---
input: [height/1, width/1, row_clue/3, col_clue/3]
output: [filled/2]
hide_templates: ["@dumbo/runs in line"]
---
# Nonogram

Fill some cells of a grid of `height(H)` rows and `width(W)` columns (numbered from 1) so that every row and
every column reads as its clue: `row_clue(R,I,K)` says that the I-th run of consecutive filled cells of row R,
from the left, has length K; `col_clue(C,I,K)` the same for column C, from the top. A row or column with no clue
has no filled cell. The answer is `filled(R,C)` for every filled cell. If no grid fits the clues, there is none.
