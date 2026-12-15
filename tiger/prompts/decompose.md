Split this node into subproblems. Each subproblem becomes a node of its own (a subfolder), solved and tested
alone, and becomes a template this node applies: so give each one a clear interface and its own examples.

$context
$templates
$hint
How to split:
- 2 to 4 subproblems, each much easier than the whole, together covering it. A typical split: compute what the
  input implies, guess the candidates, check the constraints, optimize.
- A subproblem may only accept or reject its input (no output predicates): a check.
- Input predicates of a subproblem are given to it as facts: the input of this node, or outputs of other
  subproblems. Name predicates so that they connect: the same name in the output of one and the input of another.
- If a template already does a part, say so in the plan instead of making it a subproblem.
- Existing subproblems are kept: do not repeat them; add only what is missing.

Examples of each subproblem (2 to 4, small): "input" is its input facts, "expect" what its answer sets must be:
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

Answer with "reason" (why this split), "plan" (how this node will combine the subproblems: which template
calls, which rules) and "subproblems".
