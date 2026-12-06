OK
The definition is the problem's (pieces of at most ceil(N/2) chips after removing the node), with ceil(N/2) = (N+1)/2 for N >= 1; the interface is neutral; nodes/1 and edge/2 have the form of exit_chips/1 and exit_wire/2 (labels 0..N-1, one undirected fact per wire); several central nodes are allowed, as the problem only guarantees at least one.
