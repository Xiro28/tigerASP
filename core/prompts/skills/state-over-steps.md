---
description: when the solution is a sequence of moves or actions over time (a plan, a puzzle solved step by step): steps, state, moves, effects, frame and goal.
---
A solution that is a sequence of moves, step by step:
1. Steps: take their number from the instance or from the problem's bound: step(1..N) :- steps(N). Step 0 is the
   initial state, given by the instance's facts.
2. State: the fewest predicates that say all a move needs, the step first: at(T,B,P,C), colour C at position P of
   bottle B after step T. Derive the rest (the height, the top) from it at the same step; never guess it.
3. Moves: one choice per step, on the elements the move needs:
       { move(T,F,To) : bottle(F), bottle(To), F != To } 1 :- step(T).
   (1 { ... } 1 when every step must move.)
4. Preconditions: constraints on the state of step T-1: :- move(T,F,_), height(F,T-1,0).
5. Effects: rules that define the state of step T from step T-1 and the move of step T.
6. Frame: what the move does not touch stays as it was, else it is lost:
       changed(T,B) :- move(T,B,_).   changed(T,B) :- move(T,_,B).
       at(T,B,P,C) :- at(T-1,B,P,C), step(T), not changed(T,B).
7. Goal: constraints on the last step: :- bottle(B), last(N), not sorted(B,N).
   When the problem asks for the fewest moves: no move after a step without one
   (:- move(T,_,_), step(T), T > 1, not moved(T-1).) and #minimize{ 1,T : move(T,_,_) }.
8. Output: the moves with the problem's names and arguments, #show only those.
9. Try it with clingo on the smallest instance, then time it on the largest: the state grounds steps times its
   arguments, so keep every argument on a small domain.
In a decomposition a subtask never defines what it reads: it reads the state of a step as state/3 and defines the
next one as next/3; the final encoding connects them: state(K+1,X,V) :- next(K,X,V).
