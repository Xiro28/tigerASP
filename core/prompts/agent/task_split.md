This is the step SPLIT: split this requirement into smaller ones, in plain words, each simple enough to be written and
checked alone, which together ask exactly what it asks.
- "requirements": the smaller requirements, which take its place: R3.1, R3.2, ... for R3, each one thing only, of the
  kinds of your plan (choice, derived, constraint, optimize, show), each after those it reads from. A good split
  names an intermediate fact: what holds in between (derived, in a predicate of its own), then the rule that uses it.
- "predicates": only the new predicates they need, aux, with the kind of each argument, what one of their atoms says
  (naming each argument by its kind) and the requirements that define them; [] when they need none.
The predicates the requirement defined are defined by the smaller requirements that name them.
Here you reason and write in plain words: do not write code; the rules are written in the step BLOCK. A tested piece of
code of the library may already do one of the smaller requirements: you can search it with this tool, and give its name
in that requirement's "piece":
{pieces}
Then answer, with "tool": "answer", "next_step": "SPLIT" and the fields above. The framework checks the spec the split
makes and tells you what to fix; then the plan in {notes} has the smaller requirements in its place.
