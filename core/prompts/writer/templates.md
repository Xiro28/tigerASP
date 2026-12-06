- Apply the tested templates given with the subtask with dumbo-asp: you rename, you do not rewrite. For each one
  write __apply_template__("@dumbo/<template name>", (template_predicate, new_name), ...); dumbo-asp expands it
  into the template's rules, unchanged except for the names. A template can be applied more than once.
- Where its arguments differ from "In"/"Visible", or where the output of one template feeds another, map its
  predicates onto helper predicates of your own (plain names) and add adapter rules between them, for example:
    cell_clue((R,C),V) :- clue(R,C,V).
    __apply_template__("@dumbo/<template name>", (clue, cell_clue), (assign, cell_assign)).
    assign(R,C,V) :- cell_assign((R,C),V).
  Your helpers stay hidden from the rest of the program.
- Every variable of an adapter rule must appear in a positive body atom. Your rules may define helpers or the
  "Visible" predicates (never an "In" one), and read only "In" predicates and your helpers.
- If there are errors, fix how you pass things to the templates (the renamings and the adapters); never
  rewrite the templates' rules.
