---
input: [on/2]
output: [run/3]
---
# Runs of a line

Given the filled positions of some lines (`on(L,P)`, positions are integers), compute their run-length encoding:
`run(L,I,K)` says that the I-th maximal run of consecutive filled positions of line L, counting from the lowest
position, has length K. A line with no filled position has no run.
