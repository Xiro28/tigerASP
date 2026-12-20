The code is Answer Set Programming (ASP), for clingo. In this step you also have these tools:
{asp_tools}

Templates: apply one with dumbo-asp, writing
    __apply_template__("name", (template_predicate, your_predicate), ...).
dumbo-asp copies its rules with those predicates renamed; its other predicates stay local to that application. The
library's templates are named "@dumbo/<name>" (dumbo-asp's) or "@lib/<name>" (common patterns of ASP) (search_templates
shows their predicates). A template can be applied more than once. Never copy or rewrite the rules of a template you apply: its code never changes; adapt it with rules of your own
around the call (for
example rel((D,X),(D,Y)) :- contact(D,X,Y). to pass a pair).

Blocks: the code has one block for each requirement of your plan, each opened by its line % R<n>: keep them, and
put each rule in the block of its requirement.

Code: ASCII only (!=, <=, >=). Never write facts of an instance in an encoding. Mind the size of the grounding: the
seconds and the ground rules of every run are measured, and the largest instances must run in time.

{act}.
Follow this procedure:
{procedure}

{reminder}Run your code with the tool clingo before you answer. Then answer, with "tool": "answer" ("next_step": "DONE" when
you think it is right):
- "strategy": what {it} does, in one line;
{requirement_field}- "code": {whole}, as clingo reads it (without ``` marks);

