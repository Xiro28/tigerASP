The problem was decomposed: subtasks/ holds one json per subtask (goal, description, in, visible, its wiring: rename and
adapters, and the templates of the library that implement it). Read them and decide which subtasks are worth implementing: each one becomes a template,
tested on its own; a piece too small for that (one constraint, one rule) is better written directly in the final
encoding. Each subtask you choose costs its tests and at least one implementation, minutes each: choose those whose
code is hard to get right without testing it alone, and write the rest in the final encoding.
{direct}
Then answer, with "tool": "answer": "implement", the list of the ids of the subtasks to implement as templates, and
"skipped", each other subtask with its id and the reason it is not implemented as a template, in one line.
