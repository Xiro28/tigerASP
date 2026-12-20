n(N) :- N = #count{ I : number(I,_) }.
step(1..N-1) :- n(N).
item(I) :- number(I,_).
item(N+K) :- n(N), step(K).
val(I,V) :- number(I,V).
% at step K two items alive before K are combined into item N+K
1 { pick(K,I) : item(I), I < N+K } 2 :- step(K), n(N).
:- step(K), #count{ I : pick(K,I) } != 2.
:- pick(K,I), pick(K2,I), K < K2.
:- pick(K,I), n(N), I > N, I - N >= K.
val(N+K,|A-B|) :- n(N), pick(K,I), pick(K,J), I < J, val(I,A), val(J,B).
step(K,A,B) :- pick(K,I), pick(K,J), I < J, val(I,A), val(J,B).
final(V) :- n(N), val(2*N-1,V).
#minimize{ V : final(V) }.
#show step/3.
