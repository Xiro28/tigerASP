adj(A,B,L,A,B) :- wedge(A,B,L).
adj(B,A,L,A,B) :- wedge(A,B,L).
from(L,A,B,A) :- wedge(A,B,L).
from(L,A,B,Y) :- from(L,A,B,X), adj(X,Y,L2,A2,B2), (L2,A2,B2) < (L,A,B).
gone(A,B,L) :- wedge(A,B,L), from(L,A,B,B).
removable(W) :- W = #sum{ L,A,B : gone(A,B,L) }.
