<output>opens/1</output>
<example>
</example>
<expected>
</expected>
<subtask>
{
"goal": "Find the central nodes of a tree: a node is central when removing it (with its edges) leaves pieces of at most ceil(N/2) nodes each.",
"description": "nodes(N): the tree has the nodes 0..N-1 (2 <= N <= 100000). edge(A,B): an undirected edge between nodes A and B, one fact per edge, in one direction only (edge(A,B) also joins B to A); the edges form a tree (N-1 edges, connected). central(X) for every node X such that, when X and its edges are removed, every connected piece that is left has at most ceil(N/2) nodes (ceil(N/2) = (N+1)/2 with integer division). A tree has at least one central node and may have more than one; derive them all. The tree can have up to 100000 nodes and be a long path: the code must stay small to ground at that size.",
"in": "nodes/1, edge/2",
"visible": "central/1",
"rename": {"nodes": "exit_chips", "edge": "exit_wire", "central": "exit_central"},
"adapters": ""
}
</subtask>
<subtask>
{
"goal": "Compute the largest total length of a set of edges that can be removed together from a connected weighted undirected graph so that it stays connected.",
"description": "nodes(N): the graph has the nodes 0..N-1 (2 <= N <= 100000). wedge(A,B,L): an undirected edge of length L (0 <= L <= 100000) between nodes A and B, one fact per edge, in one direction only; two facts with the same A and B but different L are two different edges. The graph is connected (up to 200000 edges). removable(W): W is the largest sum of the lengths of a set of edges whose removal leaves the graph (all its N nodes) connected; W = 0 when no edge can be removed (the graph is already a tree). One removable/1 atom, in a single answer set: the code must not enumerate the possible sets as answer sets, and must stay small to ground at 100000 nodes and 200000 edges.",
"in": "nodes/1, wedge/3",
"visible": "removable/1",
"rename": {"nodes": "entrance_chips", "wedge": "entrance_wire", "removable": "cable"},
"adapters": ""
}
</subtask>
<subtask>
{
"goal": "Pick the candidate node whose distance is within a budget, or -1 when no candidate is within it.",
"description": "candidate(X): X is a candidate node (a non-negative integer). dist(X,D): node X has distance D (0 <= D <= 10^9), one fact per node (also for nodes that are not candidates). budget(B): one fact, B >= 0. pick(X) for the candidate X with D <= B (the budget is at least as large as its distance); pick(-1) when no candidate has D <= B. At most one candidate has D <= B, so there is always exactly one pick/1 atom.",
"in": "candidate/1, dist/2, budget/1",
"visible": "pick/1",
"rename": {"candidate": "exit_central", "dist": "distance", "budget": "cable", "pick": "opens"},
"adapters": ""
}
</subtask>
