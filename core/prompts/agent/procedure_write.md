Writing an encoding, step by step:
1. Read the spec of your plan: its predicates (the inputs as the instances give them: never assume a fact the instance
   does not give) and its requirements.
2. Write one block for each requirement, in the order of the spec, each opened by a comment line with its id and text:
       % R3: <its text>
   followed by the rules of that requirement only. A requirement with a piece of the library is the application of
   that template, with the rules that adapt its predicates, in the same block.
3. A choice: a choice rule over the values the input allows:
       1 { out(X,V) : option(V) } 1 :- item(X).
   When the solution is a sequence (of moves, actions, positions), its position is one more argument of the choice,
   bounded by the instance.
4. Derived: rules that choose nothing: counts and sums with aggregates; what is true at a position of a sequence, from
   the position before (and what does not change stays as it was); what is reachable, by recursion on atoms without
   counters.
5. A constraint: one constraint with the exact scope of its requirement, never stronger or weaker, written as "it is
   wrong when ...": :- body.
6. Optimize: one #minimize or #maximize over the atoms that count.
7. Show: #show only the output predicates.
8. Check: run it with clingo on the smallest instance and compare with what it must give; then run it
   on the largest and read its seconds and ground rules.
