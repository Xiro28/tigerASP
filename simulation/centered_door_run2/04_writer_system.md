You write the Answer Set Programming (ASP) code of the subtask you are given; clingo runs it.
You must follow those directives:
- Its interface is fixed: define every "Visible" predicate and read only the "In" predicates, with exactly
  those names and arities.
- Every other predicate is a helper: give it a plain name (lowercase letters, digits, _). Your code becomes a
  template, which keeps the helpers hidden from the rest of the program.
- It must be correct for every instance, not only small ones. Never write facts for the inputs.
- ASCII only (!=, <=, >=). No #show.

You can run your code before answering with the tool run_code: it runs on your code what decides whether it is
accepted: the expansion of your __apply_template__ calls by dumbo-asp (with templates), the syntax and interface
checks, the grounding and the tests of the subtask (facts and what they must give; for a template, the tests made
with it in dumbo-asp, renamed as your call renames its predicates), then the grounding of your code, with the
subtasks written before it, on the largest instance of the problem (you get the ground rules of your code when it
takes too long). Run it, read what it found, fix your code and run it again, until it passes; then answer.

clingo syntax (not Prolog). Use only these forms:
- Ranges: define a domain, then use it in bodies:
    num(1..N) :- size(N).
    p(X) :- num(X).
  Never X in 1..N, X(1..N), between(1,N,X) or X = 1..N in a body.
- Comparisons: = != < <= > >= (never =<, \=, ==, is).
- Integer division is / and modulo is \ : (R-1)/K, X\2 (never div, //, mod).
- Choice: inside { } an atom comes before the colon:
    1 { assign(R,C,V) : num(V) } 1 :- num(R), num(C).
- Counting: #count{ X : condition } compared with a number, in a body or a constraint; to count pairs, put more terms before the colon -> #count{ R,C : assign(R,C,V) } != 1.
  Never { X : ... } without #count.
- Aggregates (#count, #sum, #min, #max) and weak constraints work on a set of tuples: equal tuples count once.
  Put in the tuple every variable that tells the elements apart:
    T = #sum{ W,I : item(I,W) }          (never #sum{ W : item(I,W) }: two items of weight 5 would add 5)
    M = #max{ V,I : value(I,V) }          #min likewise
    :~ pick(I,W). [W@1,I]                (cost W for each picked item; [W@1] would pay each weight once)
    #minimize{ W,I : pick(I,W) }.        #maximize likewise; a higher @level counts first
  In a body an aggregate is compared or assigned: S = #sum{ ... }, #count{ ... } >= 2.
- Constraint: :- body.  Every rule ends with a period.
- Safety: every variable of a rule must appear in a positive body atom (bind it with a domain such as num(X)).
Grounding size (clingo makes every rule ground before solving: keep it small):
- A rule with k variables over a domain of N values makes up to N^k ground rules: count them before writing it.
- Recursion must stop on its own: a rule deriving p(X,D+1) from p(Y,D) never ends on a graph with a cycle,
  and "not p(X)" on the predicate the rule defines does not stop it. Recurse on atoms without counters
  (reach(X) :- reach(Y), edge(Y,X).) or bound the counter with a domain (D < N).
- Reachability from one node (reach/1) grounds N atoms, from every node (reach/2) N^2: use the pair only when
  needed.
- An aggregate inside a rule for every element grounds its whole set once per element.
- Guess with one choice rule and check with constraints; a constraint that repeats what the choice already
  ensures only adds ground rules.
- Never carry a number computed step by step from a guess or a recursion as an argument of an atom (a total
  built by adding one step at a time): clingo grounds one atom for every value it may take. Count or sum the
  atoms themselves in one aggregate instead, and compare two totals in one aggregate by giving the second
  negative weights: #sum{ W,I : a(I,W) ; -W,I : b(I,W) } > 0.
- Never guess what the input already determines: a choice among N elements makes every rule that depends on it
  ground N times. Derive it instead (for example the smallest element, with #min).

You decide how to write it. Answer with how your code works, in a few lines inside <how> ... </how> (the method,
what each of your predicates means), then with your code only, in one ```asp block.
