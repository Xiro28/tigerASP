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

The templates above fit actions with fixed effects. When the effect depends on the state at that step (a lift that
carries parcels: a trip costs charge by its length, a load needs room in the cabin), write the transition by hand,
small:
- Guess the action alone, then reject it with constraints on the state before it; do not derive every legal
  action with all its details first: `{ go(T,F) : floor(F) } = 1 :- step(T), not done(T-1).` then
  `:- go(T,F), at(T-1,F).` and `:- go(T,F), at(T-1,G), charge(T-1,C), C < |F-G|.`
- Carry what the preconditions read as a fluent the action updates (a charge, a load, a position); do not
  recount it with an aggregate at every step: `load(T,N+1) :- pick(T,_), load(T-1,N).`, and the room from it:
  `:- pick(T,_), load(T-1,N), capacity(K), N >= K.`
- Only what the action touches changes: `charge(T,C) :- charge(T-1,C), step(T), not go(T,_).` and the same for
  each fluent, from the actions that change it.
- The goal as a derived `done(T)`; once it holds, no step acts (`not done(T-1)` in the choice above) and
  `:- not done(H), horizon(H).`: the plan is as long as it needs to be, not a length guessed apart.
- Cut the search, but only where no plan is lost; on a large instance this can decide whether any plan is found in
  time. Check the condition that makes a cut safe against the text, action by action:
  - Two actions in a row that one action can replace: forbid the pair when the single action is allowed whenever
    the pair is, and leaves the same state (or a state at least as good). Two trips in a row with nothing done
    between are one trip, never longer: `:- go(T,_), go(T+1,_).` Not safe when the second action can do more
    than the first set up (it takes what was there before as well): then the pair is not one action.
  - An action that leaves the state as it was, or equal up to things the goal cannot tell apart, does nothing:
    forbid it (a parcel put down where it was just picked up).
  - Things the goal cannot tell apart (identical parcels, identical empty places): use them in a fixed order,
    as the lowest-numbered first, so that the search does not try each permutation.
