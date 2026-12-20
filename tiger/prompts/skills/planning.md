---
description: "Planning over time steps: states, one action per step, preconditions, effects, what does not change, the goal, the shortest plan."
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
