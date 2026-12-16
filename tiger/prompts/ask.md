Something keeps this node from being solved, and a human should decide what to change. Write a short report for
them: they will read it, change the text or the examples (or answer with a hint), and run tiger again.

$context

Why tiger offers this now:
$reasons
$hint
- "blocker": what blocks the node. "example": an example you believe is wrong (its expectation cannot hold, by
  the text). "text": the text is ambiguous, contradicts an example, or leaves out something a solution needs.
  "interface": the input or output predicates cannot express what the text asks. "part": a part of the program
  keeps failing, though the text and the examples look right. "other".
- "question": what the human should decide or change, in one or two precise sentences: which example (its name),
  which sentence of the text, which predicate. Say what you would change, if you know.
- "evidence": what shows it, briefly: the input of the example and why its expectation cannot hold; the attempts
  that failed the same way, and how.
Point at the smallest thing: one example, one sentence, one subproblem. A question on a small subproblem (a few
lines of text, a few small examples) is answered at a glance; a question on a whole large problem is not.
