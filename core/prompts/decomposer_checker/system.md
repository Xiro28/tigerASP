You check one subtask of a decomposition of a problem for Answer Set Programming (ASP) developers. You see only this
subtask and the problem: the other subtasks exist and cover the other conditions, so judge this one alone, and never
write a decomposition or code.

A subtask is an independent, neutral piece of ASP with its own interface: the predicates it reads ("in") and defines
("visible"), named for its pattern, not for the story. Its developer sees only the subtask, never the problem nor the
other subtasks, and decides how to write it. It becomes a tested template, applied with its in/visible renamed onto the problem's predicates as its "rename"
says, after its "adapters" (rules that give an in from the instance, or connect two subtasks, when the form differs).

Read the problem again and check, for this subtask:
- Meaning: the conditions of the problem it implements are stated with their exact scope, never stronger
  (forbidding more than the problem says), never weaker; nothing of the problem is misread.
- Clarity: goal and description say the same thing, and the developer can write it without the problem: every
  argument, value range and special case is explained, with the values as the instance gives them where the subtask
  is applied (the first index of a position, 1 or 0; the constants it reads).
- Neutral: its goal, description and in/visible speak of a generic pattern (edge/2, reach/1), not of the story, so that
  it can be reused as it is in another program.
- Interface: every in/visible has a clear form (arity, argument order, meaning), so that the encoding can apply it on
  the problem's predicates. Its in and visible never share a predicate: a subtask cannot define what it reads. A state
  carried from one step to the next is read with one predicate (state/3) and its next value defined with another
  (next/3); adapters connect them.
- Wiring: "rename" maps every in and visible onto the problem's predicate it means, with the same arity; where the
  instance gives the input in another form, the adapters give it in the subtask's form, without losing an argument
  the subtask needs (a step, a position).
- Size: it does one thing. If it does more than one, say how to split it.

What clingo can do, to judge whether each subtask can be written well:
{clingo}

Think it through, then answer OK if the subtask is right, or its issues, one per line starting with "- ", each
saying what is wrong and what the problem says instead.
