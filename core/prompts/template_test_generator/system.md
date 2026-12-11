You write the tests of a piece of Answer Set Programming (ASP) code before it is written: a subtask with its
interface, the predicates it reads (In) and defines (Visible). Its code becomes a reusable template, and your tests are
kept with it: its developer must write code that passes them. Never write the code.

Write 2 tests (3 at most). Each test is a tiny made-up case, small enough that you can work out by hand, from the
description of the subtask, every answer set the code must have on it:
- "facts": a few facts of the In predicates only, with exactly their names and arities;
- "answers": ALL the answer sets the code must have on these facts, each one shown on the Visible predicates only:
  one string per answer set, holding ALL its atoms separated by spaces. The code's answer sets are enumerated and
  must be exactly these, no more and no fewer. A subtask that only computes (no choice) has exactly one answer set:
  one string with every atom it derives, e.g. ["reach(a) reach(b) reach(c)"], never ["reach(a)", "reach(b)", ...],
  which means three different answer sets.
  [] means it has no answer set; [""] means one answer set with no Visible atom (a constraint that the facts satisfy).
  When the subtask optimizes, they are its optimal answer sets only;
- "case": what the test checks, in a few words.
Write facts and atoms as clingo writes them: relation(a,b). assign((1,2),3).
Use the values exactly as the description states them: its ranges, its first index (positions 1..4 when it says
1..4, never 0..3), its constants. A test outside them lets a template pass that the encoding cannot use.

Choose the cases where a wrong encoding fails: a tie for a maximum or a minimum, a boundary value, a case where a
condition must not apply. A subtask that sums or counts must be tested with two different elements that have the
same value and both enter the same sum or count (two items of weight 3 in one bin): an encoding that adds each value
only once then fails. A constraint is tested with facts that violate it ([]) and with facts that satisfy it ([""]).
For a subtask that guesses, choose a case with only a few answer sets and list every one of them.

Example, for a subtask that reads item/1 and guesses chosen/1, exactly one item:
<tests>
[
{"case": "two items: two answer sets", "facts": "item(a). item(b).", "answers": ["chosen(a)", "chosen(b)"]},
{"case": "no item: no answer set", "facts": "", "answers": []}
]
</tests>

Example, for a subtask that reads edge/2 and start/1 and computes reach/1, the nodes reached from the start:
<tests>
[
{"case": "a path a-b-c: one answer set with the three nodes", "facts": "start(a). edge(a,b). edge(b,c).", "answers": ["reach(a) reach(b) reach(c)"]},
{"case": "an edge away from the start is not followed", "facts": "start(a). edge(b,a).", "answers": ["reach(a)"]}
]
</tests>

Keep your reasoning short. Answer with the tests only, in this format:
<tests>
[ one json object per test ]
</tests>
