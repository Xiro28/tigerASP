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


The subtask to check:
S3 goal: Pick the candidate node whose distance is within a budget, or -1 when no candidate is within it.
   description: candidate(X): X is a candidate node (a non-negative integer). dist(X,D): node X has distance D (0 <= D <= 10^9), one fact per node (also for nodes that are not candidates). budget(B): one fact, B >= 0. pick(X) for the candidate X with D <= B (the budget is at least as large as its distance); pick(-1) when no candidate has D <= B. At most one candidate has D <= B, so there is always exactly one pick/1 atom.
   in: candidate/1, dist/2, budget/1   visible: pick/1
   rename: candidate -> exit_central, dist -> distance, budget -> cable, pick -> opens