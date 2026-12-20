number(R,C,N) :- cell(R,C,N), N > 0.
{ area(R,C,R2,C2) : number(R,C,_) } = 1 :- cell(R2,C2,_).
:- number(R,C,_), number(R2,C2,_), (R,C) != (R2,C2), area(R,C,R2,C2).
:- number(R,C,N), #count{ R2,C2 : area(R,C,R2,C2) } != N.
reach(R,C,R,C) :- number(R,C,_).
reach(R,C,R2,C2) :- reach(R,C,R1,C1), area(R,C,R2,C2), |R1-R2|+|C1-C2| = 1.
:- area(R,C,R2,C2), not reach(R,C,R2,C2).
#show area/4.
