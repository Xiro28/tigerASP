Write examples for this node, not its program: inputs, each with what the text says about its output, so that a
program that passes them all does what the text says. $count

$context
$skills
$memory
$hint
- List the requirements of the text with `todo`; for each, see whether an example above tests it already.
- Keep them simple: each new example checks one basic thing the others do not (one requirement), on the
  smallest input that shows it (2 or 3 items, a grid of 2x2 or 3x3), whose expected output you can read at a
  glance. A wrong example costs more than a missing one: it sends every later draft the wrong way. tiger leaves
  out an example of more than 15 input facts, or of more than 4 answer sets.
- Never work out an expected output in your head: write a scratch encoding of the requirement, the text said as
  directly as you can (brute force is fine), and `run` it alone (`draft: false`, the rules in `rules`) on that
  small input. Its answer sets, checked against the text, are the expectation (`all`, `models`, `rejects`, ...).
- Include examples that a program accepting too much would fail: `sat: false`, `rejects`, `all`, `models`, `never`.
- Include the edge cases: for each input predicate, an input where it has no facts while the others have some.
  `contains` alone never fails such a program.
- When the text is ambiguous, `ask` instead of choosing a reading.
- Call `done` when every requirement has an example.
