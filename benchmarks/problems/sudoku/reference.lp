% Reference encoding: Sudoku with subgrids of size K (grid of size K*K) and clues.
num(1..N) :- subgrid(K), N = K*K.
1 { assign(R,C,V) : num(V) } 1 :- num(R), num(C).
:- assign(R,C1,V), assign(R,C2,V), C1 < C2.
:- assign(R1,C,V), assign(R2,C,V), R1 < R2.
:- assign(R1,C1,V), assign(R2,C2,V), (R1,C1) < (R2,C2), subgrid(K), (R1-1)/K == (R2-1)/K, (C1-1)/K == (C2-1)/K.
:- clue(R,C,V), not assign(R,C,V).
#show assign/3.
