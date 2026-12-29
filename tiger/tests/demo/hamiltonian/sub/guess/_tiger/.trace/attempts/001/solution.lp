{ cycle(X,Y) : edge(X,Y) } = 1 :- node(X).
:- node(Y), #count { X : cycle(X,Y) } != 1.
