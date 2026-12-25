Writing an encoding, step by step:
Build it in pieces, each run with clingo before the next: first the input and the choices (3), then what follows from them (4),
then the conditions (5), a few at a time. When a piece gives what you did not mean, you know which one it is.
1. Input: list the predicates the instance gives, the meaning of each argument and its values (read an instance).
   Use them as they are; never assume a fact the instance does not give.
2. Output: list the predicates the solution must show, with their arguments, as the problem names them.
3. Choices: what the solution decides. Each one is a choice rule over the values the input allows:
       1 { out(X,V) : option(V) } 1 :- item(X).
   When the solution is a sequence (of moves, actions, positions), its position is one more argument of the choice,
   bounded by the instance.
4. Derived: what follows from the input and the choices, with rules that choose nothing: counts and sums with
   aggregates; what is true at a position of a sequence, from the position before (and what does not change stays
   as it was); what is reachable, by recursion on atoms without counters.
5. Conditions: one constraint for each rule of the problem, with its exact scope, never stronger or weaker. Write
   each one as "it is wrong when ...": :- body.
6. Optimum: only when the problem asks for the least or the most, one #minimize or #maximize over the atoms that count.
   Otherwise none: any answer set that meets the conditions is a solution, and proving the best one costs much more time.
7. Show: #show only the output predicates.
8. Check: run it with clingo on the smallest instance and compare with what it must give; then run it
   on the largest and read its seconds and ground rules.
