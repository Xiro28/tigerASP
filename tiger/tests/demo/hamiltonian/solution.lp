{ cycle(X,Y) : edge(X,Y) } = 1 :- node(X).
:- node(Y), #count { X : cycle(X,Y) } != 1.

% every node is reached from the first one
first(X) :- X = #min { Y : node(Y) }.
__apply_template__("@dumbo/reachable nodes", (start, first), (link, cycle), (reach, reached)).
:- node(X), not reached(X).
#show cycle/2.
