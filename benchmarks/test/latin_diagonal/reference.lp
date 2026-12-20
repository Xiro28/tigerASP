% Reference encoding: diagonal Latin square of size N with clues.
num(1..N) :- size(N).
1 { assign(R,C,V) : num(V) } 1 :- num(R), num(C).
:- assign(R,C1,V), assign(R,C2,V), C1 < C2.
:- assign(R1,C,V), assign(R2,C,V), R1 < R2.
:- assign(R1,R1,V), assign(R2,R2,V), R1 < R2.
:- assign(R1,C1,V), assign(R2,C2,V), size(N), C1 = N+1-R1, C2 = N+1-R2, R1 < R2.
:- clue(R,C,V), not assign(R,C,V).
#show assign/3.
