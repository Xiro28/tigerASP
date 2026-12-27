---
description: No answer set, a rejected expected answer, a wrong answer accepted, or the same failure again and again. How to find the rule that is wrong instead of guessing.
push: stuck
---
# Debugging

Do not rewrite the program: find the one rule that is wrong. Work on the smallest example that fails, or on a smaller
input of your own, with `run` and `show` on the predicates in question.

## No answer set, or an expected answer is rejected

Read the result first: it names the constraints that reject the expected answer set, or what the rules force instead.
When that is not enough, turn constraints into atoms that say what they reject, with the expected answer as facts:

```asp
exam(a;b;c). slot(1..3). attends(x,a). attends(x,b). attends(y,c).
at(a,1). at(b,2). at(c,2).
bad(same_student,P,E,F) :- attends(P,E), attends(P,F), at(E,S), at(F,S).
bad(gap,P,E,F) :- attends(P,E), attends(P,F), E < F, at(E,S), at(F,T), |S-T| < 1.
% => has bad(same_student,x,a,a) bad(same_student,x,b,b) bad(same_student,y,c,c)
```

The first rule compares an exam with itself: `E < F` is missing. The second never fires here. An atom `bad` on an
answer that is right names the wrong constraint, with the values that made it fire.

1. `run` with the expected answer added as constraints (`:- not at(a,1).` and so on) on that input. No answer set: a
   constraint or a definition rejects it. An answer set: the answer is found, and the expectation differs elsewhere
   (its cost, the number of answer sets, another output predicate).
2. Take away half of the constraints; does it have an answer set now? Go on in the half that matters.
3. Look at the definitions the constraint reads: often the constraint is right and an atom it reads is missing.

## A wrong answer is accepted

Take the sentence of the text that it breaks. Is there a constraint for it? If so, `run` with that wrong answer and
`show` the predicates of the constraint's body one at a time: the one with no atom is the reason it does not fire.

## Usual causes

| What you see | Look for |
|---|---|
| "atom does not occur in any rule head" | another name or arity: `p((R,C),V)` is `p/2`, `p(R,C,V)` is `p/3` |
| a constraint never fires | a predicate in it is empty; `"red"` (a string) against `red` (a constant) |
| "unsafe variables" | a variable only in `not ...`, in a comparison, or in the head: bind it with a positive atom |
| a total too small | `#sum { W : ... }` counts equal weights once: `#sum { W,X : ... }` |
| no answer set as soon as a pair is compared | `X != Y` or `X < Y` missing: the rule fires on X with itself |
| pairs reported twice, or a cost doubled | `X != Y` where `X < Y` is meant, or edges in both directions |
| nothing at the border, or at time 0 | `R+1` out of the grid, a rule for `T-1` with no rule for the first step |
| no answer set with division or remainders | `/` drops the remainder: `5/2` is 2; `(0-1) \ 3` is -1 |
| a template that seems to do nothing | an input that is empty, or its arguments in another order than the documentation names |

## The same failure after two or three changes

Stop editing. Say in one sentence what each constraint requires and compare it with the text. Then test the part alone
(`run` it alone (`draft: false`), on facts that stand for the other parts), or move it into a template of the program
with a test of two or three facts: the part that fails its own small test is the wrong one.
