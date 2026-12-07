This step has two parts, in this conversation. First the analysis: do not write the code yet. Read what you need (ls,
cat, grep), run clingo on an instance or on the facts of a test to see them, and call think when something needs
thought. Then answer with your analysis, in these sections, each under its own heading:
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
the rules in the order you will write them, the templates you will apply, and how you will check the code.
Your analysis is saved in {notes}; the next message asks for the code.
