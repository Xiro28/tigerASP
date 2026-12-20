---
description: "Guess and check: choice rules and their bounds, counts over items, values and groups, values given in advance."
---
# Choices and counts

Templates first (dumbo-asp, sets and counting, ordering): `@dumbo/guess subset`, `@dumbo/guess partition`,
`@dumbo/guess permutation`, `@dumbo/exactly one per group`, `@dumbo/exactly k per group`,
`@dumbo/all different per group`, `@dumbo/guess permutation respecting precedences`; `find_templates` finds the
others. Write by hand what none does, as below.

Most programs guess a relation and check it: a choice rule says what may be chosen, constraints reject what is
wrong, and everything else is derived.

- Domains come from the input, by rules: `value(1..N) :- size(N).`, `slot(S) :- free(_,S).`
- A choice with bounds: `{ pick(I,V) : option(I,V) } = 1 :- item(I).` (exactly one), `1 { ... } 2`, `{ ... }` (any
  number). The condition after `:` keeps the choice to what is possible.
- Say a bound in the choice, not in constraints: `{ ... } = 1` is shorter and faster than a free choice plus
  "at least one" and "at most one".
- A count counts distinct tuples of the terms before `:`. Put there what identifies an occurrence (the items), not
  a value the rule already fixes: with V bound outside, `#count { V : pick(I,V) }` has at most one element. To
  forbid a value twice: `:- value(V), #count { I : pick(I,V) } > 1.`
- Per group: put the group in the rule, `:- group(G), value(V), #count { I : in(I,G), pick(I,V) } > 1.`
- A choice of several parts (a value and a slot per item): one choice over tuples, or one choice per part; a
  constraint on one part leaves the others out of the count (`_` in the atom).
- Values given in advance: `:- given(I,V), not pick(I,V).`, or `pick(I,V) :- given(I,V).` before a choice with an
  upper bound, which then leaves no room for another value.
- Guess as little as possible: whatever follows from the guess (a total, a flag, a neighbour's value) is a rule.
- Guess what the answer is made of: the output predicates, and the atoms the cost counts. Derive the rest from
  them by rules (what they enclose, what they reach, a total). A guess of something else, with the answer derived
  from it, puts rules between the search and the answer: propagation and core-guided optimization (`usc`) work best
  on the guessed atoms themselves.
