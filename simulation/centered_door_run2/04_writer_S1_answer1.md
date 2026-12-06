<how>
The tree is rooted at node 0: down(X,Y) orients every edge away from the root (Y is a child of X), following the
edges from the root and never going back to the parent. below(X,Y): Y is in the subtree of X (a descendant), by
recursion on atoms only. Removing X leaves one piece per child C (the subtree of C: its descendants + 1 nodes) and
the piece above X (N minus the subtree of X). half(H) is ceil(N/2) = (N+1)/2. big(X): some piece has more than H
nodes: a child C with at least H descendants, or a subtree of X (descendants + 1) smaller than N - H. central(X) for
every node that is not big.
</how>
```asp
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
```
