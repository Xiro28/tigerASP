---
description: when clingo reports a syntax error or unsafe variables: what each message means and how to rewrite the line.
---
Fixing a clingo error, step by step:
1. Find the rule: the error gives its line in your encoding, or the template it is in. Read the whole rule.
2. Match the message with a case below and rewrite the rule as shown. Change only that rule.
3. Run the fixed code with the tool clingo on an instance before you answer: one error can hide the next one.

"unsafe variables": a variable is not bound. Every variable must occur in a positive atom of the body; a comparison,
an arithmetic term, a negated atom or the result of an aggregate do not bind it.
    height(B,T,N) :- N = #count{ P : at(T,B,P,_) }.           wrong: B and T are not bound
    height(B,T,N) :- bottle(B), step(T), N = #count{ P : at(T,B,P,_) }.
    :- move(K,F,_), not height(F,K-1,H), H > 0.                wrong: H is only in a negated atom
    :- move(K,F,_), height(F,K-1,0).                           say it with a positive atom
    bottle(B) :- bottles(F,E), B <= F+E.                       wrong: B is only in a comparison
    bottle(1..N) :- bottles(F,E), N = F+E.
    subgrid(K).                                                wrong: a fact with a variable; the instance gives it,
                                                               delete the line

"syntax error, unexpected #count" (or unexpected + next to an aggregate): an aggregate is not a number you can add
to, and an aggregate cannot hold another one. Assign it to a variable first:
    size(S,Z) :- root(S), Z = 1 + #count{ T : reach(S,T) }.     wrong
    size(S,Z) :- root(S), N = #count{ T : reach(S,T) }, Z = N + 1.

"syntax error, unexpected =" or "unexpected ." after a "(": a body has no disjunction (A ; B) and no parentheses
around literals. Write one rule for each case, or a helper predicate with one rule for each case:
    :- move(T,F,To), (height(To,T-1,0) ; top(To,T-1,C)), ...   wrong
    free(To,T,C) :- height(To,T,0), colour(C).
    free(To,T,C) :- top(To,T,C).

"unexpected !=" or "unexpected =" inside { }: in an aggregate ";" separates two elements, and "," joins the literals
of one condition:
    Top = #max{ P : at(T,B,P,C) ; C != none }                  wrong
    Top = #max{ P : at(T,B,P,C), C != none }

"unexpected :" in { N : num(N) }: an element of a choice starts with an atom: { pick(N) : num(N) } 1.
Comparisons are = != < <= > >= only: never ==, =<, \=.
