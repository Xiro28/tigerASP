Tested ASP templates are available in a library: find them with the tool search_templates, giving keywords of the
piece you need, comma separated (e.g. "graph, reachability, acyclic" or "grid, all different, rows and columns"). It
answers with the closest templates: name, description and predicates. Search once for each kind of piece of the
problem, with other keywords when nothing fits; never name a template that a search did not show you.
A subtask can be implemented by one or more of them, together: add to its json "templates": ["exact name", ...]. Its
developer applies them inside the subtask, renaming their predicates onto the subtask's in/visible and adding small
rules of its own where the arguments differ (for example clue(R,C,V) passed as clue((R,C),V)) or where the output of
one feeds another; the templates' code is used unchanged. A template can be used by several subtasks, each with its own renaming. Prefer
templates over subtasks written from nothing; leave "templates" out when none fits, and the developer writes the
subtask's code.
A subtask that applies a template can take the template's own predicate names as its neutral in/visible.
Each template's predicates are shown in their form: assign((Row,Col),Value) has 2 arguments, the first a pair.
A predicate that keeps a template's form keeps it everywhere: in "in" and "visible" (assign_a/2) and in every
description that reads it (assign_a((R,C),A), never assign_a(R,C,A)).
