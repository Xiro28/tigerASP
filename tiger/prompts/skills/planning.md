---
description: "Planning over time steps: states, one action per step, preconditions, effects, what does not change, the goal, the shortest plan (also incremental, with no bound)."
---
# Planning

Templates first (dumbo-asp, planning): `@dumbo/one action per step`, `@dumbo/action preconditions`,
`@dumbo/action effects`, `@dumbo/inertia`, `@dumbo/goal at horizon`; `@dumbo/actions without gaps` with
`@dumbo/minimize plan length` for the shortest plan under a bound, `@dumbo/parallel actions` when actions that do not
conflict may share a step; `@dumbo/STRIPS state transition` for init, effects, inertia and preconditions in one
call, `@dumbo/earliest goal time` when the goals must hold together at the earliest step. Their effects are fluents
added and deleted by the chosen action alone, which grounds little. Write by hand what none does, as below.

- Steps from a bound: `step(1..H) :- horizon(H).` The state at step 0 comes from the input; the state at T from
  the state at T-1 and the action at T.
- One action per step: `{ do(T,A) : action(A) } = 1 :- step(T).`
- A precondition is a constraint on the step before: `:- do(T,move(X,Y)), not at(T-1,X).`
- An effect derives the new state: `at(T,Y) :- do(T,move(X,Y)).`
- What no action changes stays (inertia): `holds(T,F) :- holds(T-1,F), step(T), not changed(T,F).`, with
  `changed(T,F)` derived from the action at T. Without it, the state is forgotten after one step.
- The goal at the end: `:- goal(F), not holds(H,F), horizon(H).`
- The shortest plan, under a bound: allow a `wait` action, only at the end (`:- do(T,wait), do(T+1,A), A != wait.`),
  and minimize the steps that act: `#minimize { 1,T : do(T,A), A != wait }.`
- Grounding grows with the steps times the state: keep the state small and derive the rest; a tight bound helps.
- The horizon from the input, not a large constant: a bound the text gives, or one derived from the instance (the
  number of things the goal changes, say), the smallest that can hold a plan. Every step costs its whole transition.
- The effect of an action: derive the new state from the chosen action alone, through helpers on few variables.
  A lift sent to floor F: `trip(T,D) :- do(T,go(F)), floor(T-1,G), D = |F-G|.` then
  `charge(T,C-D) :- charge(T-1,C), trip(T,D).` A rule that joins the action with every value it might meet (every
  floor, every charge, every distance) grounds for every possible action at every step, and most of it is never
  used.
- When an action and its reverse always give back the state before them, forbid one right after the other
  (the lift sent straight back: `:- do(T,go(F)), do(T+1,go(G)), floor(T-1,G).`): the search explores fewer
  plans, and no shorter plan is lost.

## The shortest plan with no bound: incremental

When the text asks for the fewest steps and gives no bound, or a bound much larger than plans need, write the
program in parts, as clingo's incremental mode solves it: tiger grounds and solves step 1, then 2, and so on, and
answers with the first number of steps that has an answer set; that plan is the shortest, with no `#minimize` and
no horizon to guess, and the grounding grows only as far as needed.
- `#program step(t).` holds the rules of step t (the constant `t`, not a variable: `pos(t,P) :- pos(t-1,Q), ...`);
  the rules before it are for the state at step 0. `#program check(t).` with `#external query(t).` holds the goal,
  asked at the last step only: `:- query(t), goal(F), not holds(F,t).`
- Templates for it: `@dumbo/incremental one action per step`, `@dumbo/incremental action effects`,
  `@dumbo/incremental action preconditions`, `@dumbo/incremental inertia`.
- The examples are checked at that first step with an answer set: an example that expects a longer plan fails.
  A test block (skill examples) states the length of the shortest plan with `__expect_horizon__(N)`.

## When what an action does depends on the state

The templates above fit actions with fixed effects. When the effect depends on the state at that step (move the
top item of one stack onto another: which item, and where it lands, depend on the heights now), write the
transition by hand, small:
- Guess the action alone, then reject it with constraints on the state before it; do not derive every legal
  action with all its details first: `{ mv(T,A,B) : stack(A), stack(B), A != B } = 1 :- step(T), not done(T-1).`
  then `:- mv(T,A,_), height(T-1,A,0).`
- Carry what the preconditions read as a fluent the action updates (a height, a count, a position); do not
  recount it with an aggregate at every step: `height(T,A,N-1) :- mv(T,A,_), height(T-1,A,N).`,
  `height(T,B,N+1) :- mv(T,_,B), height(T-1,B,N).`, and the top from it:
  `top(T,S,I) :- height(T,S,N), N > 0, at(T,S,N,I).`
- Only what the action touches changes: `moved(T,S) :- mv(T,S,_).`, `moved(T,S) :- mv(T,_,S).`, then
  `height(T,S,N) :- height(T-1,S,N), step(T), not moved(T,S).` and the same for the items; on a moved stack, the
  items below the old top stay, and the item taken lands at the new top.
- The goal as a derived `done(T)`; once it holds, no step acts (`not done(T-1)` in the choice above) and
  `:- not done(H), horizon(H).`: the plan is as long as it needs to be, not a length guessed apart.
- Cut the search where no plan is lost; on a large instance this decides whether any plan is found in time:
  - Two actions in a row that move the same item are one action: taking from the stack the previous action put
    onto takes the item it put there, which could have gone straight to its second place. Forbid it, which also
    forbids undoing the previous action: `:- mv(T,_,B), mv(T+1,B,_).`
  - An action that leaves a state equal to the one before, up to things that are interchangeable, does nothing:
    when the goal does not say which stack holds what, moving the only item of a stack onto an empty one just
    swaps two stacks: `:- mv(T,A,B), height(T-1,A,1), height(T-1,B,0).`
  - Treat interchangeable things as one: of several empty stacks, move only to the first:
    `:- mv(T,_,B), height(T-1,B,0), height(T-1,C,0), C < B.`
