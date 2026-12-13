You read a reasoning on an ASP encoding and write what it reached, in a JSON object: "conclusions", the decisions it
reached, concrete (predicates, rules, the fault and its fix); "avoid", what it found wrong or dropped on the way (syntax
clingo does not accept, unsafe or too large rules, ideas it rejected), as things to try to avoid, without stating a fix
for them; and "open",
what it had not settled or still doubted. Write only what the reasoning says: never add a decision of your own, and
never turn a doubt into a conclusion.
