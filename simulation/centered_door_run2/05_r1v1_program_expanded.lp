#defined exit_chips/1.
#defined exit_wire/2.
#defined entrance_chips/1.
#defined entrance_wire/3.
#defined distance/2.
__node_8e70e827_31b5_4244_a1cc_66e1bb9f4068(X) :- exit_chips(N); X = (0..(N-1)).
__adj_8e70e827_31b5_4244_a1cc_66e1bb9f4068(A,B) :- exit_wire(A,B).
__adj_8e70e827_31b5_4244_a1cc_66e1bb9f4068(B,A) :- exit_wire(A,B).
__down_8e70e827_31b5_4244_a1cc_66e1bb9f4068(0,Y) :- __adj_8e70e827_31b5_4244_a1cc_66e1bb9f4068(0,Y).
__down_8e70e827_31b5_4244_a1cc_66e1bb9f4068(X,Y) :- __down_8e70e827_31b5_4244_a1cc_66e1bb9f4068(P,X); __adj_8e70e827_31b5_4244_a1cc_66e1bb9f4068(X,Y); Y != P.
__below_8e70e827_31b5_4244_a1cc_66e1bb9f4068(X,Y) :- __down_8e70e827_31b5_4244_a1cc_66e1bb9f4068(X,Y).
__below_8e70e827_31b5_4244_a1cc_66e1bb9f4068(X,Z) :- __below_8e70e827_31b5_4244_a1cc_66e1bb9f4068(X,Y); __down_8e70e827_31b5_4244_a1cc_66e1bb9f4068(Y,Z).
__half_8e70e827_31b5_4244_a1cc_66e1bb9f4068(H) :- exit_chips(N); H = ((N+1)/2).
__rest_8e70e827_31b5_4244_a1cc_66e1bb9f4068(L) :- exit_chips(N); __half_8e70e827_31b5_4244_a1cc_66e1bb9f4068(H); L = ((N-H)-1).
__big_8e70e827_31b5_4244_a1cc_66e1bb9f4068(X) :- __down_8e70e827_31b5_4244_a1cc_66e1bb9f4068(X,C); __half_8e70e827_31b5_4244_a1cc_66e1bb9f4068(H); H <= #count { Y: __below_8e70e827_31b5_4244_a1cc_66e1bb9f4068(C,Y) }.
__big_8e70e827_31b5_4244_a1cc_66e1bb9f4068(X) :- __node_8e70e827_31b5_4244_a1cc_66e1bb9f4068(X); __rest_8e70e827_31b5_4244_a1cc_66e1bb9f4068(L); L > #count { Y: __below_8e70e827_31b5_4244_a1cc_66e1bb9f4068(X,Y) }.
exit_central(X) :- __node_8e70e827_31b5_4244_a1cc_66e1bb9f4068(X); not __big_8e70e827_31b5_4244_a1cc_66e1bb9f4068(X).
__adj_90364570_181c_4aba_aa8a_35d81b177f6b(A,B,L,A,B) :- entrance_wire(A,B,L).
__adj_90364570_181c_4aba_aa8a_35d81b177f6b(B,A,L,A,B) :- entrance_wire(A,B,L).
__from_90364570_181c_4aba_aa8a_35d81b177f6b(L,A,B,A) :- entrance_wire(A,B,L).
__from_90364570_181c_4aba_aa8a_35d81b177f6b(L,A,B,Y) :- __from_90364570_181c_4aba_aa8a_35d81b177f6b(L,A,B,X); __adj_90364570_181c_4aba_aa8a_35d81b177f6b(X,Y,L2,A2,B2); (L2,A2,B2) < (L,A,B).
__gone_90364570_181c_4aba_aa8a_35d81b177f6b(A,B,L) :- entrance_wire(A,B,L); __from_90364570_181c_4aba_aa8a_35d81b177f6b(L,A,B,B).
cable(W) :- W = #sum { L,A,B: __gone_90364570_181c_4aba_aa8a_35d81b177f6b(A,B,L) }.
__within_8e2b4460_d78c_42a5_bccd_dafe72b3a67a(X) :- exit_central(X); distance(X,D); cable(B); D <= B.
__found_8e2b4460_d78c_42a5_bccd_dafe72b3a67a :- __within_8e2b4460_d78c_42a5_bccd_dafe72b3a67a(X).
opens(X) :- __within_8e2b4460_d78c_42a5_bccd_dafe72b3a67a(X).
opens(-1) :- not __found_8e2b4460_d78c_42a5_bccd_dafe72b3a67a.
#show opens/1.
