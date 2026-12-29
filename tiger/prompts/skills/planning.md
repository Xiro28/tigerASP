---
description: Actions over time steps that change a state (moves, transport, switches), with preconditions, effects, what stays as it was, a goal, and shortest plans.
---
# Planning

States are at times 0..N; the action at time T leads from the state at T-1 to the state at T. Keep this convention in every
rule, and check it against the output the problem wants (does the first move have number 0 or 1?).

## The parts

1. the actions, and which one occurs at each step (the guess);
2. preconditions: what must hold at T-1;
3. effects: what changes at T;
4. inertia: what no action changes stays as it was;
5. the goal at the last step; rules that hold at every step.

<!-- with templates -->
Each is a template: `@dumbo/one action per step`, `@dumbo/action preconditions`, `@dumbo/action effects`,
`@dumbo/inertia`, `@dumbo/goal at horizon`, `@dumbo/fluent never holds`. `@dumbo/STRIPS state transition` is 2, 3 and
4 together. A program only says what the actions are:

```asp
room(hall;lab). init(at(robot,hall)). init(at(box,lab)). init(free). goal(at(box,hall)).
time(0..4).

action(go(A,B)) :- room(A), room(B), A != B.
precondition(go(A,B),at(robot,A)) :- action(go(A,B)).
adds(go(A,B),at(robot,B)) :- action(go(A,B)).
deletes(go(A,B),at(robot,A)) :- action(go(A,B)).

action(take(R)) :- room(R).
precondition(take(R),(at(robot,R);at(box,R);free)) :- room(R).
adds(take(R),held) :- room(R).
deletes(take(R),(at(box,R);free)) :- room(R).

action(drop(R)) :- room(R).
precondition(drop(R),(at(robot,R);held)) :- room(R).
adds(drop(R),(at(box,R);free)) :- room(R).
deletes(drop(R),held) :- room(R).

__apply_template__("@dumbo/one action per step").
__apply_template__("@dumbo/STRIPS state transition").
__apply_template__("@dumbo/goal at horizon").
% => has occurs(go(hall,lab),1) occurs(take(lab),2) occurs(go(lab,hall),3) occurs(drop(hall),4)
```

<!-- end -->
## Things with a place

When each thing has one value at a time (a position, a level), use the value as an argument: `value(Fluent,Value,T)`. The old value
<!-- with templates -->
then goes by itself, with nothing to delete: `@dumbo/multi-valued action effects` and
`@dumbo/inertia of multi-valued fluents`. By hand it is two rules:
<!-- without templates -->
then goes by itself, with nothing to delete. It is two rules:
<!-- end -->

```asp
time(0..2). link(a,b). link(b,c). start(van,a). start(car,b).
at(X,P,0) :- start(X,P).
{ drive(X,P,T) : at(X,Q,T-1), link(Q,P) } = 1 :- time(T), T > 0.
at(X,P,T) :- drive(X,P,T).
at(X,P,T) :- at(X,P,T-1), time(T), not drive(X,_,T).
:- at(X,P,T), at(Y,P,T), X < Y.
:- time(T), not time(T+1), not at(van,b,T).
% => has drive(car,c,1) drive(van,b,2)
```

Preconditions are in the condition of the choice (`at(X,Q,T-1), link(Q,P)`): impossible moves are never made.

## The length of the plan

<!-- with templates -->
- Given: `time(0..N)`. If steps may be idle, use `@dumbo/actions without gaps` in place of
  `@dumbo/one action per step`: the idle steps are then all at the end.
- Shortest, with a bound on the length: actions without gaps, and `@dumbo/minimize plan length`.
- Shortest, with no bound: `@dumbo/incremental STRIPS planning` tries 0, 1, 2, ... steps and stops at the first length
  that has a plan. No objective is needed; an example with an `optimum` does need one.
- When several actions may occur in a step: `@dumbo/parallel actions`.

<!-- without templates -->
- Given: `time(0..N)`. If steps may be idle, put the idle ones at the end: nothing occurs at T+1 if nothing occurs at T.
- Shortest, with a bound on the length: idle steps at the end, and minimize the steps where something occurs.

<!-- end -->
## Mistakes

- Inertia forgotten, or one that ignores the action: two positions at once. Test it: at each T each thing has one place.
- An effect at T that reads the state at T (not at T-1): a circle that supports itself or rejects everything.
- A plan that is too short by one: `time(0..N)` has N actions, not N+1.
- Slow: the horizon is too long, or the actions have many arguments. Move one thing in each action, and split `move(X,A,B)` into
  what moves and where to when the origin is known from the state.
