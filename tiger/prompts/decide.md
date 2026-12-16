Decide how to address this node. It is one call of a tool that will be called again, on this node and on its
subproblems.

$context

The steps you can choose now:
$choices

There are two ways to address a node:
- solve: write its ASP program, or fix the current one, or write it again from scratch when its approach is
  wrong (the diagnosis under a failing example says what is wrong). The program may apply templates: dumbo-asp's, the library's, and those of the subproblems of this node.
  Choose it when the node is one concern that a short program states directly (what is guessed, and the checks
  on it), or when templates already do its parts and the program only connects them.
- decompose: split the node into subproblems, each a node of its own (a folder sub/NAME, with its text, its
  interface and its examples). Each subproblem is a separate task, addressed before this node (solved, or split
  in turn); this node then applies their templates. Choose it when the node combines parts that can each be
  stated and tested alone (a structure to compute from the input, a check, a part that appears more than once),
  or when attempts keep failing (see "Stuck") and the parts should be tested one by one.

- extract: offered when the node is stuck. Split the current program into its parts, each a subproblem that starts
  with its rules (taken from the program, not fixed) and gets its own small examples; the split must behave as the
  program. The part that fails its own examples is the wrong one, and is fixed alone. Prefer it to decompose when
  the program is long and has failed several times: it keeps the work done.

The other steps:
- counterexample: offered when tiger found a subproblem that cannot give what this node needs on one of its
  examples (see "Where the failure is"). It writes that need into the subproblem as an example, so the subproblem
  is fixed first, alone. Choose it unless this node's own mapping is clearly what is wrong.
- examples: write more examples, or fix the examples with errors. Good when there are none, when an example has
  errors (see the issues), or when none of them can reject a wrong solution (one that accepts too much would pass).
  A wrong example misleads every later step: fix it first.
- ask: stop and ask a human (offered when the node is stuck, or an example was kept against the solution). Choose
  it when the node cannot be completed as it is: an example you still believe is wrong, a text that contradicts
  an example or leaves out something needed, or a part that keeps failing although the text and the examples
  look right. A large node that keeps failing is better decomposed first: the part that fails becomes a small
  subproblem, and a question on it (a few lines, a few small examples) is precise and quick to answer.
- done: the node passes all its examples. Offered too when the only examples it fails are examples you wrote and
  kept against the solution, while it passes every example of the human: choose done when the solution is right
  and those examples are wrong (they stay marked as disputed), examples to correct them, ask when you cannot tell. Offered with "examples" when some constraints are tested by no example
  (see "Constraints no example tests"): choose done when such a constraint is not needed or is clearly right,
  examples when a wrong solution without it would go unnoticed.
$hint
Answer with the reason in one or two sentences, then the step, then a hint for that step (what to do or avoid,
from the history).
