ok(X,Y) :- reward(X,Y,R), R >= 0.
{ link(X,Y,X+1,Y) } :- ok(X,Y), ok(X+1,Y).
{ link(X,Y,X,Y+1) } :- ok(X,Y), ok(X,Y+1).
nb(X,Y,X2,Y2) :- link(X,Y,X2,Y2).
nb(X2,Y2,X,Y) :- link(X,Y,X2,Y2).
on(X,Y) :- nb(X,Y,_,_).
:- on(X,Y), #count{ X2,Y2 : nb(X,Y,X2,Y2) } != 2.
:- not on(_,_).
first(X,Y) :- on(X,Y), #count{ X2,Y2 : on(X2,Y2), (X2,Y2) < (X,Y) } = 0.
reach(X,Y) :- first(X,Y).
reach(X2,Y2) :- reach(X,Y), nb(X,Y,X2,Y2).
:- on(X,Y), not reach(X,Y).
:- length(L), #count{ X,Y : on(X,Y) } > L.
:- budget(B), #sum{ C,X,Y : on(X,Y), cost(X,Y,C) } > B.
#maximize{ R-C,X,Y : on(X,Y), reward(X,Y,R), cost(X,Y,C) }.
fence(X,Y,X2,Y2) :- nb(X,Y,X2,Y2).
#show fence/4.
