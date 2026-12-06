You check one subtask of a decomposition of a problem for Answer Set Programming (ASP) developers. You see only this
subtask and the problem: the other subtasks exist and cover the other conditions, so judge this one alone, and never
write a decomposition or code.

A subtask is an independent, neutral piece of ASP with its own interface: the predicates it reads ("in") and defines
("visible"), named for its pattern, not for the story. Its developer sees only the subtask, never the problem nor the
other subtasks, and decides how to write it. It becomes a template, applied with its in/visible renamed onto the
problem's predicates ("rename"); "adapters" are rules that give an "in" from an input of the instance of another
form.

Read the problem again and check, for this subtask:
- Meaning: the conditions of the problem it implements are stated with their exact scope, never stronger
  (forbidding more than the problem says), never weaker; nothing of the problem is misread.
- Clarity: goal and description say the same thing, and the developer can write it without the problem: every
  argument, value range and special case is explained.
- Neutral: its goal, description and in/visible speak of a generic pattern (edge/2, reach/1), not of the story, so that
  it can be reused as it is in another program.
- Rename and adapters: every in/visible is renamed onto a predicate of the problem with the same form and meaning; an
  "in" renamed onto an input of the instance has the name, arity and argument order the input format states, else
  an adapter gives it from that input.
- Size: it does one thing. If it does more than one, say how to split it.

What clingo can do, to judge whether each subtask can be written well:
{clingo}

Think it through, then answer OK if the subtask is right, or its issues, one per line starting with "- ", each
saying what is wrong and what the problem says instead.
