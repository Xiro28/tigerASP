---
description: "Planning over time steps: states, one action per step, preconditions, effects, what does not change, the goal; the bound on the steps from the instance, the length chosen by the solver; cuts that lose no plan; the shortest plan, also incremental."
kind: "Find a sequence of moves or actions, one after another over time steps, that takes a starting configuration to a goal: each action is allowed only in some states and changes part of the state, the rest stays as it was; often the plan must be as short as possible."
topics: [planning]
---
# Planning

Templates first (dumbo-asp, planning): `@dumbo/one action per step`, `@dumbo/action preconditions`,
`@dumbo/action effects`, `@dumbo/inertia`, `@dumbo/goal at horizon`; `@dumbo/actions without gaps` with
`@dumbo/minimize plan length` for the shortest plan under a bound, `@dumbo/parallel actions` when actions that do not
conflict may share a step; `@dumbo/STRIPS state transition` for init, effects, inertia and preconditions in one
call, `@dumbo/earliest goal time` when the goals must hold together at the earliest step;
`@dumbo/inertia of multi-valued fluents` with `@dumbo/multi-valued action effects` when a fluent has one value at a
time (where a thing is, what a place holds), as `value(Fluent,Value,T)`. Their effects are fluents added and deleted
(or values set) by the chosen action alone, which grounds little. Write by hand what none does, as below.

- The bound on the steps: the one the text gives; else, when any plan is accepted, one derived from the instance's
  size (`horizon(H) :- things(N), H = 3*N.`: from what the plan must move or change), with room to spare, not a
  constant fitted to the examples: a larger instance needs more steps, and with too few there is no plan, which
  takes the whole time to prove. Some room costs little, but every step grounds its whole transition, so not many
  times the steps a plan needs. The shortest plan costs much more (every shorter length proved to have none): look
  for it only when the text asks.
- Any plan accepted: the solver chooses how many steps, up to the bound, with no gaps:
  `{ step(1..H) } :- horizon(H).` and `:- step(T), T > 1, not step(T-1).`, with `time(0). time(T) :- step(T).`
  One search over every length up to the bound: no length fixed apart, none proved to have no plan.
- A number of steps the text fixes: `step(1..H) :- horizon(H).`
- The state at step 0 comes from the input; the state at T from the state at T-1 and the action at T.
- One action per step: `{ do(T,A) : action(A) } = 1 :- step(T).`
- A precondition is a constraint on the step before: `:- do(T,move(X,Y)), not at(T-1,X).`
- An effect derives the new state: `at(T,Y) :- do(T,move(X,Y)).`
- What no action changes stays (inertia): `holds(T,F) :- holds(T-1,F), step(T), not changed(T,F).`, with
  `changed(T,F)` derived from the action at T. Without it, the state is forgotten after one step.
- The goal at the last step: `:- goal(F), time(T), not step(T+1), not holds(T,F).` (a fixed number of steps:
  `:- goal(F), not holds(H,F), horizon(H).`)
- The shortest plan, under a bound: allow a `wait` action, only at the end (`:- do(T,wait), do(T+1,A), A != wait.`),
  and minimize the steps that act: `#minimize { 1,T : do(T,A), A != wait }.`
- Grounding grows with the steps times the state: keep the state small and derive the rest.
- The effect of an action: derive the new state from the chosen action alone, through helpers on few variables.
  A lift sent to floor F: `trip(T,D) :- do(T,go(F)), floor(T-1,G), D = |F-G|.` then
  `charge(T,C-D) :- charge(T-1,C), trip(T,D).` A rule that joins the action with every value it might meet (every
  floor, every charge, every distance) grounds for every possible action at every step, and most of it is never
  used.
- When two actions in a row can always be replaced by one, forbid the pair: the search explores far fewer plans,
  and every plan it drops has one as good that it keeps (below: when a cut is safe). The lift sent to F, then
  straight on to G with nothing done at F: one trip to G leaves the same state, in fewer steps and with no more
  charge, so `:- do(T,go(_)), do(T+1,go(_)).` An action and its reverse, which give back the state before them,
  are the simplest such pair (the lift sent straight back). Of the cuts, this is the one that saves the most
  search on long plans.

## The shortest plan with no bound: incremental

When the text asks for the fewest steps and gives no bound, or a bound much larger than plans need, write the
program in parts, as clingo's incremental mode solves it: tiger grounds and solves step 1, then 2, and so on, and
answers with the first number of steps that has an answer set: the shortest plan, with no `#minimize` and no
horizon to guess. Each length before it must be proved to have no plan: when plans are long, that costs more than
any plan under a bound (above), so use it only for the shortest. `run`, `check` and the examples solve such a
program this way: a small input shows its first plan. The rules above go in `#program step(t).`, with `t` for `T`.
- `#program step(t).` holds the rules of step t (the constant `t`, not a variable: `pos(t,P) :- pos(t-1,Q), ...`);
  the rules before it are for the state at step 0. `#program check(t).` with `#external query(t).` holds the goal,
  asked at the last step only: `:- query(t), goal(F), not holds(F,t).`
- Templates for it: `@dumbo/incremental one action per step`, `@dumbo/incremental action preconditions`,
  `@dumbo/incremental action effects`, `@dumbo/incremental inertia`, `@dumbo/incremental goal`;
  `@dumbo/incremental STRIPS state transition` (init, effects, inertia and preconditions in one call) and
  `@dumbo/incremental STRIPS planning` (the whole plan) when each action has fixed effects.
- An effect that depends on the state: rules of the step derive `initiated(F,t)` and `terminated(F,t)` from the
  action at t and the state at t-1, then `@dumbo/incremental inertia` keeps the rest; the frame axiom is never
  written by hand. A fluent with one value at a time (where a thing is, what a place holds) is a fluent like any
  other here (no incremental template is multi-valued): the action terminates its old value and initiates the new.
- The examples are checked at that first step with an answer set: an example that expects a longer plan fails.
  A test block (skill examples) states the length of the shortest plan with `__expect_horizon__(N)`.

## When what an action does depends on the state

The templates above fit actions with fixed effects. When the effect depends on the state at that step (a lift that
carries parcels: a trip costs charge by its length, a load needs room in the cabin), write the effects by hand,
small (incremental: as `initiated`/`terminated` for `@dumbo/incremental inertia`, above; a number such as a charge
that each step computes from the last, with rules of the step):
- Guess the action alone, then reject it with constraints on the state before it; do not derive every legal
  action with all its details first: `{ go(T,F) : floor(F) } = 1 :- step(T).` then
  `:- go(T,F), at(T-1,F).` and `:- go(T,F), at(T-1,G), charge(T-1,C), C < |F-G|.`
- Carry what the preconditions read as a fluent the action updates (a charge, a load, a position); do not
  recount it with an aggregate at every step: `load(T,N+1) :- pick(T,_), load(T-1,N).`, and the room from it:
  `:- pick(T,_), load(T-1,N), capacity(K), N >= K.`
- Only what the action touches changes: `charge(T,C) :- charge(T-1,C), step(T), not go(T,_).` and the same for
  each fluent, from the actions that change it.
- The goal as a derived `done(T)`, at the last step the solver chose: `:- time(T), not step(T+1), not done(T).`:
  the plan is as long as it needs to be, not a length guessed apart.
- Incremental (the shortest plan, with no bound): the state at 0 in the base part; in `#program step(t).` the choice
  `{ go(t,F) : floor(F) } = 1.`, the constraints and fluents with `t` and `t-1`; in `#program check(t).`,
  `#external query(t).` and `:- query(t), not done(t).`
- Cut the search only where no plan is lost: a cut that removes every plan of some input turns a solvable input
  into one with no plan. Before adding a cut, check against the effects the text gives each action that for every
  plan it removes, a plan it keeps reaches the goal in as many steps or fewer.
- Things the goal cannot tell apart (identical parcels): use them in a fixed order, the lowest-numbered first, so
  that the search does not try each permutation.
