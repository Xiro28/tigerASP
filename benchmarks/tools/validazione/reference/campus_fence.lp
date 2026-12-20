cellx(R,C) :- campus(NR,NC), R = 1..NR, C = 1..NC.
pt(R,C) :- campus(NR,NC), R = 1..NR+1, C = 1..NC+1.
seg(R,C,R,C+1) :- pt(R,C), pt(R,C+1).
seg(R,C,R+1,C) :- pt(R,C), pt(R+1,C).
{ fence(R,C,R2,C2) } :- seg(R,C,R2,C2).
conn(R,C,r) :- fence(R,C,R,C+1).
conn(R,C+1,l) :- fence(R,C,R,C+1).
conn(R,C,d) :- fence(R,C,R+1,C).
conn(R+1,C,u) :- fence(R,C,R+1,C).
dd(u,-1,0). dd(d,1,0). dd(l,0,-1). dd(r,0,1).
used(R,C) :- conn(R,C,_).
:- used(R,C), #count{ D : conn(R,C,D) } != 2.
first(R,C) :- used(R,C), #count{ R2,C2 : used(R2,C2), (R2,C2) < (R,C) } = 0.
reach(R,C) :- first(R,C).
reach(R+DR,C+DC) :- reach(R,C), conn(R,C,D), dd(D,DR,DC).
:- used(R,C), not reach(R,C).
:- not used(_,_).
straight(R,C) :- conn(R,C,l), conn(R,C,r).
straight(R,C) :- conn(R,C,u), conn(R,C,d).
% circles at points
:- black(R,C), not used(R,C).
:- black(R,C), straight(R,C).
:- black(R,C), conn(R,C,D), dd(D,DR,DC), not conn(R+DR,C+DC,D).
:- white(R,C), not straight(R,C).
:- white(R,C), conn(R,C,D), dd(D,DR,DC), conn(R,C,E), dd(E,ER,EC), D < E, straight(R+DR,C+DC), straight(R+ER,C+EC).
% sides of cell (R,C): top, bottom, left, right
side(R,C,t) :- cellx(R,C), fence(R,C,R,C+1).
side(R,C,b) :- cellx(R,C), fence(R+1,C,R+1,C+1).
side(R,C,l) :- cellx(R,C), fence(R,C,R+1,C).
side(R,C,r) :- cellx(R,C), fence(R,C+1,R+1,C+1).
inside(R,1) :- cellx(R,1), side(R,1,l).
inside(R,C+1) :- cellx(R,C+1), inside(R,C), not side(R,C,r).
inside(R,C+1) :- cellx(R,C+1), not inside(R,C), side(R,C,r).
:- professor(R,C), not inside(R,C).
:- student(R,C), inside(R,C).
:- admin(R,C,V), #count{ S : side(R,C,S) } != V.
:- outpost(R,C,_), not inside(R,C).
% visibility from an outpost
see(R,C,R,C,D) :- outpost(R,C,_), D = (u;d;l;r).
see(R,C,R2-1,C2,u) :- see(R,C,R2,C2,u), not side(R2,C2,t), cellx(R2-1,C2).
see(R,C,R2+1,C2,d) :- see(R,C,R2,C2,d), not side(R2,C2,b), cellx(R2+1,C2).
see(R,C,R2,C2-1,l) :- see(R,C,R2,C2,l), not side(R2,C2,l), cellx(R2,C2-1).
see(R,C,R2,C2+1,r) :- see(R,C,R2,C2,r), not side(R2,C2,r), cellx(R2,C2+1).
:- outpost(R,C,V), #count{ R2,C2 : see(R,C,R2,C2,_) } != V.
#show fence/4.
