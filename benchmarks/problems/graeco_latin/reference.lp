% Reference encoding: Graeco-Latin square of size N with clues.
num(1..N) :- size(N).
1 { cell(R,C,A,B) : num(A), num(B) } 1 :- num(R), num(C).
:- cell(R,C1,A,_), cell(R,C2,A,_), C1 < C2.
:- cell(R1,C,A,_), cell(R2,C,A,_), R1 < R2.
:- cell(R,C1,_,B), cell(R,C2,_,B), C1 < C2.
:- cell(R1,C,_,B), cell(R2,C,_,B), R1 < R2.
:- cell(R1,C1,A,B), cell(R2,C2,A,B), (R1,C1) < (R2,C2).
:- clue(R,C,A,B), not cell(R,C,A,B).
#show cell/4.
