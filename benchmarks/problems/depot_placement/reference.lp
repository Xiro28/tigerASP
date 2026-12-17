% Reference encoding: depots within reach of every customer, spread apart, within the budget.
edge(X,Y,L) :- road(X,Y,L).
edge(Y,X,L) :- road(X,Y,L).
bound(D) :- reach(D).
bound(S) :- spread(S).
% within(B,X,Y): a route from X to Y of length at most B
walk(B,X,X,0) :- bound(B), town(X).
walk(B,X,Z,L+M) :- walk(B,X,Y,L), edge(Y,Z,M), L+M <= B.
within(B,X,Y) :- walk(B,X,Y,_).
{ depot(T) : candidate(T,_) }.
:- budget(B), #sum { K,T : depot(T), candidate(T,K) } > B.
covered(C) :- customer(C), depot(T), reach(D), within(D,T,C).
:- customer(C), not covered(C).
:- depot(X), depot(Y), X < Y, spread(S), within(S,X,Y).
#show depot/1.
