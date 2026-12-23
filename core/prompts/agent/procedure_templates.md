Applying a template, step by step:
1. For a part that many problems share (a path through a graph, one value for each element, a count within bounds),
   take a template: from those under your plan, or with search_templates for another part. Read its interface: the
   predicates it reads and defines, as its code writes them.
2. One call for each application, ended by a full stop right after its closing parenthesis:
       __apply_template__("@lib/reachability", (link, edge), (start, origin), (reach, reached)).
   Each pair is (the template's predicate, your predicate). Rename every predicate it reads or defines; the others
   stay local to that application. A template can be applied more than once, with other names, and
   different templates in the same encoding: pass one the predicate another defines.
3. Each predicate you pass must have the template's arity and form: the template's code never changes. When yours
   differ (a pair (D,X) where you have D,X, a step T more), write the rules that adapt them as you write the call:
   before it, its in predicates in its form; after it, when needed, its visible predicates back in yours:
       rel((D,X),(D,Y)) :- contact(D,X,Y).
       __apply_template__("@dumbo/transitive closure", (relation, rel), (closure, tc)).
       linked(D,X,Y) :- tc((D,X),(D,Y)).
   What you #show has the arguments of the problem's output format, never the pairs of a template: here linked/3, not tc/2.
   An argument the template does not have goes into a tuple with one of its arguments (s1_in((T,X),Y) :- p(T,X,Y).).
4. Never write __template__, __doc__ or __end__: the framework writes them. Never copy a template's rules into the
   encoding: an error clingo finds in them comes from what your call passes them.
5. Run the encoding with clingo on an instance: a wrong call (no full stop, a template that does not exist, a
   predicate not renamed) shows at once.
