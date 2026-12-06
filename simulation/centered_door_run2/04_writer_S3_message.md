Subtask: Pick the candidate node whose distance is within a budget, or -1 when no candidate is within it.
Description: candidate(X): X is a candidate node (a non-negative integer). dist(X,D): node X has distance D (0 <= D <= 10^9), one fact per node (also for nodes that are not candidates). budget(B): one fact, B >= 0. pick(X) for the candidate X with D <= B (the budget is at least as large as its distance); pick(-1) when no candidate has D <= B. At most one candidate has D <= B, so there is always exactly one pick/1 atom.
In: candidate/1, dist/2, budget/1
Visible: pick/1