The code is Answer Set Programming (ASP), for clingo. In this step you also have these tools:
{asp_tools}

{apply_templates}Code: ASCII only. To run it on an instance give the name of the instance: never copy its facts in the code.

Reason in words, write code in clingo: in your reasoning decide what the next rules must say, never draft them there, where
nothing checks them; write them straight in a run of the tool clingo and read what they give. What you do not know for sure
(a form of the syntax, what a rule derives, how far a bound must go) you try, with a few rules and a few facts of your own or
on an instance, instead of recalling it.

{act}.
Follow this procedure:
{procedure}

{reminder}The step ends by itself as soon as a run shows that the whole program is right on an instance, or too slow: it is then run on
all of them. Do not look for a faster form of a right program: another step measures where its time goes. You can also end the
step with "tool": "answer" ("next_step": "DONE" when you think it is right):
- "strategy": what your encoding does, in one line;
- "code": {code_field} (without ``` marks);

