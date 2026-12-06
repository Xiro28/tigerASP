Problem:

# The Centered Door

The old research wing is sealed by two mechanical doors, each governed by a
network of **chips** connected by **wires**. A door only reacts when its network
is **connected**, i.e. when it is a single piece, with a path of wires between every pair of
chips. When it is, the mechanism powers up the one chip that sits at the network's
balance point, the **central chip**, and the door swings open.

> **Central chip.** In a connected network of N chips, a chip is *central* if
> removing it (together with its wires) leaves pieces that each contains **at most
> ceil(N/2)** chips.

You are standing in front of the **exit door**. Its network is a perfectly good
**tree**, but the wire that should carry current from its central chip to the
release button has been cut, and you have no spare wire.

So you turn to the **entrance door** behind you and harvest wire from it. You may pull out a wire **only if the entrance network stays connected afterwards**, and if **every chip that was central remains central**. Every wire you remove is spliced into one long cable, whose length is the **sum of the lengths** of the removed wires.

Each chip of the exit door sits at a known **distance** from the release button.
Your cable can power an exit chip if it is **at least as long** as that chip's
distance. If your cable reaches a **central** exit chip, the door opens.

## Goal

Determine the index of the central exit chip that your cable can reach (the chip
that opens the door) or report that no central exit chip is within reach. At most
one such chip exists in any instance.


## Input Format (facts)

- `entrance_chips(Ne)`: the entrance chips are labeled `0 .. Ne-1`.
- `entrance_wire(A,B,L)`: a wire of length `L` between entrance chips `A` and `B` (one fact per wire).
- `exit_chips(Ns)`: the exit chips are labeled `0 .. Ns-1`.
- `exit_wire(A,B)`: a wire between exit chips `A` and `B` (one fact per wire).
- `distance(I,D)`: `D` is the distance of exit chip `I` from the release button (one fact per exit chip).


## Output Format

`opens(X)`: a single atom, where `X` is the label of the central exit chip that the cable opens, or
`-1` if no central exit chip is reachable.


## Constraints

Instances are guaranteed to satisfy the following constraints:

* `2 ≤ Ne ≤ 100000` and `1 ≤ Me ≤ 200000`, where `Me` is the number of entrance wires
* `2 ≤ Ns ≤ 100000` and the exit network is a **tree** (`Ns - 1` wires)
* `0 ≤ Di ≤ 10^9` and `0 ≤ L ≤ 100000`
* The entrance network is **connected**.
* Each network has **at least one** central chip.
* There is **never more than one** valid answer.

This problem is inspired by the Prologin 2022 problem [Porte centrée](https://prologin.org/train/2022/semifinal/porte_centree) (in French)


Program composed from the subtasks:
#defined exit_chips/1.
#defined exit_wire/2.
#defined entrance_chips/1.
#defined entrance_wire/3.
#defined distance/2.

% ---- S1: Find the central nodes of a tree: a node is central when removing it (with its edges) leaves pieces of at most ceil(N/2) nodes each. (agent)
__template__("tiger/S1").
__doc__("Find the central nodes of a tree: a node is central when removing it (with its edges) leaves pieces of at most ceil(N/2) nodes each.").
__node(X) :- nodes(N); X = (0..(N-1)).
__adj(A,B) :- edge(A,B).
__adj(B,A) :- edge(A,B).
__down(0,Y) :- __adj(0,Y).
__down(X,Y) :- __down(P,X); __adj(X,Y); Y != P.
__below(X,Y) :- __down(X,Y).
__below(X,Z) :- __below(X,Y); __down(Y,Z).
__half(H) :- nodes(N); H = ((N+1)/2).
__rest(L) :- nodes(N); __half(H); L = ((N-H)-1).
__big(X) :- __down(X,C); __half(H); H <= #count { Y: __below(C,Y) }.
__big(X) :- __node(X); __rest(L); L > #count { Y: __below(X,Y) }.
central(X) :- __node(X); not __big(X).
__end__.
__apply_template__("tiger/S1", (central, exit_central), (edge, exit_wire), (nodes, exit_chips)).

% ---- S2: Compute the largest total length of a set of edges that can be removed together from a connected weighted undirected graph so that it stays connected. (agent)
__template__("tiger/S2").
__doc__("Compute the largest total length of a set of edges that can be removed together from a connected weighted undirected graph so that it stays connected.").
__adj(A,B,L,A,B) :- wedge(A,B,L).
__adj(B,A,L,A,B) :- wedge(A,B,L).
__from(L,A,B,A) :- wedge(A,B,L).
__from(L,A,B,Y) :- __from(L,A,B,X); __adj(X,Y,L2,A2,B2); (L2,A2,B2) < (L,A,B).
__gone(A,B,L) :- wedge(A,B,L); __from(L,A,B,B).
removable(W) :- W = #sum { L,A,B: __gone(A,B,L) }.
__end__.
__apply_template__("tiger/S2", (nodes, entrance_chips), (removable, cable), (wedge, entrance_wire)).

% ---- S3: Pick the candidate node whose distance is within a budget, or -1 when no candidate is within it. (agent)
__template__("tiger/S3").
__doc__("Pick the candidate node whose distance is within a budget, or -1 when no candidate is within it.").
__within(X) :- candidate(X); dist(X,D); budget(B); D <= B.
__found :- __within(X).
pick(X) :- __within(X).
pick(-1) :- not __found.
__end__.
__apply_template__("tiger/S3", (budget, cable), (candidate, exit_central), (dist, distance), (pick, opens)).

#show opens/1.


Run on the example: SAT, expected output matched: True
Answer set:
opens(2)