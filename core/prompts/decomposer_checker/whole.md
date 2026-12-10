Above are your evaluations of each subtask, checked alone. Now check the whole decomposition of the problem.

Problem:

{problem}

The decomposition, as it was read:

{decomposition}

First reconsider each of your evaluations with the whole in view: an issue may be handled by another subtask (drop
it), or may be confirmed; a subtask you found right may still clash with the others. Then check what only the whole
shows:
- Coverage: every condition of the problem (each rule, the goal, the output format) is implemented by some subtask,
  once, with its exact scope.
- Independence: every subtask is neutral and stands alone; where two subtasks meet, the "visible" of one and the
  "in" of the other are renamed onto the same predicate, with the same form (arity, argument order and meaning).
- Wiring: every in is given by the instance, by the visible of a subtask or by an adapter, in the form the subtask
  reads; the adapters give what they mean; every output of the problem is given by a subtask or an adapter.
- Size: every subtask does one thing worth a tested template: split a subtask that does two independent things;
  merge pieces that mean nothing alone or are a single rule or constraint. Each subtask costs tests and an
  implementation, so do not split further than that.
- Reuse: two subtasks with the same pattern (the same goal but for the names) are written once, and the second one
  reuses it ({"reuse": "S1", "rename": ..., "adapters": ...}).

What clingo can do, to judge whether each subtask can be written well:
{clingo}

Decide only after this: if the decomposition is right, answer OK only. Otherwise answer with the whole corrected
decomposition, in the required format: every subtask, also those that do not change.
