within(X) :- candidate(X), dist(X,D), budget(B), D <= B.
found :- within(X).
pick(X) :- within(X).
pick(-1) :- not found.
