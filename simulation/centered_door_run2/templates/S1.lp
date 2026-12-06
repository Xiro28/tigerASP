__template__("tiger/S1").
__doc__("Find the central nodes of a tree: a node is central when removing it (with its edges) leaves pieces of at most ceil(N/2) nodes each.").
__node(X) :- nodes(N); X = (0..(N-1)).
__adj(A,B) :- edge(A,B).
__adj(B,A) :- edge(A,B).
__down(0,Y) :- __adj(0,Y).
__down(X,Y) :- __down(P,X); __adj(X,Y); Y != P.
__below(X,Y) :- __down(X,Y).
__below(X,Z) :- __below(X,Y); __down(Y,Z).
__half(H) :- nodes(N); H = ((N+1)/2).
__rest(L) :- nodes(N); __half(H); L = ((N-H)-1).
__big(X) :- __down(X,C); __half(H); H <= #count { Y: __below(C,Y) }.
__big(X) :- __node(X); __rest(L); L > #count { Y: __below(X,Y) }.
central(X) :- __node(X); not __big(X).
__end__.
