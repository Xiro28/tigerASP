#const h = 20.
t(1..h).
{ len(1..h) } = 1.
active(K) :- t(K), len(L), K <= L.
adj(R,C,R2,C2) :- room(R,C), room(R2,C2), |R-R2|+|C-C2| = 1.
at(R,C,0) :- remote(R,C).
on(R,C,0) :- lit(R,C).
1 { move(K,R,C,R2,C2) : adj(R,C,R2,C2) } 1 :- active(K).
:- move(K,R,C,_,_), not at(R,C,K-1).
:- move(K,_,_,R2,C2), at(R2,C2,K-1).
at(R2,C2,K) :- move(K,_,_,R2,C2).
at(R,C,K) :- at(R,C,K-1), t(K), not move(K,R,C,_,_).
flip(R2,C2,K) :- move(K,_,_,R2,C2).
on(R,C,K) :- on(R,C,K-1), t(K), not flip(R,C,K).
on(R,C,K) :- room(R,C), t(K), not on(R,C,K-1), flip(R,C,K).
:- room(R,C), not on(R,C,h).
#minimize{ L : len(L) }.
#show move/5.
