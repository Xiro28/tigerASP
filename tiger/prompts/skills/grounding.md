---
description: "The program is too slow on an example (a timeout): make the ground program smaller, or the search easier."
push: timeout
---
# Grounding and search

A timeout has one of two causes.
- Grounding: before solving, clingo instantiates every rule for every combination of values of its variables. A
  rule with many variables that do not share a literal, or a choice over a large product, makes millions of
  ground rules.
- Search: the ground program is small, but the solver tries many guesses before a constraint rejects them.

The timeout says which: "grounding did not end" or "grounding ended in Ns, the search did not". With it comes a
grounding profile: the ground rules per head predicate, next to its atoms. `p/3 1.2M rules for 800 atoms` says
that the rules deriving `p` join values that do not depend on each other: each atom is derived a thousand times
over. Rewrite those rules first. Then find where:
`run` the draft on a smaller input (a smaller size, fewer items) and see how the time grows; run a part alone
(`draft: false`, the part in `rules`) to see which rules are slow.
- Grounding that never ends, even on a small input, is a recursion whose numbers grow: `d(Y,D+L) :- d(X,D),
  link(X,Y,L).` derives longer and longer distances around a cycle. Bound it (`D+L <= M`, M from the input), or
  compute the minimum another way: a template (`find_templates`), or a guess checked by constraints.

A smaller ground program:
- Guess only what is unknown, over the domain it really has: `{ at(I,S) : slot(S) } = 1 :- item(I).`, not a choice
  over every atom followed by constraints that throw most away.
- Compute a relation once and reuse it: `adj(X,Y)` in one rule, not the same arithmetic in every rule that needs
  neighbours.
- Every variable of a rule multiplies its instances unless a literal joins it to the others. A rule made of two
  unrelated parts is better split: a helper predicate for each part.
- Compare by counting, not by pairs: `:- slot(S), #count { I : at(I,S) } > 1.` grounds once per slot;
  `:- at(I,S), at(J,S), I < J.` grounds once per pair of items and slot.
- Bound every integer range by the input (`T = 0..H :- horizon(H)`), never by a large constant.

An easier search:
- Say a requirement in the guess when it can be said there: `{ ... } = 1` instead of a free choice and two
  constraints.
- Add a constraint that follows from the text and fails earlier: in a bijection, both "each item has one value" and
  "each value has one item".
- Break a symmetry only when the text leaves the choice free and no example counts the symmetric answer sets
  (`all` and `models` do).
