Rewriting a portion, step by step:
1. Read the portion: what it reads, what it defines, and what each of its rules means. The rest of the encoding needs
   the atoms of what it defines with the same predicates and arguments.
2. For each constraint of the portion, say which condition of problem.md it states, and compare the two: a constraint
   stronger than its condition, or a rule that derives less than the problem allows, forbids the right solutions.
3. Split the portion into smaller parts, each a few rules with a predicate of its own, each stating one condition of
   the problem.
4. Give the new helper predicates names that the rest of the encoding does not use.
5. Try it with clingo: the rest of the encoding (cat it) with your new rules in the place of the portion, on the
   instance where it had no answer set (it must have one now), with #show of your helpers to see each part, and then
   on every instance.
