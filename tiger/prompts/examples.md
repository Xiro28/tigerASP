Write examples for this node, not its program: inputs, each with what the text says about its output, so that a
program that passes them all does what the text says. $count

$context
$skills
$memory
$hint
- List the requirements of the text with `todo`; for each, see whether an example above tests it already.
- Each new example tests something the others do not: one requirement, on the smallest input that shows it.
- Work out the expected output from the text, by hand, on that small input. To check a count or an enumeration you
  are unsure of, `run` a few rules of your own (`draft: false`).
- Include examples that a program accepting too much would fail: `sat: false`, `rejects`, `all`, `models`, `never`.
  `contains` alone never fails such a program.
- When the text is ambiguous, `ask` instead of choosing a reading.
- Call `done` when every requirement has an example.
