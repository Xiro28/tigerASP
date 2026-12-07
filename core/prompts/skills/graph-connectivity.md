---
description: when the problem asks for a connected selection, a tree, paths or the sizes of components in a graph: reachability, connectivity, trees, component sizes.
---
Graphs, step by step:
1. Reachability from one node, on atoms without counters (it stops on its own, also on cycles):
       reach(X) :- root(X).
       reach(Y) :- reach(X), edge(X,Y).
   For an undirected graph, give both directions first: edge(Y,X) :- edge(X,Y).
2. Connected: every selected node is reached from one of them; take the smallest as the root:
       root(X) :- X = #min{ Y : selected(Y) }, selected(X).
       :- selected(X), not reach(X).
   with reach/1 following only edges between selected nodes.
3. A tree on the N nodes: connected and N-1 edges. The bound of a choice can use only variables of its body, so
   choose the edges freely and count them in a constraint:
       { tree(A,B) : edge(A,B) }.
       :- nodes(N), #count{ A,B : tree(A,B) } != N-1.
4. Size of the component of each root: one aggregate per root, then the arithmetic outside it:
       size(S,Z) :- root(S), N = #count{ T : reach(S,T) }, Z = N + 1.
   (here reach/2: the nodes reached from S, S itself not counted)
5. Reachability from every node (reach/2) grounds N^2 atoms and N^3 rules: use it only when the problem needs every
   pair.
