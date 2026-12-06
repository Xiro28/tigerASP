% entrance: 4 chips, square 0-1-2-3 with lengths 1,2,3,4 and a diagonal 0-2 of length 10: keep 1,2,3 -> cable 4+10=14
entrance_chips(4). entrance_wire(0,1,1). entrance_wire(1,2,2). entrance_wire(2,3,3). entrance_wire(3,0,4). entrance_wire(0,2,10).
% exit: path 0-1-2-3-4, central 1,2,3 (ceil(5/2)=3); distances: 1 -> 20, 2 -> 14, 3 -> 30
exit_chips(5). exit_wire(0,1). exit_wire(1,2). exit_wire(2,3). exit_wire(3,4).
distance(0,0). distance(1,20). distance(2,14). distance(3,30). distance(4,1).
#show cable/1. #show exit_central/1.
