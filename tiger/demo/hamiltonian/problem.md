---
input: [node/1, edge/2]
output: [cycle/2]
hide_templates: ["@dumbo/connected graph", "@dumbo/connected undirected graph", "@dumbo/strongly connected components", "@dumbo/condensation graph", "@dumbo/all simple directed paths*", "@dumbo/hamiltonian*"]
---
# Hamiltonian cycle

Given a directed graph (`node/1`, `edge/2`), find a cycle that visits every node exactly once.
`cycle(X,Y)` says that the cycle goes from `X` to `Y`, along an edge of the graph.
