node(X) :- nodes(N), X = 0..N-1.
adj(A,B) :- edge(A,B).
adj(B,A) :- edge(A,B).
down(0,Y) :- adj(0,Y).
down(X,Y) :- down(P,X), adj(X,Y), Y != P.
sz(X,S) :- node(X), S = #sum{ 1,self : node(X) ; T,C : down(X,C), sz(C,T) }.
half(H) :- nodes(N), H = (N+1)/2.
big(X) :- down(X,C), sz(C,T), half(H), T > H.
big(X) :- sz(X,S), nodes(N), half(H), N - S > H.
central(X) :- node(X), not big(X).
