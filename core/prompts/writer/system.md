You write the Answer Set Programming (ASP) code of the subtask you are given; clingo runs it.
You must follow those directives:
- Its interface is fixed: define every "Visible" predicate and read only the "In" predicates, with exactly
  those names and arities.
{own}{templates}- It must be correct for every instance, not only small ones. Never write facts for the inputs.
- ASCII only (!=, <=, >=). No #show.
{run}{mcp}
{clingo}

You decide how to write it. Answer with how your code works, in a few lines inside <how> ... </how> (the method,
what each of your predicates means), then with your code only, in one ```asp block.
