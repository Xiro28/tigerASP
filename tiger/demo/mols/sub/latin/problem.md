---
input: [size/1, given/3]
output: [value/3]
---
# A Latin square

Fill an N x N square (`size(N)`, rows, columns and values from 1 to N) so that every value appears exactly once
in each row and in each column: `value(R,C,V)` says that the cell in row R and column C holds V. The cells
`given(R,C,V)` must hold their value. If no square satisfies them, there is no answer.
