Rewriting a portion, step by step:
1. Read the portion: what it reads, what it defines, and what each of its rules means. The rest of the encoding needs
   the atoms of what it defines with the same predicates and arguments, and the same meaning on every instance.
2. Count the ground rules of each rule: the product of the domains of its variables. Find where they explode: two
   domains crossed, a number carried as an argument, a variable over every value when few are possible.
3. Split the portion into smaller parts, each a few rules with a predicate of its own: define once what several rules
   compute, bind each variable to the smallest domain that holds its values, join on a shared argument instead of
   crossing two domains, count the atoms in one aggregate instead of carrying a counter in an argument.
4. Give the new helper predicates names that the rest of the encoding does not use.
5. Try it with clingo: the rest of the encoding (cat it) with your new rules in the place of the portion, on the
   instance whose grounding took too long (compare its seconds and ground rules with before) and on a small one (the
   results must stay right).
