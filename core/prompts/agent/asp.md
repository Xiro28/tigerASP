Templates: apply one with dumbo-asp, writing
    __apply_template__("name", (template_predicate, your_predicate), ...).
dumbo-asp copies its rules with those predicates renamed; its other predicates stay local to that application. The
library's templates are named "@dumbo/<name>" (dumbo-asp's) or "@lib/<name>" (common patterns of ASP) (search_templates
shows their predicates); the templates of the subtasks
are "tiger/S1", "tiger/S2", ... (their "in" and "visible" are the predicates to rename). A template can be applied more
than once. Never copy or rewrite the rules of a template you apply: its code never changes; adapt it with rules of your own
around the call (for
example cell((R,C),V) :- given(R,C,V). to pass a pair).

Code: ASCII only (!=, <=, >=). Never write facts of an instance in an encoding. Mind the size of the grounding: the
seconds and the ground rules of every run are measured, and the largest instances must run in time.
