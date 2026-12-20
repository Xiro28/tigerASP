cell(R,C) :- block(R,C,_).
pair(R,C,R,C+1,h) :- block(R,C,A), block(R,C+1,B), A != B.
pair(R,C,R+1,C,v) :- block(R,C,A), block(R+1,C,B), A != B.
{ stitch(R,C,D) } :- pair(R,C,_,_,D).
hole(R,C) :- stitch(R,C,_).
hole(R2,C2) :- stitch(R,C,D), pair(R,C,R2,C2,D).
:- cell(R,C), #count{ R1,C1,D : stitch(R1,C1,D), pair(R1,C1,R,C,D) ; D : stitch(R,C,D) } > 1.
neighbor(A,B) :- pair(R,C,R2,C2,_), block(R,C,A), block(R2,C2,B).
neighbor(A,B) :- neighbor(B,A).
:- neighbor(A,B), A < B, stitches(N),
   #count{ R,C,D : stitch(R,C,D), pair(R,C,R2,C2,D), block(R,C,A), block(R2,C2,B) ;
           R,C,D : stitch(R,C,D), pair(R,C,R2,C2,D), block(R,C,B), block(R2,C2,A) } != N.
:- row_count(R,N), #count{ C : hole(R,C) } != N.
:- col_count(C,N), #count{ R : hole(R,C) } != N.
#show stitch/3.
