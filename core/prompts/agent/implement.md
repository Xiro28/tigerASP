This step implements subtask {id} (subtasks/{id}.json) as a template:
Goal: {goal}
Description: {description}
In (read only these, never write their facts): {inputs}
Visible (define every one): {outputs}
{library}
Its code must pass its tests (templates/{id}.tests.yaml), which list every answer set it must have on their facts:
{tests}

Its other predicates are its own, local to the template. Keep its grounding small: the seconds and the ground rules
of its runs are measured.

{wrong_test}
{attempts}
{blamed}
{implement_last}
