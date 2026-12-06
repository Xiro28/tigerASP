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
- Independence: every subtask is neutral and stands alone; it connects to the others only by renaming: the "visible"
  of one and the "in" of another renamed onto the same predicate (same arity, argument order and meaning). Every
  other "in" is renamed onto an input of the instance (or given by an adapter from one); the instance inputs listed
  above are only predicates the input format gives; every output of the problem is the renamed "visible" of exactly
  one subtask.
- Size: reduce the subtasks further where you can, both ways: split a subtask that does more than one thing into
  smaller ones; merge pieces that mean nothing alone.
- Reuse: two subtasks with the same pattern (the same goal but for the names) are written once: the second one
  becomes {"reuse": "S1", "rename": ..., "adapters": ...}, the template of the first applied with its own renaming.

What clingo can do, to judge whether each subtask can be written well:
{clingo}

Decide only after this: if the decomposition is right, answer OK only. Otherwise answer with the whole corrected
decomposition, in the required format: every subtask, also those that do not change.
