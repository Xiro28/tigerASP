node(X) :- nodes(N), X = 0..N-1.
adj(A,B) :- edge(A,B).
adj(B,A) :- edge(A,B).
down(0,Y) :- adj(0,Y).
down(X,Y) :- down(P,X), adj(X,Y), Y != P.
below(X,Y) :- down(X,Y).
below(X,Z) :- below(X,Y), down(Y,Z).
half(H) :- nodes(N), H = (N+1)/2.
rest(L) :- nodes(N), half(H), L = N-H-1.
big(X) :- down(X,C), half(H), #count{ Y : below(C,Y) } >= H.
big(X) :- node(X), rest(L), #count{ Y : below(X,Y) } < L.
central(X) :- node(X), not big(X).
