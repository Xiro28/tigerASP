n(1..N) :- size(N).
{ value(R,C,V) : n(V) } = 1 :- n(R), n(C).
:- value(R,C1,V), value(R,C2,V), C1 < C2.
:- value(R1,C,V), value(R2,C,V), R1 < R2.
:- given(R,C,V), not value(R,C,V).
