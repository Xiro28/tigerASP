% The Centered Door: the entrance wires kept form a connected network (removing wires never breaks the
% centrality of a chip: the pieces left by removing it only get smaller); the cable is the longest possible.
echip(0..N-1) :- entrance_chips(N).
{ keep(A,B,L) } :- entrance_wire(A,B,L).
reach(0).
reach(B) :- reach(A), keep(A,B,_).
reach(A) :- reach(B), keep(A,B,_).
:- echip(C), not reach(C).
#maximize { L,A,B : entrance_wire(A,B,L), not keep(A,B,L) }.
cable(S) :- S = #sum { L,A,B : entrance_wire(A,B,L), not keep(A,B,L) }.

% Central exit chips: removing C, every piece (the chips W reachable from V avoiding C) has at most ceil(N/2) chips.
xchip(0..N-1) :- exit_chips(N).
link(A,B) :- exit_wire(A,B).
link(B,A) :- exit_wire(A,B).
piece(C,V,V) :- xchip(C), xchip(V), V != C.
piece(C,V,W) :- piece(C,V,U), link(U,W), W != C.
too_big(C) :- exit_chips(N), piece(C,V,_), #count { W : piece(C,V,W) } > (N+1)/2.
central(C) :- xchip(C), not too_big(C).

reached(C) :- central(C), distance(C,D), cable(S), D <= S.
opens(C) :- reached(C).
opens(-1) :- not reached(_).
#show opens/1.
