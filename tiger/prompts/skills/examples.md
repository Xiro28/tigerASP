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
- The expectation comes from the text, never from what the draft outputs, and never from atoms listed in your
  head: write a scratch encoding (the text said as directly as you can, brute force is fine), `run` it alone
  (`draft: false`) on a small input, and check its answer sets against the text.
- Counting is where expectations go wrong: give `models` or `all` from the scratch encoding's run, on an input
  small enough that its answer sets can be read one by one. On a larger input say what you are sure of: `sat`, a
  whole output that `contains` or `rejects`, an atom the text forces (`cautious`) or forbids (`never`).
- The edge cases: for each input predicate, an input where it has no facts while the others have some (orders
  and no trucks, trucks and no orders). A rule written for the usual case often accepts these, because nothing
  is derived there for a constraint to reject.
- An output is facts, `"a(1). b(2)."`, on the output predicates only.
- A constraint that no input can break follows from the others: no example is needed; say so and call done.
