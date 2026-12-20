gate(G) :- unary(G).
gate(G) :- binary(G).
1 { function(G,0..1) } 1 :- gate(G).
row(K) :- entry(K,_,_).
val(K,X,V) :- entry(K,X,V).
% unary: 0 identity, 1 negation
val(K,O,V) :- unary(G), output(G,O), input(G,1,X), val(K,X,V), function(G,0).
val(K,O,1-V) :- unary(G), output(G,O), input(G,1,X), val(K,X,V), function(G,1).
% binary: 0 and, 1 or
val(K,O,V) :- binary(G), output(G,O), input(G,1,X), input(G,2,Y), val(K,X,A), val(K,Y,B), function(G,0), V = A*B.
val(K,O,V) :- binary(G), output(G,O), input(G,1,X), input(G,2,Y), val(K,X,A), val(K,Y,B), function(G,1), V = (A+B+1)/2.
:- value(K,O,V), not val(K,O,V).
#show function/2.
