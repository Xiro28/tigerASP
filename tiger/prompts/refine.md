The current solution of this node fails some examples. Change it so that it passes all of them, without breaking
the ones that pass: fix the rules that are wrong, or, when its approach is wrong (or it was fixed several times
without success), write the whole program again from scratch.

$context
$templates
$hint
When the node has subproblems, keep applying their templates (they are solved and tested): a failure is in how they
are applied (the mapping of their predicates) or in the rules that connect them, not in their parts; do not write
their parts again here.
Find the cause of each failure in the program before you change it: which rule allows a wrong answer set, or
rejects a right one. Do not repeat a change that already failed (see the history). Answer with "thought" (briefly:
the cause of each failure), "reason" (what was wrong, and what you changed or why you rewrote it) and "code" (the
whole program, not only the changes).
