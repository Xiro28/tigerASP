Write new examples for this node: small inputs with what the solution must do on them. An example with errors
(see the issues), one kept against the solution, or one written by the model that the solution fails, can be
written again: give it with the same name, fixed (if it contradicts the text). The human's examples are never
replaced. Work out each expectation in "thought", briefly.

$context
$hint
Each example: "name" (lowercase: a new name, or the name of one that can be written again), "input" (its input facts) and "expect":
- "sat": false when there must be no answer set, true when there must be one;
- "contains": outputs that must be answer sets; "rejects": outputs that must not be;
- "models": how many answer sets (distinct on the output predicates); "all": the outputs of all the answer sets, one
  string per answer set ("a(1). b(2)." is one answer set; "a(1).", "b(2)." are two);
- "optimum": the optimal cost per priority level;
- "cautious", "brave", "never": atoms each true in all / some / no answer set (each atom alone, not as a
  combination: an atom in "never" must be in no expected output).
An output is written as facts: "a(1). b(2,3)." ("" for an empty output). Cover what the existing examples do not:
edge cases, and the constraints no example tests, if any (an input or output that a solution without that
constraint would get wrong). Include inputs that a plausible wrong solution gets wrong: one that checks a weaker or a stronger condition
than the text says, or that accepts too much (an input it must reject, an output it must not give).
An example meant to test one constraint must break that constraint only: if the input is rejected for another
reason too (it cannot satisfy some other rule), it tests nothing. Keep it small and change one thing from a
valid input.
Check each expectation by hand against the text of the problem: a wrong example is worse than none.

Answer with "thought" (each expectation worked out, briefly), "reason" (what the new examples cover) and
"examples" (2 to 4).
