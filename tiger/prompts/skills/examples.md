---
description: "Writing examples: what each expectation tests, and an input on which only one constraint rejects an answer set."
push: untested
---
# Examples

- Keep examples small and basic: one thing each, on the smallest input that shows it (2 or 3 items), its
  expected output read at a glance. A wrong example costs more than a missing one; tiger leaves out one of more
  than 15 input facts, or of more than 4 answer sets. Large inputs are the human's.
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
- A quick check of the program itself can also sit in solution.lp, as a dumbo-asp test block: facts, then what
  to expect (`__expect__(sat)` or `(unsat)`, `__expect_model__(...)`, `__expect_models__(N)` or `(MIN, MAX)`,
  `__expect_answer_set__(...)`, `__expect_no_answer_set__(...)`, `__expect_true__(...)`, `__expect_false__(...)`,
  `__expect_possible__(...)`, `__expect_cost__(...)`, `__expect_horizon__(N)` for an incremental program: its
  first answer set at N steps; `__timeout__(SECONDS)` to give it more time, `__project__(p, ...)` to compare
  only those predicates, `__const__(name, value)` for a `#const`, `__max_steps__(N)` for the largest horizon), between
  `__test__("name").` and `__end_test__.`. `check` runs it with the program's rules, as `test NAME`; it is never
  part of the program clingo runs on an input. The examples stay the human's contract: a test block adds to them.
