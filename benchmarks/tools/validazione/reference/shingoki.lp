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
circle(R,C,V) :- white(R,C,V).
circle(R,C,V) :- black(R,C,V).
:- circle(R,C,_), not used(R,C).
:- white(R,C,_), not straight(R,C).
:- black(R,C,_), straight(R,C).
arm(R,C,D,1) :- conn(R,C,D), dd(D,DR,DC), not conn(R+DR,C+DC,D).
arm(R,C,D,L+1) :- conn(R,C,D), dd(D,DR,DC), arm(R+DR,C+DC,D,L).
:- circle(R,C,V), #sum{ L,D : conn(R,C,D), arm(R,C,D,L) } != V.
first(R,C) :- used(R,C), #count{ R2,C2 : used(R2,C2), (R2,C2) < (R,C) } = 0.
reach(R,C) :- first(R,C).
reach(R+DR,C+DC) :- reach(R,C), conn(R,C,D), dd(D,DR,DC).
:- used(R,C), not reach(R,C).
#show link/3.
