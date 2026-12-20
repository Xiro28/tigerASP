n(1..S) :- size(S).
side(1,l). side(1,d). side(2,u). side(2,d). side(3,l). side(3,u). side(4,u). side(4,r). side(5,r). side(5,d). side(6,l). side(6,r).
dd(u,-1,0,d). dd(d,1,0,u). dd(l,0,-1,r). dd(r,0,1,l).
{ road(R,C,T) : T = 1..6 } 1 :- n(R), n(C).
:- given(R,C,T), not road(R,C,T).
conn(R,C,D) :- road(R,C,T), side(T,D).
open(R,1,l) :- entry_row(R).
open(S,C,d) :- size(S), exit_col(C).
:- conn(R,C,D), dd(D,DR,DC,B), not conn(R+DR,C+DC,B), not open(R,C,D).
:- open(R,C,D), not conn(R,C,D).
:- row_count(R,N), #count{ C : road(R,C,_) } != N.
:- col_count(C,N), #count{ R : road(R,C,_) } != N.
reach(R,1) :- entry_row(R).
reach(R+DR,C+DC) :- reach(R,C), conn(R,C,D), dd(D,DR,DC,_), n(R+DR), n(C+DC).
:- road(R,C,_), not reach(R,C).
#show road/3.
