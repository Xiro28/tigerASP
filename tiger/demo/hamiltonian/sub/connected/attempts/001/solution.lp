first(X) :- X = #min { Y : node(Y) }.
__apply_template__("@dumbo/reachable nodes", (start, first), (link, cycle), (reach, reached)).
:- node(X), not reached(X).
