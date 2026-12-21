---
description: "Grids: cells, neighbours, rows, columns and diagonals as lines, cells in order along a line, points between cells."
kind: "A puzzle or layout on a rectangular grid of cells: fill the cells, place things in cells, or draw regions and lines, with rules on rows, columns, neighbouring cells and areas."
topics: [grids, Latin squares]
---
# Grids

Templates first (dumbo-asp, grids): `@dumbo/generate grid`, `@dumbo/adjacent grid cells`, `@dumbo/lines of grid`,
`@dumbo/transpose grid`, `@dumbo/connected grid cells`, `@dumbo/cells between in line`; `find_templates` finds the
others. Write by hand what none does, or what fitting one costs more rules than it saves.

- Cells from the input (`cell(R,C) :- size(N), R = 1..N, C = 1..N.`) or from its facts. A cell is one term when a
  relation needs it: `(R,C)`.
- Neighbours, computed once and reused:

      adj(R,C,R+DR,C+DC) :- cell(R,C), cell(R+DR,C+DC), DR = -1..1, DC = -1..1, |DR| + |DC| = 1.

  `|DR| = 1, |DC| = 1` for the diagonal neighbours, `(DR,DC) != (0,0)` for all eight.
- Rows and columns obey the same rule: give both as lines, then check lines once,
  `in_line(row(R),C,V) :- val(R,C,V).` and `in_line(col(C),R,V) :- val(R,C,V).` Along a diagonal `R-C` is
  constant, along an anti-diagonal `R+C`.
- Order along a line: the next cell is `C+1`. A run of marked cells starts where the previous cell is not marked:
  `start(R,C) :- mark(R,C), not mark(R,C-1).`
- Regions (connected cells): the skill `reachability`.
- Points between cells (corners, the lines of the grid): number them `(R,C)` with R and C in 0..N, and derive
  which cell touches which point: cell `(R,C)` has corners `(R-1,C-1)`, `(R-1,C)`, `(R,C-1)`, `(R,C)`.
