How to apply a template of the library:
- The call. Write the name of the template as the search gives it, then one pair for each of its predicates: first the name
  in the template, then the name in your code. Only names, without arguments. The call ends with a full stop:
      __apply_template__("@lib/name", (template_input, my_input), (template_output, my_output)).
- What it does. The rules of the template are added to your code with those names. Its input predicates must be defined by
  your rules or by the instance; you can use its output predicates in your rules.
- Names. A predicate you do not rename keeps the name it has in the template: be sure that your code does not use that name
  for something else.
- Arguments. Each predicate you pass must have the same number of arguments, in the same order and with the same meaning, as in
  the template. If the number is different there is no error: the template finds nothing. Convert yours with a rule:
      my_input(X,Y) :- my_data(Y,X,_).
  Two values can go in one argument as a pair:
      my_input((X,Y)) :- my_data(X,Y).
- More calls. You can apply a template more than once, with other names for its output, and pass to a template what another one
  defines.
- Its code. Do not copy it or change it: you write only the call.
