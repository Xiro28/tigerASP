#defined exit_chips/1.
#defined exit_wire/2.
#defined entrance_chips/1.
#defined entrance_wire/3.
#defined distance/2.
__node_dda52d58_ff7a_46fa_8cb3_d532081cf54e(X) :- exit_chips(N); X = (0..(N-1)).
__adj_dda52d58_ff7a_46fa_8cb3_d532081cf54e(A,B) :- exit_wire(A,B).
__adj_dda52d58_ff7a_46fa_8cb3_d532081cf54e(B,A) :- exit_wire(A,B).
__down_dda52d58_ff7a_46fa_8cb3_d532081cf54e(0,Y) :- __adj_dda52d58_ff7a_46fa_8cb3_d532081cf54e(0,Y).
__down_dda52d58_ff7a_46fa_8cb3_d532081cf54e(X,Y) :- __down_dda52d58_ff7a_46fa_8cb3_d532081cf54e(P,X); __adj_dda52d58_ff7a_46fa_8cb3_d532081cf54e(X,Y); Y != P.
__below_dda52d58_ff7a_46fa_8cb3_d532081cf54e(X,Y) :- __down_dda52d58_ff7a_46fa_8cb3_d532081cf54e(X,Y).
__below_dda52d58_ff7a_46fa_8cb3_d532081cf54e(X,Z) :- __below_dda52d58_ff7a_46fa_8cb3_d532081cf54e(X,Y); __down_dda52d58_ff7a_46fa_8cb3_d532081cf54e(Y,Z).
__half_dda52d58_ff7a_46fa_8cb3_d532081cf54e(H) :- exit_chips(N); H = ((N+1)/2).
__rest_dda52d58_ff7a_46fa_8cb3_d532081cf54e(L) :- exit_chips(N); __half_dda52d58_ff7a_46fa_8cb3_d532081cf54e(H); L = ((N-H)-1).
__big_dda52d58_ff7a_46fa_8cb3_d532081cf54e(X) :- __down_dda52d58_ff7a_46fa_8cb3_d532081cf54e(X,C); __half_dda52d58_ff7a_46fa_8cb3_d532081cf54e(H); H <= #count { Y: __below_dda52d58_ff7a_46fa_8cb3_d532081cf54e(C,Y) }.
__big_dda52d58_ff7a_46fa_8cb3_d532081cf54e(X) :- __node_dda52d58_ff7a_46fa_8cb3_d532081cf54e(X); __rest_dda52d58_ff7a_46fa_8cb3_d532081cf54e(L); L > #count { Y: __below_dda52d58_ff7a_46fa_8cb3_d532081cf54e(X,Y) }.
exit_central(X) :- __node_dda52d58_ff7a_46fa_8cb3_d532081cf54e(X); not __big_dda52d58_ff7a_46fa_8cb3_d532081cf54e(X).
__adj_bc223665_2377_42e5_9793_26de9e877408(A,B,L,A,B) :- entrance_wire(A,B,L).
__adj_bc223665_2377_42e5_9793_26de9e877408(B,A,L,A,B) :- entrance_wire(A,B,L).
__from_bc223665_2377_42e5_9793_26de9e877408(L,A,B,A) :- entrance_wire(A,B,L).
__from_bc223665_2377_42e5_9793_26de9e877408(L,A,B,Y) :- __from_bc223665_2377_42e5_9793_26de9e877408(L,A,B,X); __adj_bc223665_2377_42e5_9793_26de9e877408(X,Y,L2,A2,B2); (L2,A2,B2) < (L,A,B).
__gone_bc223665_2377_42e5_9793_26de9e877408(A,B,L) :- entrance_wire(A,B,L); __from_bc223665_2377_42e5_9793_26de9e877408(L,A,B,B).
cable(W) :- W = #sum { L,A,B: __gone_bc223665_2377_42e5_9793_26de9e877408(A,B,L) }.
__within_6048823e_b358_4c11_8719_762254ddfe71(X) :- exit_central(X); distance(X,D); cable(B); D <= B.
__found_6048823e_b358_4c11_8719_762254ddfe71 :- __within_6048823e_b358_4c11_8719_762254ddfe71(X).
opens(X) :- __within_6048823e_b358_4c11_8719_762254ddfe71(X).
opens(-1) :- not __found_6048823e_b358_4c11_8719_762254ddfe71.
#show opens/1.
