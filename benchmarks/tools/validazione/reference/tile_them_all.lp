adj(R,C,R,C+1) :- cell(R,C,_), cell(R,C+1,_).
adj(R,C,R+1,C) :- cell(R,C,_), cell(R+1,C,_).
{ pair(R,C,R2,C2) } :- adj(R,C,R2,C2).
:- cell(R,C,_), #count{ R2,C2 : pair(R,C,R2,C2) ; R1,C1 : pair(R1,C1,R,C) } != 1.
kind(R,C,R2,C2,A,B) :- pair(R,C,R2,C2), cell(R,C,A), cell(R2,C2,B), A <= B.
kind(R,C,R2,C2,B,A) :- pair(R,C,R2,C2), cell(R,C,A), cell(R2,C2,B), A > B.
:- A = 0..3, B = A..3, #count{ R,C,R2,C2 : kind(R,C,R2,C2,A,B) } != 1.
tile(R,C,R2,C2) :- pair(R,C,R2,C2).
tile(R2,C2,R,C) :- pair(R,C,R2,C2).
#show tile/4.
