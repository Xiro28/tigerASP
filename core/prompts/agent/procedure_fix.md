Fixing a clingo error, step by step:
1. Find the rule: it is under the error, or the error names the template it is in. Read the whole rule.
2. A line "why:" under the error says what is wrong and how to write it: do that, in every rule with the same mistake.
   Without one, match the message with a case below and rewrite the rule as shown. Change nothing else.
3. Run the fixed code with the tool clingo on an instance before you answer: one error can hide the next one.

"unsafe variables": a variable is not bound. Every variable must occur in a positive atom of the body; a comparison,
an arithmetic term, a negated atom or the result of an aggregate do not bind it.
    load(M,H,N) :- N = #count{ J : sched(J,M,H) }.             wrong: M and H are not bound
    load(M,H,N) :- machine(M), hour(H), N = #count{ J : sched(J,M,H) }.
    :- sched(J,M,H), not load(M,H,L), L > 2.                   wrong: L is only in a negated atom
    :- sched(J,M,H), load(M,H,L), L > 2.                       say it with a positive atom
    shift(S) :- shifts(N), S <= N.                             wrong: S is only in a comparison
    shift(1..N) :- shifts(N).
    deadline(D).                                               wrong: a fact with a variable; the instance gives it,
                                                               delete the line

"syntax error, unexpected #count" (or unexpected + next to an aggregate): an aggregate is not a number you can add
to, and an aggregate cannot hold another one. Assign it to a variable first:
    busy(W,B) :- worker(W), B = 1 + #count{ J : job_of(W,J) }.  wrong
    busy(W,B) :- worker(W), N = #count{ J : job_of(W,J) }, B = N + 1.

"syntax error, unexpected =" or "unexpected ." after a "(": a body has no disjunction (A ; B) and no parentheses
around literals. Write one rule for each case, or a helper predicate with one rule for each case:
    :- sched(J,M,H), (maintenance(M,H) ; reserved(M,H)), ...   wrong
    blocked(M,H) :- maintenance(M,H).
    blocked(M,H) :- reserved(M,H).

"unexpected !=" or "unexpected =" inside { }: in an aggregate ";" separates two elements, and "," joins the literals
of one condition:
    Last = #max{ H : sched(J,M,H) ; J != idle }                wrong
    Last = #max{ H : sched(J,M,H), J != idle }

"unexpected :" in { N : num(N) }: an element of a choice starts with an atom: { pick(N) : num(N) } 1.
Comparisons are = != < <= > >= only: never ==, =<, \=.
