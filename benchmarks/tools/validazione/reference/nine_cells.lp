{ increments(R,C,A,N) : N = 1..9 } 1 :- cell(R,C,_), A = 1..5.
:- cell(R,C,V), #sum{ A*N,own,A : increments(R,C,A,N) ; N,near,R2,C2,A : increments(R2,C2,A,N), |R-R2|+|C-C2| = 1 } != 9-V.
#show increments/4.
