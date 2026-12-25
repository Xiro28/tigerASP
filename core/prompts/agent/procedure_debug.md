Finding why an encoding is wrong, step by step:
1. Take the smallest instance it gets wrong (the run's report says which) and what it must give
   (instances/<name>.expected).
2. UNSAT where it must have an answer set: {report_names}To test your rules on the right solution, run with clingo your encoding plus one constraint for each
   expected atom (:- not reach(c).): when it is UNSAT, a rule of yours forbids the right solution; remove your
   constraints one at a time to find which.
3. A wrong answer set: compare it with the expected one, atom by atom. An atom too many: which rule derives it, or
   which constraint should forbid it? An atom missing: which rule should derive it, and which atom of its body is
   false? Run clingo with #show of the predicates of that body to see them.
4. Too many answer sets: a condition of the problem is missing, or a choice is not bounded (1 { ... } 1).
5. What the report names is where the error shows, not always where it is: a right rule fails when what it reads is wrong.
   A change never drops or weakens a condition of the problem: after it, each condition of your plan still has its rule.
6. Try one change at a time on that instance: the one that makes it right shows the cause.
