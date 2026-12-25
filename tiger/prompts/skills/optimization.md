---
description: "The problem asks for the best solution (minimize or maximize): weak constraints, priorities, and what an `optimum` example checks."
push: optimum
---
# Optimization

Templates first (dumbo-asp, optimization): `@dumbo/minimize selected`, `@dumbo/maximize selected`,
`@dumbo/minimize the maximum`, `@dumbo/subset-minimal (arity 1)`; those that minimize or maximize take the
level as an input (`level/1`, default 0). Write by hand what none does, as below.

- What the text requires stays a constraint (`:- ...`); what it prefers is a weak constraint or a #minimize. They
  choose among the answer sets; they never make one exist.
- `:~ late(J,D). [D@1,J]` costs D for every distinct tuple `D,J`: the terms after the level say what is counted
  once. `[D@1]` adds each distinct D once, however many jobs are late by D; `[1@1,J]` costs 1 per late job.
- `#minimize { D@1,J : late(J,D) }.` is the same as that weak constraint (with no `@`, the level is 0);
  `#maximize { V,I : take(I), value(I,V) }.` maximizes. The same rule for distinct tuples.
- Minimal for set inclusion, not in number (a minimal diagnosis, repair or hitting set: no answer is a proper subset
  of another): `#heuristic p(X). [1,false]` (or `@dumbo/subset-minimal (arity 1)` on p/1; arities 0 to 9 alike)
  and a line `__preferred__.`. tiger then keeps only the preferred answer sets, in every check and run (clingo's
  `--heuristic=Domain --enum-mode=domRec`). Not with weak constraints or incremental parts. A template's tests take
  `__preferred__.` too.
- Priorities: the higher `@N` is the more important criterion: it is minimized first, and a lower level only breaks its ties.
      % first the fewest cancelled lessons, then the fewest moved ones
      :~ cancelled(L). [1@2,L]
      :~ moved(L). [1@1,L]
  Use levels when the text ranks its goals ("first ..., then ..."); otherwise one level, the costs added.
- An example's `optimum` is the optimal cost, one number per level, highest level first (`optimum: [3, 7]`). With
  it, `all`, `models` and `contains` speak of the optimal answer sets only; `rejects` may give an answer set that is
  valid but costs more.
- "found 0: no weak constraint applies to this input": the atoms in the weak constraint are never derived. `run`
  the draft with `show` on them.
- Slow to prove the optimum (an example times out, or `run` finds better and better answer sets and never ends): try
  clingo's core-guided strategy, a fact of the program: `__clingo_option__("--opt-strategy", "usc").` It works up
  from the lower bound and often proves an optimum at once where the default (branch and bound, `bb`) goes on
  improving, mostly with several levels or many weak constraints. Keep it only if `run` is faster with it. Such facts
  take clingo's search options only (`--opt-strategy`, `--configuration`, `--heuristic`, ...; a flag with no value:
  `__clingo_option__("--eq-dfs").`); they never change the answer sets. A template applied may suggest options of its
  own, measured on typical instances: a suggestion of the program at a higher priority wins,
  `__clingo_option__("--opt-strategy", "usc", 1, 1).` (weight 1, priority 1).
- The weak constraints count guessed atoms (the skill choices: guess what the answer is made of). A cost on atoms
  derived from another guess leaves the solver little to work on: core-guided
  optimization finds its cores on the guessed atoms.
