cell(R,C) :- block(R,C,_).
{ water(R,C) } :- cell(R,C).
% the water level of a block is the same across it: a filled cell fills every cell of its block in the same row or below
water(R2,C2) :- water(R,C), block(R,C,B), block(R2,C2,B), R2 >= R.
:- row_count(R,N), #count{ C : water(R,C) } != N.
:- col_count(C,N), #count{ R : water(R,C) } != N.
#show water/2.
