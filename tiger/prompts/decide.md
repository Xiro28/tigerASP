Decide the next step on this node. It is one call of a tool that will be called again: choose the step that moves
the node closest to a solution that passes all its examples.

$context

The steps you can choose now:
$choices

Guidance:
- encode: write a solution from scratch. Good when the problem is small or a direct encoding is clear.
- refine: change the current solution to pass the failing examples. Good when it is close (few failures, clear cause).
- decompose: split the problem into subproblems (each with its own examples), solved one by one and combined
  through their templates. Good when the problem has several independent parts, or after several failed attempts.
- compose: write this node's solution by applying the templates of its solved subproblems.
- child:NAME: work on the subproblem NAME (it is not solved yet, or its examples do not test all its constraints).
- done: the node passes all its examples. Offered with "examples" when some constraints are tested by no example
  (see "Constraints no example tests"): choose done when such a constraint is not needed or is clearly right,
  examples when a wrong solution without it would go unnoticed.
- examples: write more examples, or fix the examples with errors. Good when there are none, when an example has
  errors (see the issues), or when none of them can reject a wrong solution (one that accepts too much would pass).
  A wrong example misleads every later step: fix it first.
$hint
Answer with the reason in one or two sentences, then the step, then a hint for that step (what to do or avoid,
from the history).
