row(1..H) :- height(H).
col(1..W) :- width(W).
{ filled(R,C) } :- row(R), col(C).

__template__("line reads as its clue").
    __input__(line, 1, "a line").
    __input__(on, 2, "a line and a filled position of it").
    __input__(clue, 3, "a line, the index of a run, its length").
    % a run starts where a filled position follows an empty one, and ends where an empty one follows
    start(L,P) :- on(L,P), not on(L,P-1).
    end(L,P) :- on(L,P), not on(L,P+1).
    index(L,P,I) :- start(L,P), I = #count { Q : start(L,Q), Q <= P }.
    stop(L,P,E) :- start(L,P), E = #min { Q : end(L,Q), Q >= P }.
    run(L,I,E-P+1) :- index(L,P,I), stop(L,P,E).
    :- line(L), clue(L,I,K), not run(L,I,K).
    :- run(L,I,K), not clue(L,I,K).
__end__.

% every row, and every column
__apply_template__("line reads as its clue", (line, row), (on, filled), (clue, row_clue)).
__apply_template__("line reads as its clue", (line, col), (on, filled_down), (clue, col_clue)).
filled_down(C,R) :- filled(R,C).

#show filled/2.
