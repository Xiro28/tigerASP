% the runs of every line, as they are
__apply_template__("@tiger/line/runs", (run, actual)).

% they are exactly the clue: none missing, none more
:- clue(L,I,K), not actual(L,I,K).
:- actual(L,I,K), not clue(L,I,K).
