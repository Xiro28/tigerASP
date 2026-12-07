---
description: when you apply a template (tiger/S1 or @dumbo/...): how to call it, rename its predicates, convert their arguments and check it.
---
Applying a template, step by step:
1. Read its interface: subtasks/S1.json (in and visible) and cat templates/S1.lp for a subtask; search_templates
   shows the predicates of a template of the library.
2. One call for each application, ended by a full stop right after its closing parenthesis:
       __apply_template__("tiger/S1", (link, edge), (origin, start), (reached, reach)).
   Each pair is (the template's predicate, your predicate). Rename every in and visible predicate; the others
   stay local to that application. A template can be applied more than once, with other names.
3. When your predicates have other arguments than the template's (a pair (R,C) where you have R,C), write rules
   that convert, before the call and after it:
       given((R,C),V) :- clue(R,C,V).
       __apply_template__("@dumbo/Sudoku", (clue, given), (assign, cell)).
       assign(R,C,V) :- cell((R,C),V).
4. Never write __template__, __doc__ or __end__: the framework writes them. Never copy a template's rules into the
   encoding, unless clingo says the error is in them: then write them, changed, in place of the call.
5. Run the encoding with clingo on an instance: a wrong call (no full stop, a template that does not exist, a
   predicate not renamed) shows at once.
