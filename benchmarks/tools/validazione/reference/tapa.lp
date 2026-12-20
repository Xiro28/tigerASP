cell(R,C) :- size(S), R = 1..S, C = 1..S.
cluecell(R,C) :- clue(R,C,_,_).
{ black(R,C) } :- cell(R,C), not cluecell(R,C).
:- black(R,C), black(R+1,C), black(R,C+1), black(R+1,C+1).
first(R,C) :- black(R,C), #count{ R2,C2 : black(R2,C2), (R2,C2) < (R,C) } = 0.
reach(R,C) :- first(R,C).
reach(R2,C2) :- reach(R,C), black(R2,C2), |R-R2|+|C-C2| = 1.
:- black(R,C), not reach(R,C).
d(0,-1,-1). d(1,-1,0). d(2,-1,1). d(3,0,1). d(4,1,1). d(5,1,0). d(6,1,-1). d(7,0,-1).
b(R,C,I) :- cluecell(R,C), d(I,DR,DC), black(R+DR,C+DC).
start(R,C,I) :- b(R,C,I), not b(R,C,(I+7)\8).
ext(R,C,I,I,1) :- start(R,C,I).
ext(R,C,I,(J+1)\8,L+1) :- ext(R,C,I,J,L), b(R,C,(J+1)\8), L < 8.
run(R,C,I,L) :- ext(R,C,I,J,L), not b(R,C,(J+1)\8).
run(R,C,0,8) :- cluecell(R,C), #count{ I : b(R,C,I) } = 8.
:- cluecell(R,C), V = 1..8, N = #count{ K : clue(R,C,K,V) }, #count{ I : run(R,C,I,V) } != N.
#show black/2.
