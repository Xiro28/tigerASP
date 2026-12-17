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
- Too many answer sets: two that differ show a freedom that no constraint removes.
- An unexpected atom: the rule that derives it applies; show its body.
- The same failure after several edits: the cause is elsewhere. List the requirements of the text and the rule
  for each; one is missing or says something else.
