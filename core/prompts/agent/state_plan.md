This is the step PLAN: write your plan of the code, in these sections, each under its own heading:
## Input
the predicates the input gives, the meaning of each argument and its values, as you read them;
## Output
the predicates the solution must show (or define), with their arguments;
## Choices
what the solution decides: for each, the choice over the values the input allows (for a sequence, its position is
one more argument, bounded by the input);
## Derived
what follows from the input and the choices without choosing: counts, what holds at each position, what is
reachable;
## Conditions
each rule of the problem as "it is wrong when ...", with its exact scope;
## Plan
the rules in the order you will write them, the templates you will apply (each with the renaming of its predicates
onto yours, and the rules that adapt its input and its output), and how you will check the code.
Templates of the library, tested: those your searches found and those closest to the problem (search_templates
finds others). A piece of the problem that one of them implements is applied, not written again; your own rules
connect it to the input and the output, and add what no template does.
{catalogue}{adapt}
You can still read or run what you need. Then answer, with "tool": "answer", "next_step": "PLAN" and "plan": the
sections. The plan is saved in {notes}, and every later step on this code starts from it.
