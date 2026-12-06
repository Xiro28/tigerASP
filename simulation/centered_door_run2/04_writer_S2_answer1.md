<how>
The edges are ordered totally by the tuple (L,A,B) (length first, ties broken by the endpoints). An edge can be
removed, in the largest removable set, exactly when its endpoints are connected by edges strictly smaller than it
(the cycle property: the edges that are not like this form a minimum spanning tree, which must be kept). from(L,A,B,X):
X is reached from A using only edges smaller than the edge (A,B,L) (adj gives each edge in both directions with its
tuple). gone(A,B,L): B is reached, so the edge is removable. removable(W): the sum of the lengths of the removable
edges, each counted once by its tuple (L,A,B). No guess: one answer set.
</how>
```asp
adj(A,B,L,A,B) :- wedge(A,B,L).
adj(B,A,L,A,B) :- wedge(A,B,L).
from(L,A,B,A) :- wedge(A,B,L).
from(L,A,B,Y) :- from(L,A,B,X), adj(X,Y,L2,A2,B2), (L2,A2,B2) < (L,A,B).
gone(A,B,L) :- wedge(A,B,L), from(L,A,B,B).
removable(W) :- W = #sum{ L,A,B : gone(A,B,L) }.
```
