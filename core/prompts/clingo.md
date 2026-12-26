How to read clingo (it is not Prolog). An answer set is a set of atoms: an atom in it is true, any other is not true.
A program says which atoms can be chosen, which follow, and what is wrong; each answer set is one solution. Under each
rule here is what it says; your own rules are put in words in the same way, so that you can compare them with your plan.

What each form says:
- A fact, and a rule: the head is true when the whole body is (a comma is "and").
    edge(1,2).
        edge(1,2) is true.
    busy(M) :- sched(J,M), long(J).
        For every M: busy(M) is true when there is J such that sched(J,M) is true and long(J) is true.
  Two rules with the same head are "or": it is true when one of the bodies is. An atom no rule makes true is not true.
- A range: every integer between two values. Define a domain with it, then use the domain in bodies.
    num(1..N) :- maxnum(N).
        For every N: num(1..N) is true when maxnum(N) is true.
- not, and _ (any value):
    free(M) :- machine(M), not busy(M).
        For every M: free(M) is true when machine(M) is true and busy(M) is not true.
    idle(M) :- machine(M), not sched(_,M).
        For every M: idle(M) is true when machine(M) is true and no sched(_,M) is true.
- A choice: the solution decides. The bounds say how many for each case of the body, never how many in all.
    1 { sched(J,M) : machine(M) } 1 :- job(J).
        For every J such that job(J) is true: choose exactly 1 of the atoms sched(J,M) where M is any value such that machine(M) is true.
    { open(M) : machine(M) } 3.
        Choose at most 3 of the atoms open(M) where M is any value such that machine(M) is true.
    { open(M) } :- machine(M).
        For every M such that machine(M) is true: choose any number of the atoms open(M).
- A constraint: its body must not be true in an answer set; it forbids, and makes nothing true.
    :- closed(M).
        It is wrong when there is M such that closed(M) is true.
    :- sched(J,M), sched(K,M), J < K, long(J), long(K).
        It is wrong when there are J, M, K such that sched(J,M) is true, sched(K,M) is true, J < K, long(J) is true and long(K) is true.
    :- job(J), not done(J).
        It is wrong when there is J such that job(J) is true and done(J) is not true.
- An aggregate: a number computed on a set of tuples, so equal tuples count once. A variable that is also outside the
  aggregate is fixed there; the others take every value.
    load(M,N) :- machine(M), N = #count{ J : sched(J,M) }.
        For every M, N: load(M,N) is true when machine(M) is true and N is the number of distinct J such that sched(J,M) is true.
    :- machine(M), #count{ J : sched(J,M) } > 5.
        It is wrong when there is M such that machine(M) is true and the number of distinct J such that sched(J,M) is true is more than 5.
    total(T) :- T = #sum{ W,J : weight(J,W) }.
        For every T: total(T) is true when T is the sum of W over the distinct (W,J) such that weight(J,W) is true.
    total(T) :- T = #sum{ W : weight(J,W) }.
        For every T: total(T) is true when T is the sum of W over the distinct W such that for some J, weight(J,W) is true.
  The last one is a mistake: two jobs of weight 5 add 5, not 10. Put in the tuple every variable that tells the
  elements apart.
    last(H) :- H = #max{ E : ends(J,E) }.
        For every H: last(H) is true when H is the largest E such that for some J, ends(J,E) is true.
- A condition: an atom for every value of another.
    ready(M) :- machine(M), checked(M,P) : part(P).
        For every M: ready(M) is true when machine(M) is true and (checked(M,P) is true for every P such that part(P) is true).
- The best answer: a higher level counts first.
    #minimize{ C,M : open(M), cost(M,C) }.
        The best answer has the smallest sum of C over the distinct (C,M) such that (open(M) is true and cost(M,C) is true).
    :~ late(J), weight(J,W). [W@2,J]
        The best answer has the smallest sum of W over the distinct (W,J) such that (late(J) is true and weight(J,W) is true), at level 2.
- What is shown, and a constant:
    #show sched/2.
        The answer shows the atoms of sched/2.
    #const n = 3.
        n stands for 3.

How to write it:
- Names: a predicate or a constant starts with a lowercase letter, a variable with an uppercase one, and a variable
  never takes arguments (never Ns(N)). fits(j,m) has two constants, fits(J,M) two variables.
- Every rule ends with a period, every comment starts with %. The directives are #show, #const, #minimize and
  #maximize; the aggregates #count, #sum, #min, #max (never #program, #hide, #product, #include or #script).
- Comparisons: = != < <= > >= (never =<, \=, ==, is). Never X in 1..N, X(1..N) or between(1,N,X).
- Arithmetic on integers: + - * / \ |X|; / is the integer division, \ the modulo (never div, //, mod). There are no
  functions: never min(A,B); compare (A <= B), or write one rule per case.
- A body is a list of literals: negation is not (never !p or \+p), and there are no parentheses around a group of
  literals, no or, no not (...) over a group:
    either-or: one rule per case:      p(X) :- a(X).   p(X) :- b(X).     (never p(X) :- (a(X) ; b(X)).)
    not both:  name the pair first:    both(X) :- a(X), b(X).   q(X) :- c(X), not both(X).
  In a rule body , and ; both separate the literals (the templates are written with ;).
- In a choice an atom comes before the colon, never a bare variable: { pick(N) : num(N) } 1. Its bounds are single
  numbers, one on each side: { ... } 1 is none or one (never { ... } 0..1: every value of the range is a bound, all at
  once, so none can be chosen).
- An aggregate is never the head of a rule: to choose a number of atoms write a choice, to require one a constraint. Never
  { X : ... } without #count in front of it. It is a whole term, compared or assigned, never part of an operation:
  never S = 1 + #sum{ ... }, but S0 = #sum{ ... }, S = S0 + 1. After its colon a comma is "and", a ; starts another element:
  #sum{ W,I : a(I,W) ; -W,I : b(I,W) }.
- Safety: every variable of a rule is in a positive atom of its body. A comparison, a negated atom or the inside of an
  aggregate does not bind it:
    lane(X) :- lanes(N), num(X), X <= N.     (never lane(X) :- lanes(N), X <= N.)

How to program with it:
- Guess and check: one choice rule for what the solution decides, rules for what follows from it, one constraint for
  each thing that is wrong. A constraint that repeats what the choice already ensures only adds ground rules.
- Derive, never guess: what the input already determines is a rule, not a choice (the smallest element, with #min).
- clingo makes every rule ground before solving, one copy for each value of its variables: a rule with k variables over
  N values makes up to N^k. Count them before writing it: this is what makes a program slow.
- Recursion must stop on its own: a rule deriving p(X,D+1) from p(Y,D) never ends on a graph with a cycle, and "not
  p(X)" on the predicate it defines does not stop it. Recurse on atoms without counters (reach(X) :- reach(Y),
  edge(Y,X).), or bound the counter with a domain (D < N).
- Reachability from one node (reach/1) grounds N atoms, from every node (reach/2) N^2: use the pair only when needed.
- An aggregate inside a rule for every element grounds its whole set once per element.
- Totals: never carry a number computed step by step from a guess or a recursion as an argument of an atom: clingo
  grounds one atom for every value it may take. Count or sum the atoms themselves in one aggregate, and compare two
  totals in one aggregate, the second with negative weights: #sum{ W,I : a(I,W) ; -W,I : b(I,W) } > 0.
