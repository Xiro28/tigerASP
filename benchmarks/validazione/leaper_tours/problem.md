# Leaper Tours on Toroidal Boards

**Leapers** are non-standard chess figures, of which the knight is a special case. They move `p` fields in one direction (horizontal or vertical) and `q` fields in the other direction. As the name suggests, they "leap" over any intermediate fields, so it is sufficient to consider only the starting and landing field for one move. We will denote the kind of piece (p,q)-leaper, where p and q denote the offset to the landing field. We will only consider symmetric leapers, which means that the initial direction can be vertical or horizontal (as for the standard knight piece), so we assume `p <= q`. A standard knight is therefore a (1,2)-leaper.

We will also consider non-standard toroidal boards of variable size.
A **Toroidal Board** of size (n,m), so with n "rows" and m "columns", can be thought of as a rectangular chess board of size (n,m), but consider the board to be bent along its vertical axis such that the right hand side is glued to its left hand side, and additionally it is also bent along its horizontal axis with its top glued to the bottom. So, fields (j,m) are next to (j,1), and fields (n,k) are next to (1,k). Another way of picturing this is a doughnut-shaped board.

The problem to solve is to find a (p,q)-leaper tour on a given toroidal board of size (n,m). A tour is a sequence of leaper moves that visits each field exactly once and eventually returns to the starting position. This extends the classic knight tour: it is a (1,2)-leaper tour on an (8,8) non-toroidal standard board.

A move, precisely, goes from field `(A,B)` to field `(C,D)` when `C - A` is congruent to `±p` modulo `n` and `D - B` is congruent to `±q` modulo `m`, or `C - A` is congruent to `±q` modulo `n` and `D - B` is congruent to `±p` modulo `m` (the offsets may exceed the size of the board, as the board wraps around). The tour consists of exactly `n*m` moves: every field is left by exactly one move and reached by exactly one move, and following the moves from any field visits all the fields before coming back to it.


## Input Format (facts)

- `board(N,M)`: the toroidal board has `N` rows (`1..N`) and `M` columns (`1..M`).
- `leaper(P,Q)`: the piece is a (`P`,`Q`)-leaper, with `P <= Q`.


## Output Format

`move(A,B,C,D)`: the tour contains a leaper move from field (`A`,`B`) (row `A`, column `B`) to field (`C`,`D`). One atom for every move of the tour; the moves are not given in any specific order.

Any tour is accepted.
