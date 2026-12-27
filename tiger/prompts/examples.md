Write examples for this node with `add_examples`, and nothing else: no program is asked. Then `done`. $count

- One example for each requirement of the text that no example tests yet, on the smallest input where only that
  requirement decides (two or three items); then the edge cases: an input with nothing in it, a bound met exactly, an
  input with no solution.
- Work out what is expected from the text. A scratch encoding helps to be sure: `run` it alone (`draft: false`).
- `contains`, `rejects` and `all` take whole outputs; `brave`, `cautious` and `never` take single atoms.
- A wrong example costs more than a missing one: leave out what the text does not decide, or `ask`.

$context
$memory
$skills
$hint
