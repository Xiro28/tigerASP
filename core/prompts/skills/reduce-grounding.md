---
description: when a run is too slow or grounds too much: how to find the rules that make the grounding and shrink them.
---
Shrinking the grounding, step by step:
1. Read the run (runs/encoding_K.json): per instance the seconds of grounding and solving, the ground rules by
   origin, and the rules of your encoding that make the most of them, with their lines. Start from the heaviest.
2. Count the ground rules of that rule: the product of the domains of its variables. Shrink the largest factor:
   - bind each variable to the smallest domain that holds its values (the positions of a bottle, not every number);
   - join on a shared argument instead of crossing two domains;
   - define once, in a predicate of its own, a value that several rules compute (an aggregate per element);
   - never carry a growing number (a counter, a running total) as an argument: count the atoms in one aggregate.
3. Measure again with time on the largest instance, and keep the change only when the ground rules fall.
