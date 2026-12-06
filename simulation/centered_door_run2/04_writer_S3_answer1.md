<how>
within(X): a candidate whose distance is at most the budget. pick(X) for it; found holds when there is one, and
pick(-1) when there is none. Since at most one candidate is within the budget, there is exactly one pick/1 atom.
</how>
```asp
within(X) :- candidate(X), dist(X,D), budget(B), D <= B.
found :- within(X).
pick(X) :- within(X).
pick(-1) :- not found.
```
