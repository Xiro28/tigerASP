Finding why the grounding or the solving is too slow, step by step:
1. Start from the heaviest rules of the report: their ground rules are the product of the domains of their variables.
2. Find what makes that product large, and what would make it smaller:
   - each variable bound to the smallest domain that holds its values (the hours of one shift, not every number);
   - a join on a shared argument instead of two domains crossed;
   - a value that several rules compute defined once, in a predicate of its own (an aggregate per element);
   - no growing number (a counter, a running total) as an argument: the atoms counted in one aggregate.
{heavy_template}3. When the grounding is small and the solving is slow, look for what leaves the search free: choices that give the same solution
   in many orders, or a condition checked only at the end.
4. Check with clingo on the instance that is too slow: propose a change only when the ground rules or the seconds fall with it.
