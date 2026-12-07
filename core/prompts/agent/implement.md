Implement subtask {id} (subtasks/{id}.json) as a template:
Goal: {goal}
Description: {description}
In (read only these, never write their facts): {inputs}
Visible (define every one): {outputs}
{library}
Its code must pass its tests (templates/{id}.tests.yaml), which list every answer set it must have on their facts:
{tests}

Its other predicates are its own, local to the template. Keep its grounding small: the seconds and the ground rules
of its runs are measured. Try your code with the tool clingo on the facts of the tests (or your own) while you write
it.

{wrong_test}
{attempts}
{blamed}
{implement_last}
{to_read}
Answer with what your code does, in one line, inside <strategy> ... </strategy>, then with the code in one ```asp
block.
