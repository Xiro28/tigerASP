This node is stuck: its program keeps failing, and changing the whole program did not find what is wrong. Split
the current program into its parts, each becoming a subproblem with its own examples: tested alone, the part that
fails its own examples is the wrong one.

$context
$templates
$hint
How to split. Take the rules of the current solution as they are: do not fix anything now. Group them into parts,
each one concern: what may be chosen (the guess), a structure derived from the input, a check. Each part becomes a
subproblem:
- "code": its rules, copied from the current solution. You may rename predicates to the part's own names (its
  interface), consistently; change nothing else.
- "input" and "output": the predicates it reads from the rest of the program, and those it defines that the rest
  reads (name/arity, like `task/3`). A part with no output is a check.
- "description": what the part must do, by the text of this node (quote its conditions word for word), not by what
  its rules do now: its examples test that.
- "examples": 3 to 6 small ones in its own predicates, with what the part must give by the text. Include one that a
  plausible mistake of the part would get wrong (an input it must reject, an output it must not give). Check each
  expectation by hand: a wrong example sends the search to the wrong part.
- "name": lowercase letters, digits and _, without any prefix: the template is "$prefix/NAME".

"code" of this node: the rest of the current program, with each part replaced by its application,
`__apply_template__("$prefix/NAME", (P, Q), ...)` (P the part's predicate, Q this node's). tiger checks that the
split behaves exactly as the current program on this node's examples: the same ones pass and fail. Keep every rule:
each one is either in a part or in this node's code.

Usually 2 or 3 parts. If the program is one concern that cannot be split, answer with no subproblems and say why in
"reason".

Answer with "thought" (briefly: the parts, and which rules go where), "reason" (why these parts), "subproblems" and
"code".
