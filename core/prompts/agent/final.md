This step writes the final encoding of the problem from the templates of the subtasks. templates/ holds each template (S1.lp),
its tests and their results, with the seconds and ground rules measured (S1.json). The decomposition wired the
subtasks before any code: each one's in and visible are renamed onto the problem's predicates, and its adapters give
its in predicates from the instance or from another subtask. The framework puts this wiring at the head of every final
encoding, checked and fixed: never write it again, nor define again what it defines (an encoding that does is refused),
nor call these templates again for the same subtask:
{wiring}
The subtasks without a template whose tests pass, whose rules you write, on the predicates of the wiring:
{missing}
{unwired}
Write the rest of the encoding: the rules of these subtasks, and #show of the output predicates. Read the predicates
the wiring defines with the arity it gives them. A template whose tests fail is not in the wiring: you may read its
code in templates/ and use what is right in it.
{direct}
{attempts}
{last}
