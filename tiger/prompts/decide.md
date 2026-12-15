Decide the next step on this node. It is one call of a tool that will be called again: choose the step that moves
the node closest to a solution that passes all its examples.

$context

The steps you can choose now:
$choices

Guidance:
- encode: write a solution from scratch. Good when the problem is small or a direct encoding is clear.
- refine: change the current solution to pass the failing examples. Good when it is close (few failures, clear cause:
  the diagnosis under a failing example names it). Not when the node is stuck (see "Stuck"): the same kind of
  change has already failed.
- decompose: split the problem into subproblems (each with its own examples), solved one by one and combined
  through their templates. Good when a general problem appears inside this one, above all more than once (two
  colourings of a graph that must differ on every node are one colouring applied twice, and a constraint), or when a part is hard alone and easy to test alone.
  Also when the same logic would be written twice (for rows and for columns) or the program grows long and
  mixes several concerns: a split says each thing once, in a program that reads at once. Not for splitting one
  structure into its guess and its checks: encode that directly. But when the node is stuck
  (see "Stuck"), split the program into its parts to find the wrong one: each part tested alone on small examples.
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
