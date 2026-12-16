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

The other steps:
- examples: write more examples, or fix the examples with errors. Good when there are none, when an example has
  errors (see the issues), or when none of them can reject a wrong solution (one that accepts too much would pass).
  A wrong example misleads every later step: fix it first.
- ask: stop and ask a human (offered when the node is stuck, or an example was kept against the solution). Choose
  it when the node cannot be completed as it is: an example you still believe is wrong, a text that contradicts
  an example or leaves out something needed, or a part that keeps failing although the text and the examples
  look right. A large node that keeps failing is better decomposed first: the part that fails becomes a small
  subproblem, and a question on it (a few lines, a few small examples) is precise and quick to answer.
- done: the node passes all its examples. Offered with "examples" when some constraints are tested by no example
  (see "Constraints no example tests"): choose done when such a constraint is not needed or is clearly right,
  examples when a wrong solution without it would go unnoticed.
$hint
Answer with the reason in one or two sentences, then the step, then a hint for that step (what to do or avoid,
from the history).
