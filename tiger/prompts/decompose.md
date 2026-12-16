Decide whether this node should be split into subproblems, and if so, split it. Each subproblem becomes a node of
its own (a subfolder), solved and tested alone, and becomes a template that this node applies.

$context
$templates
$hint
Good subproblems. Each one is a task of its own, solved before this node, so each should be a part that can be
stated, encoded and tested alone, with a clear interface:
- A structure computed from the input (the pairs of items that may go together, what each element reaches), or a
  check on a guess (every capacity is respected, no two choices conflict).
- A general problem inside this one: state it in its own terms (its own predicate names, as general as it
  naturally is, not tied to this node's), so that its template can be applied more than once, each time mapping
  its predicates to this node's. Two colourings of the same graph that differ on every node are one colouring
  (one subproblem, applied twice) plus a constraint between them.
- The same logic for different predicates (rows and columns, through a transposition): one subproblem, applied
  twice.
- When the node is stuck (see "Stuck"), the parts of the current program (what may be chosen, each check, each
  derived structure), each with 3 to 6 small examples you can check at a glance (one with no answer set, at
  least, if the part can reject): the part that fails its own examples is the wrong one.
If a template in the list above already does a part, apply it in this node's code instead of making a subproblem. A
part that the parent or another subproblem already does (see the context) is not split off again. Split the node
evenly: no subproblem may be the node itself under another name, or almost all of it (a part that keeps the guess
and most of the checks is not a split). A subproblem may itself be split when its turn comes: keep each one to a
single concern. Keep its examples small enough to check at a glance: if a subproblem gets stuck, a human reads
them. If the node really is one concern that a short program states, answer with no subproblems and say why in
"reason".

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
- "name": lowercase letters, digits and _ (`candidates`, `capacity_check`), without any prefix: the template is
  then "$prefix/NAME". "input" and "output": predicate signatures name/arity (`task/3`), never atoms with
  variables (`task(T,D,W)`).
- Usually 2 or 3. Input predicates of a subproblem are given to it as facts; its outputs are what it computes. A
  subproblem may only accept or reject its input (no output predicates): a check.
- If a template in the list above already does a part, apply it in the code instead of making a subproblem.
- Existing subproblems are kept: do not repeat them; add only what is missing (the code may apply them).
- "description": the subproblem's text. A condition taken from this node's text is quoted, word for word, not
  retold ("every guest who had a seat keeps one" is not "the seated guests stay the same"). A predicate of
  the subproblem that is one of this node's (by a pair in the code, or by the same name) gets this node's format:
  tiger adds this node's lines on it to the subproblem's text, and its examples give it in that format. When the
  subproblem is better stated on another shape, give it a predicate of its own in that shape, derive it here and
  share it by a pair: with a count `size(N)` here and a subproblem on `node/1`, this node's code has
  `item(I) :- size(N), I = 0..N-1.` and `__apply_template__("$prefix/NAME", (node, item))`.

Examples of each subproblem (3 to 6, small, in the subproblem's own predicates): "input" is its input facts,
"expect" what its answer sets must be:
- "sat": false when there must be no answer set (the input violates the check), true when there must be one;
- "contains": outputs that must be answer sets; "rejects": outputs that must not be;
- "models": how many answer sets (distinct on the output predicates); "all": the outputs of all the answer sets, one
  string per answer set ("a(1). b(2)." is one answer set; "a(1).", "b(2)." are two);
- "optimum": the optimal cost per priority level;
- "cautious", "brave", "never": atoms each true in all / some / no answer set (each atom alone, not as a
  combination: an atom in "never" must be in no expected output).
An output is written as facts: "a(1). b(2,3)." ("" for an empty output). Include at least one expectation that a
wrong solution accepting too much would fail (sat: false, rejects, models, all, cautious, never or optimum).
Include inputs that a plausible wrong solution gets wrong: one that checks a weaker or a stronger condition
than the text says, or that accepts too much (an input it must reject, an output it must not give).
Check each expectation by hand: a wrong example is worse than none.

Answer with "thought" (a short plan: the parts, how they connect, and where each requirement of the text goes:
every one must be in a subproblem or in this node's code), "reason" (why this split, or why none:
what is reused or general), "subproblems" (none to decline),
and "code": the whole program of this node, applying the templates of the subproblems and adding the rules that
connect them. When declining, "code" may be the direct program of this node (it is recorded as an attempt), or "".
Do not run the examples by hand at length: the program is tested on them. It becomes this node's solution, tested on its examples once the subproblems
are solved.
