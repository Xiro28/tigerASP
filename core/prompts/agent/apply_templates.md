Templates: apply one with dumbo-asp, writing
    __apply_template__("name", (template_predicate, your_predicate), ...).
dumbo-asp copies its rules with those predicates renamed; its other predicates stay local to that application. The
library's templates are named "@dumbo/<name>" (dumbo-asp's) or "@lib/<name>" (common patterns of ASP) (search_templates
shows their predicates). A template can be applied more than once. Never copy or rewrite the rules of a template you apply: its code never changes; adapt it with rules of your own
around the call (for
example rel((D,X),(D,Y)) :- contact(D,X,Y). to pass a pair).

