---
description: "Planning over time steps: states, one action per step, preconditions, effects, what does not change, the goal, the shortest plan."
---
# Planning

Templates first (dumbo-asp, planning): `@dumbo/one action per step`, `@dumbo/action preconditions`,
`@dumbo/inertia`, `@dumbo/goal at horizon`. Write by hand what none does, as below.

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
