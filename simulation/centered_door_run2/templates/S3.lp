__template__("tiger/S3").
__doc__("Pick the candidate node whose distance is within a budget, or -1 when no candidate is within it.").
__within(X) :- candidate(X); dist(X,D); budget(B); D <= B.
__found :- __within(X).
pick(X) :- __within(X).
pick(-1) :- not __found.
__end__.
