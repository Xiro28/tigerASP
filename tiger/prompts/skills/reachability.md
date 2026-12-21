---
description: "Reachability, connectivity, paths and cycles written by hand: recursive rules from a start, constraints on what is not reached."
kind: "Connections between places or nodes: paths, routes, connected regions, cycles, what can be reached from where."
topics: [graphs, closures]
---
# Reachability and connectivity

Templates first (dumbo-asp, graphs and closures): `@dumbo/reachable nodes`, `@dumbo/connected graph`,
`@dumbo/transitive closure`, `@dumbo/cycle detection`; `find_templates` finds the others. Write by hand what none
does, as below.

- Reachability is a recursive definition from a start:

      reach(X) :- start(X).
      reach(Y) :- reach(X), link(X,Y).

  `link` is the graph's edges when the graph is given, the chosen ones (`link(X,Y) :- cycle(X,Y).`) when the
  structure is guessed; for undirected links, derive both directions.
- Positive recursion is the least fixpoint: an atom is derived only through a chain from the facts, never by
  supporting itself. Two nodes linked to each other but not to the start are not reached. Keep `not` out of the
  recursion.
- Connected: one start (`start(X) :- X = #min { Y : node(Y) }.`), then `:- node(X), not reach(X).`
- Cells of a grid: link the neighbours that belong to the region,
  `link((R,C),(R2,C2)) :- in(R,C), in(R2,C2), |R-R2| + |C-C2| = 1.`, then the same.
- One piece (a single cycle, path or tree made of chosen links): counts per node (degrees) alone also accept
  several separate pieces; require every node reached from a start along the chosen links.
- Transitive closure: `tc(X,Y) :- link(X,Y).` and `tc(X,Z) :- tc(X,Y), link(Y,Z).`; acyclic is `:- tc(X,X).`
- Distances, bounded by the input: `dist(X,0) :- start(X).` and
  `dist(Y,D+1) :- dist(X,D), link(X,Y), D < N, nodes(N).`; the shortest is `#min { D : dist(Y,D) }`. It grounds
  once per node and distance: keep N small.
