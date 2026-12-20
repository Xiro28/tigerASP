cell(R,C) :- size(N), R = 1..N, C = 1..N.
{ link(R,C,h) } :- cell(R,C), cell(R,C+1).
{ link(R,C,v) } :- cell(R,C), cell(R+1,C).
conn(R,C,r) :- link(R,C,h).
conn(R,C+1,l) :- link(R,C,h).
conn(R,C,d) :- link(R,C,v).
conn(R+1,C,u) :- link(R,C,v).
dd(u,-1,0). dd(d,1,0). dd(l,0,-1). dd(r,0,1).
used(R,C) :- conn(R,C,_).
:- used(R,C), #count{ D : conn(R,C,D) } != 2.
straight(R,C) :- conn(R,C,l), conn(R,C,r).
straight(R,C) :- conn(R,C,u), conn(R,C,d).
:- white(R,C), not straight(R,C).
:- white(R,C), conn(R,C,D), dd(D,DR,DC), conn(R,C,E), dd(E,ER,EC), D < E, straight(R+DR,C+DC), straight(R+ER,C+EC).
:- black(R,C), not used(R,C).
:- black(R,C), straight(R,C).
:- black(R,C), conn(R,C,D), dd(D,DR,DC), not conn(R+DR,C+DC,D).
first(R,C) :- used(R,C), #count{ R2,C2 : used(R2,C2), (R2,C2) < (R,C) } = 0.
reach(R,C) :- first(R,C).
reach(R+DR,C+DC) :- reach(R,C), conn(R,C,D), dd(D,DR,DC).
:- used(R,C), not reach(R,C).
#show link/3.
