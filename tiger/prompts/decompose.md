Decide whether this node should be split into subproblems, and if so, split it. Each subproblem becomes a node of
its own (a subfolder), solved and tested alone, and becomes a template that this node applies.

$context
$templates
$hint
When a split pays off. A subproblem costs an interface, its own examples and a separate solution: it is worth it
only when it makes the whole easier to get right. In ASP that is mostly one of these:
- A general problem appears inside this one, possibly more than once. Make it a subproblem in its own terms (its
  own predicate names, as general as it naturally is, not tied to this node's), solve it once, and apply its
  template as many times as needed, each time mapping its predicates to this node's. For example, two
  colourings of the same graph that differ on every node are one colouring (one subproblem, applied twice) plus
  a constraint between them; connectivity is reachability (often already a template: see the list above).
- A part that is hard on its own, with a clear interface, and easy to test alone: computing a derived structure
  from the input, for example.
- The same logic would be written twice for different predicates (once for the rows, once for the columns of a
  grid, through a transposition): one subproblem, applied twice, says it once and is read once. Readability
  counts, not only correctness: a reader should take in each node's program at once (a short program with one
  concern).
- The node is stuck (see "Stuck"): attempts keep failing and nobody knows which part is wrong. Split the current
  program into its parts (what may be chosen, and each check or derived structure), starting from its rules, each
  part a subproblem with a few small examples you can check at a glance; this node's program applies them. The
  part that fails its own examples is the wrong one, and it is fixed alone.
Unless the node is stuck, do not split one structure into its guess and its checks (choose edges, then check that
they form a cycle; choose a value per cell, then check the rows): that only adds interfaces to something one
program says directly. If no
subproblem would be applied more than once, is a general problem, or is hard alone, and the node is not stuck, do
not split: answer with no
subproblems and say why in "reason".

How a subproblem is applied. The code of this node applies the template of subproblem NAME with
`__apply_template__("$prefix/NAME", (P, Q), ...)`: each pair (P, Q) says that the predicate P of the subproblem is
the predicate Q here, for its inputs (Q is given or defined here) and for its outputs (the template defines Q). A
predicate of the subproblem that is not mapped keeps its name. Every application gets its own copy of the
subproblem's helper predicates, so applying a template twice with different mappings gives two independent copies.
For example, with a subproblem coloring (input node/1, edge/2, fixed/2; output color/2), for two colourings
given as pair(N,C1,C2) that must differ on every node:

    __apply_template__("$prefix/coloring", (fixed, first_fixed), (color, first)).
    __apply_template__("$prefix/coloring", (fixed, second_fixed), (color, second)).
    first_fixed(N,C) :- given(N,C,_).
    second_fixed(N,C) :- given(N,_,C).
    pair(N,C1,C2) :- first(N,C1), second(N,C2).
    :- pair(N,C,C).

The subproblems:
- Usually 1 to 3. Input predicates of a subproblem are given to it as facts; its outputs are what it computes. A
  subproblem may only accept or reject its input (no output predicates): a check.
- If a template in the list above already does a part, apply it in the code instead of making a subproblem.
- Existing subproblems are kept: do not repeat them; add only what is missing (the code may apply them).

Examples of each subproblem (2 to 4, small, in the subproblem's own predicates): "input" is its input facts,
"expect" what its answer sets must be:
- "sat": false when there must be no answer set (the input violates the check), true when there must be one;
- "contains": outputs that must be answer sets; "rejects": outputs that must not be;
- "models": how many answer sets (distinct on the output predicates); "all": the outputs of all the answer sets;
- "optimum": the optimal cost per priority level;
- "cautious", "brave", "never": atoms each true in all / some / no answer set (each atom alone, not as a
  combination: an atom in "never" must be in no expected output).
An output is written as facts: "a(1). b(2,3)." ("" for an empty output). Include at least one expectation that a
wrong solution accepting too much would fail (sat: false, rejects, models, all, cautious, never or optimum).
Include inputs that a plausible wrong solution gets wrong: one that checks a weaker or a stronger condition
than the text says, or that accepts too much (an input it must reject, an output it must not give).
Check each expectation by hand: a wrong example is worse than none.

Answer with "reason" (why this split, or why none: what is reused or general), "subproblems" (none to decline),
and "code": the whole program of this node, applying the templates of the subproblems and adding the rules that
connect them. When declining, "code" may be the direct program of this node (it is recorded as an attempt), or "".
Do not run the examples by hand at length: the program is tested on them. It becomes this node's solution, tested on its examples once the subproblems
are solved.
