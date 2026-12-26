Finding why the grounding or the solving is too slow, step by step:
1. Start from the heaviest rules of the report: their ground rules are the product of the domains of their variables.
2. Find what makes that product large, and what would make it smaller:
   - each variable bound to the smallest domain that holds its values (the hours of one shift, not every number);
   - a join on a shared argument instead of two domains crossed;
   - a value that several rules compute defined once, in a predicate of its own (an aggregate per element);
   - no growing number (a counter, a running total) as an argument: the atoms counted in one aggregate.
{heavy_template}3. When the grounding is small and the solving is slow, look for what leaves the search free:
   - different choices that lead to the same result: an order that changes nothing, two choices in a row that one alone can
     replace, an idle choice that can be anywhere. Forbid all of them but one, only when the problem accepts any solution and
     at least one is always left;
   - a condition checked only at the end, that could reject a wrong choice earlier;
   - a #minimize or #maximize the problem does not ask for: take it out. It does not guide the search to a solution: it makes clingo
     prove that no other solution is better. Never add one to make the solving faster.
4. Check with clingo on the instance that is too slow: propose a change only when the ground rules or the seconds fall with it.
