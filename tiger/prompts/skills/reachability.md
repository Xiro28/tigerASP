---
description: Reachability, connectivity, paths, cycles, distances and spanning trees in graphs, also of links that the program guesses.
---
# Reachability

Say what is reached with a recursion from the start, then forbid what is not. Never guess what is reached.

```asp
node(1..4). edge(1,2). edge(2,3). edge(3,1). edge(3,4). start(1).
reached(X) :- start(X).
reached(Y) :- reached(X), edge(X,Y).
:- node(X), not reached(X).
% => has reached(4)
```

This works because an atom is true only when a rule supports it from facts: a cycle of nodes does not support itself.
The other way round, "X is not reached if ..." with a recursion through `not`, does not work.
<!-- with templates -->
`@dumbo/reachable nodes` is these two rules, `@dumbo/transitive closure` all pairs (use it only when pairs are needed: it is
quadratic).
<!-- without templates -->
Compute what is reached from one node, not all pairs, unless pairs are needed: they are quadratic.
<!-- end -->

## Links that are guessed

The recursion reads the guess. A smallest set of cables that connects all the sites:

```asp
site(a;b;c;d). cable(a,b,4). cable(b,c,1). cable(a,c,2). cable(c,d,3). cable(b,d,5).
{ laid(X,Y) : cable(X,Y,_) }.
both(X,Y) :- laid(X,Y).
both(Y,X) :- laid(X,Y).
source(X) :- X = #min { Y : site(Y) }.
<!-- with templates -->
__apply_template__("@dumbo/reachable nodes", (start, source), (link, both), (reach, connected)).
<!-- without templates -->
connected(X) :- source(X).
connected(Y) :- connected(X), both(X,Y).
<!-- end -->
:- site(X), not connected(X).
#minimize { W,X,Y : laid(X,Y), cable(X,Y,W) }.
% => optimum 6
```

<!-- with templates -->
- With nothing else to decide, this is a minimum spanning tree: `@dumbo/computed minimum spanning tree` finds one with no
  guess, fast on large graphs. An `optimum` in the examples still needs the `#minimize`, over its tree.
- Undirected links need both directions (`both` above, or `@dumbo/symmetric closure`).
<!-- without templates -->
- Undirected links need both directions (`both` above).
<!-- end -->
- One start is enough. It must be a node that is certainly in: the smallest node when all are, a given one, or a chosen
  one (`{ source(X) : in(X) } = 1.`; then each choice of it is one more answer set of the program).
<!-- with templates -->
- Each group connected on its own (districts, teams): `@dumbo/connected per group`. A connected set of nodes that is
  itself guessed: `@dumbo/guess connected subset`.
<!-- without templates -->
- Each group connected on its own (districts, teams): one start for each group, and the group as an argument of what
  is reached.
<!-- end -->

## Paths and cycles

<!-- with templates -->
- One path from one node to another: `@dumbo/guess path between two nodes`. By hand: one link out of and into each inner node,
  and the links reached from the start (or detached cycles remain).
- No cycle: `@dumbo/acyclic graph` rejects them, `@dumbo/cycle detection` names the nodes on them. By hand, with the
  closure: `:- before(X,X).`
- An order from precedences: `@dumbo/topological levels`, `@dumbo/guess permutation respecting precedences`.
<!-- without templates -->
- One path from one node to another: one link out of and into each inner node, and the links reached from the start (or
  detached cycles remain).
- No cycle: with the closure `before` of the links, `:- before(X,X).`
<!-- end -->
- Separate two nodes: remove links, compute what is reached by the rest, and forbid the target.

```asp
link(s,a). link(s,b). link(a,t). link(b,t). link(a,b).
{ cut(X,Y) : link(X,Y) }.
flow(s).
flow(Y) :- flow(X), link(X,Y), not cut(X,Y).
:- flow(t).
#minimize { 1,X,Y : cut(X,Y) }.
% => optimum 2
```

## Distances

<!-- with templates -->
`@dumbo/shortest distance` counts links, `@dumbo/weighted shortest distance` adds weights. If only "within K steps" matters, bound
the recursion:
<!-- without templates -->
If only "within K steps" matters, bound the recursion:
<!-- end -->

```asp
road(a,b). road(b,c). road(c,d). road(d,a). limit(2).
near(a,0).
near(Y,D+1) :- near(X,D), road(X,Y), limit(K), D < K.
% => has near(a,0) near(b,1) near(c,2)
```

Without `D < K` the numbers grow for ever round the cycle, and grounding does not end.
