field(R,C) :- board(N,M), R = 1..N, C = 1..M.
delta(A,B) :- leaper(P,Q), (A,B) = (P,Q).
delta(A,B) :- leaper(P,Q), (A,B) = (Q,P).
step(DR,DC) :- delta(A,B), board(N,M), SR = (-1;1), SC = (-1;1), DR = (SR*A) \ N, DC = (SC*B) \ M.
step2(DR,DC) :- step(DR0,DC0), board(N,M), DR = (DR0+N) \ N, DC = (DC0+M) \ M.
next(R,C,R2,C2) :- field(R,C), step2(DR,DC), board(N,M), R2 = (R-1+DR) \ N + 1, C2 = (C-1+DC) \ M + 1.
1 { move(R,C,R2,C2) : next(R,C,R2,C2) } 1 :- field(R,C).
:- field(R2,C2), #count{ R,C : move(R,C,R2,C2) } != 1.
reach(1,1).
reach(R2,C2) :- reach(R,C), move(R,C,R2,C2).
:- field(R,C), not reach(R,C).
#show move/4.
