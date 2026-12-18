row(1..H) :- height(H).
col(1..W) :- width(W).
{ filled(R,C) } :- row(R), col(C).

% every row reads as its clue: the lines are the rows, a position is a column
__apply_template__("@tiger/line", (line, row), (on, filled), (clue, row_clue)).

% every column reads as its clue: the lines are the columns, a position is a row
__apply_template__("@tiger/line", (line, col), (on, filled_down), (clue, col_clue)).
filled_down(C,R) :- filled(R,C).

#show filled/2.
