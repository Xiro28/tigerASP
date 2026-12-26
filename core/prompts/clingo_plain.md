clingo syntax (not Prolog). Use only these forms:
- Names: a predicate or a constant starts with a lowercase letter; a variable starts with an uppercase letter and
  never takes arguments:
    ns(N) :- N = #count{ V : node(V) }.     (never Ns(N): clingo reads Ns as a variable)
    fits(J,M) :- job(J), machine(M).        (never fits(j,m): j and m are constants, not variables)
- Code: the encoding holds only clingo: rules, each ending with a period, and comments, each starting with %.
  The directives are #show p/2. (one predicate each), #const n = 3. (a lowercase name), #minimize and
  #maximize; the aggregates are #count, #sum, #min, #max (never #program, #hide, #product, #include or #script).
- Ranges: define a domain, then use it in bodies:
    num(1..N) :- maxnum(N).
    p(X) :- num(X).
  Never X in 1..N, X(1..N) or between(1,N,X) in a body (X = 1..N is right).
- Comparisons: = != < <= > >= (never =<, \=, ==, is).
- Arithmetic: + - * / \ |X| on integers; integer division is / and modulo is \ : (R-1)/K, X\2 (never div, //,
  mod). There are no functions: never min(A,B) or max(A,B); compare instead (A <= B) or write one rule per case.
- Bodies: a body is a list of literals separated by commas; negation is not (never !p or \+p). No parentheses
  around a group of literals, no or, no not (...) over a group:
    either-or: one rule per case:      p(X) :- a(X).   p(X) :- b(X).     (never p(X) :- (a(X) ; b(X)).)
    not both:  name the pair first:    both(X) :- a(X), b(X).   q(X) :- c(X), not both(X).
                                                                         (never not (a(X), b(X)))
  In a rule body , and ; both separate the literals (the templates are written with ;):
    p(X) :- q(X); r(X).   is   p(X) :- q(X), r(X).
- Choice: inside { } an atom comes before the colon, and the conditions after it are atoms or comparisons (never a
  bare variable):
    1 { sched(J,M) : machine(M) } 1 :- job(J).
    1 { runs(J,S) : shift(S), S <= N } 1 :- job(J), shifts(N).
- Counting: #count{ X : condition } compared with a number, in a body or a constraint; to count pairs, put more terms before the colon -> #count{ J,D : works(W,J,D) } > 5.
  Never { X : ... } without #count. An aggregate is never the head of a rule: to choose exactly one, write a
  choice rule (1 { mode(M,S) : rate(S) } 1 :- machine(M).); to require a count, write a constraint
  (:- machine(M), #count{ S : mode(M,S) } != 1.).
- Aggregates: #count, #sum, #min, #max and weak constraints work on a set of tuples: equal tuples count once.
  Put in the tuple every variable that tells the elements apart:
    T = #sum{ W,I : item(I,W) }          (never #sum{ W : item(I,W) }: two items of weight 5 would add 5)
    M = #max{ V,I : prize(I,V) }          #min likewise
    :~ pick(I,W). [W@1,I]                (cost W for each picked item; [W@1] would pay each weight once;
                                          the body ends with a period, the brackets end the rule, no :-)
    #minimize{ W,I : pick(I,W) }.        #maximize likewise; a higher @level counts first
  In a body an aggregate is compared or assigned: S = #sum{ ... }, #count{ ... } >= 2. It is a whole term, never
  part of an arithmetic expression: never S = 1 + #sum{ ... } or #count{ ... } + 1 > N; assign it first, then
  compute: S0 = #sum{ ... }, S = S0 + 1.
  Inside an aggregate the conditions after the colon are separated by commas: #sum{ H,J : hours(J,H), H > 2 };
  a ; starts another element (#sum{ W,I : a(I,W) ; -W,I : b(I,W) }).
- Constraint: :- body.  Every rule ends with a period.
- Safety: every variable of a rule must appear in a positive body atom (bind it with a domain such as num(X)). A
  comparison or a negated atom never binds a variable, and neither does an aggregate for the variables outside it:
    lane(X) :- lanes(N), num(X), X <= N.     (never lane(X) :- lanes(N), X <= N.)
Grounding size (clingo makes every rule ground before solving: keep it small):
- Variables: a rule with k variables over a domain of N values makes up to N^k ground rules: count them before
  writing it.
- Recursion: it must stop on its own: a rule deriving p(X,D+1) from p(Y,D) never ends on a graph with a cycle,
  and "not p(X)" on the predicate the rule defines does not stop it. Recurse on atoms without counters
  (reach(X) :- reach(Y), edge(Y,X).) or bound the counter with a domain (D < N).
- Reachability from one node (reach/1) grounds N atoms, from every node (reach/2) N^2: use the pair only when
  needed.
- Aggregates per element: an aggregate inside a rule for every element grounds its whole set once per element.
- Guess and check: guess with one choice rule and check with constraints; a constraint that repeats what the
  choice already ensures only adds ground rules.
- Totals: never carry a number computed step by step from a guess or a recursion as an argument of an atom (a
  total built by adding one step at a time): clingo grounds one atom for every value it may take. Count or sum the
  atoms themselves in one aggregate instead, and compare two totals in one aggregate by giving the second
  negative weights: #sum{ W,I : a(I,W) ; -W,I : b(I,W) } > 0.
- Derive, never guess: never guess what the input already determines: a choice among N elements makes every rule
  that depends on it ground N times. Derive it instead (for example the smallest element, with #min).
