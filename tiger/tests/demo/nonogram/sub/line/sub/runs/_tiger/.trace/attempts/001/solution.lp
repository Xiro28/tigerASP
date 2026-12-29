% a run starts where a filled position follows an empty one, and ends where an empty one follows
start(L,P) :- on(L,P), not on(L,P-1).
end(L,P) :- on(L,P), not on(L,P+1).

% its index: how many runs start up to it; its end: the first end from it on
index(L,P,I) :- start(L,P), I = #count { Q : start(L,Q), Q <= P }.
stop(L,P,E) :- start(L,P), E = #min { Q : end(L,Q), Q >= P }.

run(L,I,E-P+1) :- index(L,P,I), stop(L,P,E).
