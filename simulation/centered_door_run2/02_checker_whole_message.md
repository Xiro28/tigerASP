Subtask S1, checked alone:
S1 goal: Find the central nodes of a tree: a node is central when removing it (with its edges) leaves pieces of at most ceil(N/2) nodes each.
   description: nodes(N): the tree has the nodes 0..N-1 (2 <= N <= 100000). edge(A,B): an undirected edge between nodes A and B, one fact per edge, in one direction only (edge(A,B) also joins B to A); the edges form a tree (N-1 edges, connected). central(X) for every node X such that, when X and its edges are removed, every connected piece that is left has at most ceil(N/2) nodes (ceil(N/2) = (N+1)/2 with integer division). A tree has at least one central node and may have more than one; derive them all. The tree can have up to 100000 nodes and be a long path: the code must stay small to ground at that size.
   in: nodes/1, edge/2   visible: central/1
   rename: nodes -> exit_chips, edge -> exit_wire, central -> exit_central
Your evaluation: OK
The definition is the problem's (pieces of at most ceil(N/2) chips after removing the node), with ceil(N/2) = (N+1)/2 for N >= 1; the interface is neutral; nodes/1 and edge/2 have the form of exit_chips/1 and exit_wire/2 (labels 0..N-1, one undirected fact per wire); several central nodes are allowed, as the problem only guarantees at least one.

Subtask S2, checked alone:
S2 goal: Compute the largest total length of a set of edges that can be removed together from a connected weighted undirected graph so that it stays connected.
   description: nodes(N): the graph has the nodes 0..N-1 (2 <= N <= 100000). wedge(A,B,L): an undirected edge of length L (0 <= L <= 100000) between nodes A and B, one fact per edge, in one direction only; two facts with the same A and B but different L are two different edges. The graph is connected (up to 200000 edges). removable(W): W is the largest sum of the lengths of a set of edges whose removal leaves the graph (all its N nodes) connected; W = 0 when no edge can be removed (the graph is already a tree). One removable/1 atom, in a single answer set: the code must not enumerate the possible sets as answer sets, and must stay small to ground at 100000 nodes and 200000 edges.
   in: nodes/1, wedge/3   visible: removable/1
   rename: nodes -> entrance_chips, wedge -> entrance_wire, removable -> cable
Your evaluation: OK
The problem allows removing a wire only if the network stays connected and every chip that was central stays central. The second condition is not written here, but it has the same scope: removing edges only splits further the pieces left by removing a chip (each piece without the wire lies inside a piece with it), while N stays the same, so a chip that was central stays central whenever the network stays connected. The cable is the sum of the removed lengths and a chip is reached when the cable is at least its distance, so the largest removable sum is what decides. nodes/1 and wedge/3 have the form of entrance_chips/1 and entrance_wire/3.

Subtask S3, checked alone:
S3 goal: Pick the candidate node whose distance is within a budget, or -1 when no candidate is within it.
   description: candidate(X): X is a candidate node (a non-negative integer). dist(X,D): node X has distance D (0 <= D <= 10^9), one fact per node (also for nodes that are not candidates). budget(B): one fact, B >= 0. pick(X) for the candidate X with D <= B (the budget is at least as large as its distance); pick(-1) when no candidate has D <= B. At most one candidate has D <= B, so there is always exactly one pick/1 atom.
   in: candidate/1, dist/2, budget/1   visible: pick/1
   rename: candidate -> exit_central, dist -> distance, budget -> cable, pick -> opens
Your evaluation: OK
It is the goal and the output format of the problem: the central exit chip whose distance is at most the cable length (at least as long as the distance), else -1; at most one exists. candidate/1 is the central chips, dist/2 has the form of distance/2, budget/1 is the cable length, pick/1 is opens/1.

Above are your evaluations of each subtask, checked alone. Now check the whole decomposition of the problem.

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


The decomposition, as it was read:

output: opens/1
example facts: -
expected: -
instance inputs: exit_chips/1, exit_wire/2, entrance_chips/1, entrance_wire/3, distance/2

S1 goal: Find the central nodes of a tree: a node is central when removing it (with its edges) leaves pieces of at most ceil(N/2) nodes each.
   description: nodes(N): the tree has the nodes 0..N-1 (2 <= N <= 100000). edge(A,B): an undirected edge between nodes A and B, one fact per edge, in one direction only (edge(A,B) also joins B to A); the edges form a tree (N-1 edges, connected). central(X) for every node X such that, when X and its edges are removed, every connected piece that is left has at most ceil(N/2) nodes (ceil(N/2) = (N+1)/2 with integer division). A tree has at least one central node and may have more than one; derive them all. The tree can have up to 100000 nodes and be a long path: the code must stay small to ground at that size.
   in: nodes/1, edge/2   visible: central/1
   rename: nodes -> exit_chips, edge -> exit_wire, central -> exit_central

S2 goal: Compute the largest total length of a set of edges that can be removed together from a connected weighted undirected graph so that it stays connected.
   description: nodes(N): the graph has the nodes 0..N-1 (2 <= N <= 100000). wedge(A,B,L): an undirected edge of length L (0 <= L <= 100000) between nodes A and B, one fact per edge, in one direction only; two facts with the same A and B but different L are two different edges. The graph is connected (up to 200000 edges). removable(W): W is the largest sum of the lengths of a set of edges whose removal leaves the graph (all its N nodes) connected; W = 0 when no edge can be removed (the graph is already a tree). One removable/1 atom, in a single answer set: the code must not enumerate the possible sets as answer sets, and must stay small to ground at 100000 nodes and 200000 edges.
   in: nodes/1, wedge/3   visible: removable/1
   rename: nodes -> entrance_chips, wedge -> entrance_wire, removable -> cable

S3 goal: Pick the candidate node whose distance is within a budget, or -1 when no candidate is within it.
   description: candidate(X): X is a candidate node (a non-negative integer). dist(X,D): node X has distance D (0 <= D <= 10^9), one fact per node (also for nodes that are not candidates). budget(B): one fact, B >= 0. pick(X) for the candidate X with D <= B (the budget is at least as large as its distance); pick(-1) when no candidate has D <= B. At most one candidate has D <= B, so there is always exactly one pick/1 atom.
   in: candidate/1, dist/2, budget/1   visible: pick/1
   rename: candidate -> exit_central, dist -> distance, budget -> cable, pick -> opens


First reconsider each of your evaluations with the whole in view: an issue may be handled by another subtask (drop
it), or may be confirmed; a subtask you found right may still clash with the others. Then check what only the whole
shows:
- Coverage: every condition of the problem (each rule, the goal, the output format) is implemented by some subtask,
  once, with its exact scope.
- Independence: every subtask is neutral and stands alone; it connects to the others only by renaming: the "visible"
  of one and the "in" of another renamed onto the same predicate (same arity, argument order and meaning). Every
  other "in" is renamed onto an input of the instance (or given by an adapter from one); the instance inputs listed
  above are only predicates the input format gives; every output of the problem is the renamed "visible" of exactly
  one subtask.
- Size: reduce the subtasks further where you can, both ways: split a subtask that does more than one thing into
  smaller ones; merge pieces that mean nothing alone.
- Reuse: two subtasks with the same pattern (the same goal but for the names) are written once: the second one
  becomes {"reuse": "S1", "rename": ..., "adapters": ...}, the template of the first applied with its own renaming.

What clingo can do, to judge whether each subtask can be written well:
clingo syntax (not Prolog). Use only these forms:
- Ranges: define a domain, then use it in bodies:
    num(1..N) :- size(N).
    p(X) :- num(X).
  Never X in 1..N, X(1..N), between(1,N,X) or X = 1..N in a body.
- Comparisons: = != < <= > >= (never =<, \=, ==, is).
- Integer division is / and modulo is \ : (R-1)/K, X\2 (never div, //, mod).
- Choice: inside { } an atom comes before the colon:
    1 { assign(R,C,V) : num(V) } 1 :- num(R), num(C).
- Counting: #count{ X : condition } compared with a number, in a body or a constraint; to count pairs, put more terms before the colon -> #count{ R,C : assign(R,C,V) } != 1.
  Never { X : ... } without #count.
- Aggregates (#count, #sum, #min, #max) and weak constraints work on a set of tuples: equal tuples count once.
  Put in the tuple every variable that tells the elements apart:
    T = #sum{ W,I : item(I,W) }          (never #sum{ W : item(I,W) }: two items of weight 5 would add 5)
    M = #max{ V,I : value(I,V) }          #min likewise
    :~ pick(I,W). [W@1,I]                (cost W for each picked item; [W@1] would pay each weight once)
    #minimize{ W,I : pick(I,W) }.        #maximize likewise; a higher @level counts first
  In a body an aggregate is compared or assigned: S = #sum{ ... }, #count{ ... } >= 2.
- Constraint: :- body.  Every rule ends with a period.
- Safety: every variable of a rule must appear in a positive body atom (bind it with a domain such as num(X)).
Grounding size (clingo makes every rule ground before solving: keep it small):
- A rule with k variables over a domain of N values makes up to N^k ground rules: count them before writing it.
- Recursion must stop on its own: a rule deriving p(X,D+1) from p(Y,D) never ends on a graph with a cycle,
  and "not p(X)" on the predicate the rule defines does not stop it. Recurse on atoms without counters
  (reach(X) :- reach(Y), edge(Y,X).) or bound the counter with a domain (D < N).
- Reachability from one node (reach/1) grounds N atoms, from every node (reach/2) N^2: use the pair only when
  needed.
- An aggregate inside a rule for every element grounds its whole set once per element.
- Guess with one choice rule and check with constraints; a constraint that repeats what the choice already
  ensures only adds ground rules.
- Never carry a number computed step by step from a guess or a recursion as an argument of an atom (a total
  built by adding one step at a time): clingo grounds one atom for every value it may take. Count or sum the
  atoms themselves in one aggregate instead, and compare two totals in one aggregate by giving the second
  negative weights: #sum{ W,I : a(I,W) ; -W,I : b(I,W) } > 0.
- Never guess what the input already determines: a choice among N elements makes every rule that depends on it
  ground N times. Derive it instead (for example the smallest element, with #min).

Decide only after this: if the decomposition is right, answer OK only. Otherwise answer with the whole corrected
decomposition, in the required format: every subtask, also those that do not change.
