Changing a part of an encoding, step by step:
1. Read what was found wrong, then the rest of the encoding: which predicates it reads from the rules to change. Yours must
   still give them, with the same arguments and the same meaning.
2. Write only the rules that take the place of those to change, as few as you can. Never write again a rule of the rest.
3. Run them with the tool clingo on the instance that failed. With the name of an instance they are run together with the rest,
   in the place of the old ones; without one they run alone, with the facts you give.
4. When a run shows that what was found is not the cause, trust the run: write what makes the instances right.
