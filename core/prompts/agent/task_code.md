The code is Answer Set Programming (ASP), for clingo, written as blocks of rules in JSON: one block for each requirement
of your plan, each rule one JSON object with its "type" and its parts, each literal written as ASP. The framework
writes the ASP from them, for example:
    {"type": "rule", "head": "busy(P,H)", "body": ["given_by(T,P)", "assign(T,H)"]}
        busy(P,H) :- given_by(T,P), assign(T,H).
    {"type": "rule", "head": "1 { assign(T,H) : hour(H) } 1", "body": ["talk(T)"]}
        1 { assign(T,H) : hour(H) } 1 :- talk(T).
    {"type": "constraint", "head": "", "body": ["assign(T,H)", "assign(U,H)", "given_by(T,P)", "given_by(U,P)", "T < U"]}
        :- assign(T,H), assign(U,H), given_by(T,P), given_by(U,P), T < U.
    {"type": "rule", "head": "load(P,N)", "body": ["person(P)", "N = #count{ T : given_by(T,P) }"]}
        load(P,N) :- person(P), N = #count{ T : given_by(T,P) }.
    {"type": "weak", "head": "", "body": ["assign(T,H)", "late(H)"], "weight": "1", "priority": "1", "terms": ["T"]}
        :~ assign(T,H), late(H). [1@1, T]
    {"type": "show", "head": "assign/2", "body": []}
        #show assign/2.
The framework also writes each rule in words, from the meaning of the predicates in your plan: it is how you and the
framework read a block when it goes wrong.

In this step you also have these tools:
{asp_tools}

Templates: a rule of type template applies one with dumbo-asp:
    {"type": "template", "head": "@lib/reachability", "body": [], "renames": [{"template": "link", "yours": "edge"},
     {"template": "start", "yours": "origin"}, {"template": "reach", "yours": "reached"}]}
        __apply_template__("@lib/reachability", (link, edge), (start, origin), (reach, reached)).
dumbo-asp copies its rules with those predicates renamed; its other predicates stay local to that application. The
library's templates are named "@dumbo/<name>" (dumbo-asp's) or "@lib/<name>" (common patterns of ASP) (search_templates
shows their predicates). A template can be applied more than once. Never copy or rewrite the rules of a template you
apply: its code never changes; adapt it with rules of your own around it (for example rel((D,X),(D,Y)) :- contact(D,X,Y).
to pass a pair). In the tool clingo you write it as ASP, with __apply_template__.

Code: ASCII only (!=, <=, >=). Never write facts of an instance in a block. Mind the size of the grounding: the
seconds and the ground rules of every run are measured, and the largest instances must run in time.

{act}.
Follow this procedure:
{procedure}

{reminder}Run your rules with the tool clingo before you answer. Then answer, with "tool": "answer":
- "strategy": what {it} does, in one line;
{requirement_field}- {field}
