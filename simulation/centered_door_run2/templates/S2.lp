__template__("tiger/S2").
__doc__("Compute the largest total length of a set of edges that can be removed together from a connected weighted undirected graph so that it stays connected.").
__adj(A,B,L,A,B) :- wedge(A,B,L).
__adj(B,A,L,A,B) :- wedge(A,B,L).
__from(L,A,B,A) :- wedge(A,B,L).
__from(L,A,B,Y) :- __from(L,A,B,X); __adj(X,Y,L2,A2,B2); (L2,A2,B2) < (L,A,B).
__gone(A,B,L) :- wedge(A,B,L); __from(L,A,B,B).
removable(W) :- W = #sum { L,A,B: __gone(A,B,L) }.
__end__.
