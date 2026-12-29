---
description: Cells, rows, columns, neighbours, lines, areas and connected regions on a board, floor or map. For problems on a rectangular grid of cells.
---
# Grids

Fix one shape for cells and keep it: `cell(R,C)` where rules do arithmetic on R and C; `(R,C)` as one term where a
cell is an element, a node or a member of a group. Check in the examples which argument is the row, and whether
counting starts from 0 or 1.

## Neighbours

Neighbours come from the cells that exist, so nothing special happens at the border:

```asp
rows(2). cols(3). blocked(1,2). crop(bean;corn).
plot(R,C) :- rows(M), cols(N), R = 1..M, C = 1..N, not blocked(R,C).
{ planted(R,C,K) : crop(K) } = 1 :- plot(R,C).
step(0,1;1,0).
:- planted(R,C,K), step(DR,DC), planted(R+DR,C+DC,K).
% => 2 answer sets
```

<!-- with templates -->
Two directions are enough for a symmetric constraint. For "next to" in both orders use the four of them, or
`@dumbo/adjacent grid cells` (`adjacent(R1,C1,R2,C2)`); with diagonals, `@dumbo/king adjacent grid cells`.
<!-- without templates -->
Two directions are enough for a symmetric constraint. For "next to" in both orders use the four of them; with
diagonals, eight.
<!-- end -->

## Rows, columns and areas are groups

Say once that a cell is in a group, then one rule covers rows, columns and any other area:

```asp
size(3). area(1,1,p). area(1,2,p). area(2,1,p).
cell(R,C) :- size(N), R = 1..N, C = 1..N.
{ lamp((R,C)) : cell(R,C) }.
in_line((R,C),(row,R)) :- cell(R,C).
in_line((R,C),(col,C)) :- cell(R,C).
in_line((R,C),(area,A)) :- area(R,C,A).
wanted(L,1) :- in_line(_,L).
<!-- with templates -->
__apply_template__("@dumbo/exactly k per group", (quota, wanted), (in_group, in_line), (selected, lamp)).
<!-- without templates -->
:- wanted(L,K), #count { X : lamp(X), in_line(X,L) } != K.
<!-- end -->
% => 4 answer sets
```

<!-- with templates -->
With values in the cells: `@dumbo/all different per group`, `@dumbo/sum per group equals target`. A whole square with
rows and columns all different: `@dumbo/Latin Square`. Blocks of consecutive cells in a line: `@dumbo/runs in line`.
<!-- end -->

## Connected cells

<!-- with templates -->
"The cells form one area" needs a recursion from one of them (skill `reachability`). On a grid it is a call:

```asp
floor(1..3,1..3). door(1,1). door(3,3).
{ paved(R,C) : floor(R,C) }.
:- door(R,C), not paved(R,C).
__apply_template__("@dumbo/connected grid cells", (cell, paved)).
#minimize { 1,R,C : paved(R,C) }.
% => optimum 5
```

`@dumbo/regions of grid cells` names every region and gives its size, when there may be several; it costs more, as each
cell may belong to many regions while the choice is open. If only some sizes matter, give them in its optional input
`wanted_size`: the others are then not computed. `@dumbo/no 2x2 block` and `@dumbo/no adjacent grid cells` are the
usual local restrictions; `@dumbo/single loop in grid` guesses a closed loop.

<!-- without templates -->
"The cells form one area" needs a recursion from one of them (skill `reachability`):

```asp
floor(1..3,1..3). door(1,1). door(3,3).
{ paved(R,C) : floor(R,C) }.
:- door(R,C), not paved(R,C).
step(0,1;1,0;0,-1;-1,0).
joined(R,C) :- (R,C) = #min { (X,Y) : door(X,Y) }.
joined(R+DR,C+DC) :- joined(R,C), step(DR,DC), paved(R+DR,C+DC).
:- paved(R,C), not joined(R,C).
#minimize { 1,R,C : paved(R,C) }.
% => optimum 5
```

<!-- end -->
## Size

A rule over two cells has four variables: on 30 x 30 cells that is 810,000 pairs. Relate only neighbours, or cells of
the same line, and compute relations of the board alone (adjacency, lines) in rules that do not read the guess.
