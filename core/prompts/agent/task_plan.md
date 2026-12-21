This is the step PLAN: write your plan as a spec of the code, in plain words.
- "predicates": every predicate the code will have: the inputs, with the names and arguments the instances give them;
the output, as the problem asks for it; and those the code needs in between (aux). For each, the kind of object of
each argument, its role, what one of its atoms says (naming each argument by its kind, in order: "the Talk is
given by the Person"), and the requirements that define it.
- "requirements": the problem split into atomic requirements, R1, R2, ..., each one thing only:
  a choice: what the solution decides, over the values the input allows (for a sequence, its position is one more
  argument, bounded by the input);
  derived: what follows from the input and the choices without choosing: counts, what holds at each position, what is
  reachable;
  a constraint: one rule of the problem, "it is wrong when ...", with its exact scope;
  optimize: what the problem asks to minimize or maximize;
  show: the output printed.
  Each comes after the requirements it reads from: the code is written as one block for each requirement, in this
  order.
- "notes": how the solution is represented and bounded, and how the code will be checked.
Here you reason and write in plain words, as a person explains the problem: what the input says, what the solution
chooses, what follows from it, what is forbidden. Do not write code, not even in your reasoning (say each rule in words),
and do not work out the solution; the code is written after the plan, one block for each requirement.
A requirement that many problems share may already be done by a tested piece of code of the library: you can search it
with this tool, and when one does a requirement whole, give its name in that requirement's "piece" (the code that uses
it is written in the step BLOCK):
{pieces}
You can still read what you need. Then answer, with "tool": "answer", "next_step": "PLAN" and the fields of the spec.
The framework checks the spec (the names, the roles, which requirement defines what) and tells you what to fix. The plan
is saved in {notes}, and every later step on this code starts from it.
