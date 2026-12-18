% three Latin squares: the same template, applied with different clues and outputs
__apply_template__("@tiger/latin", (given, given1), (value, first)).
__apply_template__("@tiger/latin", (given, given2), (value, second)).
__apply_template__("@tiger/latin", (given, given3), (value, third)).
given1(R,C,V) :- clue(1,R,C,V).
given2(R,C,V) :- clue(2,R,C,V).
given3(R,C,V) :- clue(3,R,C,V).

% every pair of them orthogonal: the same check, applied to each pair
__apply_template__("@tiger/orthogonal", (left, first), (right, second)).
__apply_template__("@tiger/orthogonal", (left, first), (right, third)).
__apply_template__("@tiger/orthogonal", (left, second), (right, third)).

square(1,R,C,V) :- first(R,C,V).
square(2,R,C,V) :- second(R,C,V).
square(3,R,C,V) :- third(R,C,V).
#show square/4.
