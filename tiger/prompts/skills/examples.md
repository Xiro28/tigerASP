---
description: "Writing examples: what each expectation tests, and an input on which only one constraint rejects an answer set."
push: untested
---
# Examples

- An example tests a constraint only when its expectation fails without it. `contains` never does (a program
  with fewer constraints has more answer sets, including those); `sat: false`, `rejects`, `all`, `models`,
  `never` and `cautious` do.
- For a constraint no example tests: find the smallest input where some candidate answer set breaks only that
  requirement of the text, then say it, with `rejects` (that answer set) or `all` / `models` (the exact answer sets).
- The expectation comes from the text, worked out by hand on a small input, never from what the draft outputs.
- Counting is where expectations go wrong: give `models` only for an input whose answer sets you can list
  by hand, and then prefer `all` with the list. On a larger input say what you are sure of: `sat`, a whole
  output that `contains` or `rejects`, an atom the text forces (`cautious`) or forbids (`never`).
- An output is facts, `"a(1). b(2)."`, on the output predicates only.
- A constraint that no input can break follows from the others: no example is needed; say so and call done.
