Writing a block, step by step:
1. Read the requirement in your plan, its predicates (the inputs as the instances give them: never assume a fact the
   instance does not give), and what the blocks before it define.
2. Write the rules of this requirement only, each one JSON object:
   - a choice: a rule whose head chooses, with its bounds, over the values the input allows, and whose body says
     for which cases; when the solution is a sequence, its position is one more argument, bounded by the instance;
   - derived: rules of type rule that choose nothing: counts and sums with aggregates; what holds at a position of a
     sequence, from the position before; what is reachable, by recursion on atoms without counters;
   - a constraint: a rule of type constraint with the exact scope of its requirement, never stronger or weaker: its
     body is the case that is wrong;
   - optimize: rules of type weak, one cost for each case that counts;
   - show: one rule of type show for each output predicate.
   A predicate the block needs and the plan does not declare is a helper of the block: give it a name of its own.
3. Try the rules with clingo: blocks/program.lp (the blocks before) as path, your rules in ASP as code, on the smallest
   instance; then on the largest, and read its seconds and ground rules.
4. Answer all the rules of the block.
