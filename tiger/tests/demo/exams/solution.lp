{ at(E,S) : slot(S), not unavailable(E,S) } = 1 :- exam(E).
:- shares(A,B), at(A,S), at(B,S).
:~ shares(A,B), at(A,S), at(B,S+1). [1@1,A,B]
:~ shares(A,B), at(B,S), at(A,S+1). [1@1,A,B]
#show at/2.
