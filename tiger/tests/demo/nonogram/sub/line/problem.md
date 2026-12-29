---
input: [line/1, on/2, clue/3]
output: []
---
# Every line reads as its clue

Given lines (`line(L)`), the filled positions of each (`on(L,P)`) and a clue for each (`clue(L,I,K)`: the I-th run
of consecutive filled positions of line L, from position 1 up, has length K), accept only if every line reads
exactly as its clue: the same runs, in the same order, and none more. A line with no clue has no filled position.
Nothing is computed: an answer set when every line fits, none when one does not.
