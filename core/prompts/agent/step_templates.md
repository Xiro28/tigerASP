Applying a template, step by step:
1. Read its interface: search_templates shows the predicates of a template of the library, as its code writes them.
2. One call for each application, ended by a full stop right after its closing parenthesis:
       __apply_template__("@lib/reachability", (link, edge), (start, origin), (reach, reached)).
   Each pair is (the template's predicate, your predicate). Rename every predicate it reads or defines; the others
   stay local to that application. A template can be applied more than once, with other names.
3. Each predicate you pass must have the template's arity and form: the template's code never changes. When yours
   differ (a pair (R,C) where you have R,C, a step T more), write the rules that adapt them as you write the call:
   before it, its in predicates in its form; after it, when needed, its visible predicates back in yours:
       given((R,C),V) :- clue(R,C,V).
       __apply_template__("@dumbo/Sudoku", (clue, given), (assign, cell)).
       assign(R,C,V) :- cell((R,C),V).
   An argument the template does not have goes into a tuple with one of its arguments (s1_in((T,X),Y) :- p(T,X,Y).).
4. Never write __template__, __doc__ or __end__: the framework writes them. Never copy a template's rules into the
   encoding: an error clingo finds in them comes from what your call passes them.
5. Run the encoding with clingo on an instance: a wrong call (no full stop, a template that does not exist, a
   predicate not renamed) shows at once.
