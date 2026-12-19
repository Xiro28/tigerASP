---
description: "Finding why the draft does not give what an example expects: running parts, showing helpers, naming the constraints that fail."
push: stuck
---
# Debugging

- Look before changing: `run` the draft on the failing example, with `show` on the predicates in question.
- An expected atom is missing: show the body predicates of the rule that should derive it, and find the one that
  is missing. An atom no rule derives is never true.
- No answer set where one is expected: add the expected answer as rules of the moment (`:- not out(1,2).` for each
  of its atoms), and turn the constraints into atoms (`bad(row,R) :- ...` in place of `:- ...`): `run` with
  `show: bad` names the constraint that rejects it.
- Assertions that keep the answer set: a rule with head `__debug__("text", term, ...)` says that something
  unexpected holds (`__debug__("node ", N, " has no colour") :- node(N), not colored(N,_).`). `check` and `run` show its
  message with each example, also when there is no answer set (then from the rules without the constraints), so
  a wrong helper shows itself where a constraint would only reject. Keep the useful ones in the program: they cost
  nothing in the output. dumbo-asp's debugging templates are ready ones:
  `@dumbo/debug expected some instances (arity 1)` (one per arity), `@dumbo/debug relation is a function`,
  `@dumbo/debug values in domain`.
- A message `tiger: NAME reads its P from Q, which has no atom on this input`: the template call is fed nothing
  there (Q derived under another name or shape, or not at all).
- Too many answer sets: two that differ show a freedom that no constraint removes.
- An unexpected atom: the rule that derives it applies; show its body.
- The same failure after several edits: the cause is elsewhere. List the requirements of the text and the rule
  for each; one is missing or says something else.
