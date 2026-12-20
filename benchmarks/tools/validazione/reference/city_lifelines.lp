arc(U,V) :- street(U,V).
arc(V,U) :- street(U,V).
{ served(I) } :- request(I,_,_).
{ route(I,U,V) : arc(U,V) } :- served(I).
:- street(U,V), #count{ I : route(I,U,V) ; I : route(I,V,U) } > 1.
out(I,U,N) :- served(I), intersections(X), U = 1..X, N = #count{ V : route(I,U,V) }.
in(I,V,N) :- served(I), intersections(X), V = 1..X, N = #count{ U : route(I,U,V) }.
:- request(I,A,_), out(I,A,O), O != 1.
:- request(I,A,_), in(I,A,N), N != 0.
:- request(I,_,B), in(I,B,N), N != 1.
:- request(I,_,B), out(I,B,O), O != 0.
:- request(I,A,B), out(I,U,O), in(I,U,N), U != A, U != B, O != N.
:- out(I,U,O), O > 1.
reach(I,A) :- served(I), request(I,A,_).
reach(I,V) :- reach(I,U), route(I,U,V).
:- route(I,U,_), not reach(I,U).
#maximize{ 1,I : served(I) }.
#show route/3.
