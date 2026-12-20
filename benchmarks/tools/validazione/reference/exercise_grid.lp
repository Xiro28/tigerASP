n(1..S) :- size(S).
1 { assign(I,J,0..1) } 1 :- n(I), n(J).
:- given(I,J,V), not assign(I,J,V).
:- n(I), size(S), #count{ J : assign(I,J,1) } != S/2.
:- n(J), size(S), #count{ I : assign(I,J,1) } != S/2.
:- assign(I,J,V), assign(I,J+1,V), assign(I,J+2,V).
:- assign(I,J,V), assign(I+1,J,V), assign(I+2,J,V).
diffrow(I,K) :- assign(I,J,V), assign(K,J,1-V), I < K.
:- n(I), n(K), I < K, not diffrow(I,K).
diffcol(J,K) :- assign(I,J,V), assign(I,K,1-V), J < K.
:- n(J), n(K), J < K, not diffcol(J,K).
#show assign/3.
