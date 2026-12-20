cell(I,J) :- slice(R,C), I = 1..R, J = 1..C.
{ density(I,J,V) : V = 1..M } 1 :- cell(I,J), row_sum(I,A), col_sum(J,B), M = (A+B-|A-B|)/2.
full(I,J) :- density(I,J,_).
:- row_sum(I,S), #sum{ V,J : density(I,J,V) } != S.
:- col_sum(J,S), #sum{ V,I : density(I,J,V) } != S.
first(I,J) :- full(I,J), #count{ I2,J2 : full(I2,J2), (I2,J2) < (I,J) } = 0.
reach(I,J) :- first(I,J).
reach(I2,J2) :- reach(I,J), full(I2,J2), |I-I2| <= 1, |J-J2| <= 1.
:- full(I,J), not reach(I,J).
out(I,J) :- cell(I,J), not full(I,J), slice(R,C), I = (1;R).
out(I,J) :- cell(I,J), not full(I,J), slice(R,C), J = (1;C).
out(I2,J2) :- out(I,J), cell(I2,J2), not full(I2,J2), |I-I2|+|J-J2| = 1.
:- cell(I,J), not full(I,J), not out(I,J).
#show density/3.
