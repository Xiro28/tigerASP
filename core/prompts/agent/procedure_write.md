Writing an encoding, step by step:
1. Input and output: the predicates of the spec of your plan, with the names and arguments it gives them. Use the
   inputs as the instances give them; never assume a fact an instance does not give.
2. Write the requirements of the spec in their order, each with the rules below for its kind.
3. Choices: what the solution decides. Each one is a choice rule over the values the input allows:
       1 { out(X,V) : option(V) } 1 :- item(X).
   When the solution is a sequence (of moves, actions, positions), its position is one more argument of the choice,
   bounded by the instance.
4. Derived: what follows from the input and the choices, with rules that choose nothing: counts and sums with
   aggregates; what is true at a position of a sequence, from the position before (and what does not change stays
   as it was); what is reachable, by recursion on atoms without counters.
5. Conditions: one constraint for each rule of the problem, with its exact scope, never stronger or weaker. Write
   each one as "it is wrong when ...": :- body.
6. Optimum: when the problem asks for the least or the most, one #minimize or #maximize over the atoms that count.
7. Show: #show only the output predicates.
8. Check: run it with clingo on the smallest instance and compare with what it must give; then run it
   on the largest and read its seconds and ground rules.
