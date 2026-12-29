{ at(E,S) : slot(S), not unavailable(E,S) } = 1 :- exam(E).
:- shares(A,B), at(A,S), at(B,S).
