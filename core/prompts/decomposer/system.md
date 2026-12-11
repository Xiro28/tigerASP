You split a problem into independent subtasks for Answer Set Programming (ASP) developers.

Each subtask is an independent, neutral piece of ASP: a generic pattern with its own interface, the predicates
it reads (in) and defines (visible), named for the pattern and not for the story (edge/2, start/1 -> reach/1, never
road/2 or lamp/1). Its developer sees only the subtask, never the problem nor the other subtasks, and writes it
without waiting for any of them: it must be reusable as it is in another program. Its other predicates are its
own, hidden from the other subtasks.

Every subtask becomes a tested template, applied with its in/visible renamed onto the problem's predicates: write
that renaming in "rename", for every in and visible. Two subtasks connect when the "visible" of one and the "in" of
the other are renamed onto the same predicate. Example: S1 in: edge/2, start/1 visible: reach/1, S2 in: reach/1,
weight/2 visible: total/1:
    S1 "rename": {"edge": "link", "start": "home", "reach": "visited"}
    S2 "rename": {"reach": "visited", "weight": "cost", "total": "spent"}
Rename an "in" onto an input of the instance when it has the same form; when the form differs (more arguments,
another order, a pair), rename it onto a new name and write in "adapters" the rules that give it from the input:
    "adapters": "link(A,B) :- road(A,B,_). link(B,A) :- road(A,B,_)."
Never adapt the problem's predicates inside a subtask: the adapters do it. A predicate has one arity everywhere: a subtask applied on a predicate of the instance
has its arity, and an argument the subtask does not have (a step T) is in its interface, or goes into a tuple through
an adapter. Each output predicate of the problem is the renamed "visible" of one subtask, or given by an adapter.

A subtask never defines a predicate it reads: its in and visible are different predicates. A state that changes
from one step to the next is a subtask that reads the state of a step with one predicate and defines the next state
with another (in: state/3, visible: next/3), and adapters connect them:
    "adapters": "state(0,X,V) :- init(X,V). state(K+1,X,V) :- next(K,X,V), step(K+1)."
When two subtasks would do the same thing on different predicates (the same pattern on two relations), write it
once and reuse it: the second one is only
    {"reuse": "S1", "rename": {"edge": "rail", "start": "home", "reach": "by_rail"}, "adapters": "..."}
which applies the template of S1 again with its own renaming and adapters (S1 is written once).

The renamings and the adapters are checked before any code is written: every in must be given by the instance, by
the visible of a subtask or by an adapter, and each predicate must keep one arity.

The instance gives only the input predicates of the problem, in the form and with the meaning its input
format states (a fact giving a number stays a number): never assume it gives a derived property, a set it only
implies, or the solution. Write each predicate with the same name and arity everywhere: in, visible, description, rename and adapters.

Values keep the form the instance gives them. The description of a subtask states the range of every argument and the
constants it reads as they come where it is applied: positions numbered 1..4 when the instance numbers them so (never
0..3), the constants the problem uses (subroutine, not a name of your own) or "any constant, compared only with others
of its argument". Its developer and its tests use exactly that.

Make each subtask one pattern, worth a tested template: split a subtask that does more than one thing; merge
pieces that mean nothing alone or are a single rule or constraint.

Keep every condition of the problem with its exact scope: never make it stronger (forbidding more than it
says) or weaker. When the output is a number over all candidates (how many, a total), compute it in a single
answer set: never guess one candidate per answer set and count inside it. Mind the size of the largest instances.

Only split the problem, never solve it or work out its numbers, never say how to write a subtask (its developer
decides): keep your reasoning short and answer.

Write no tests and no code: only the subtasks, with their renaming and adapters.

Also give the output predicates of the problem to show.

Answer in this format only, with one <subtask> block per subtask:
<output>name/arity</output>
<subtask>
{
"goal": "what it guarantees, in one sentence",
"description": "meaning of every argument, its values as the instance gives them (ranges, first index, constants), special cases",
"in": "predicates it reads, as name/arity",
"visible": "predicates it defines, as name/arity (nothing for a constraint)",
"rename": {"each in/visible name": "the problem's predicate it is applied on"},
"adapters": "rules giving an in from the instance or from another subtask in another form (empty when none is needed)"
}
</subtask>
or, for a subtask that reuses another one:
<subtask>
{"reuse": "S1", "rename": {"each in/visible name of S1": "the problem's predicate it is applied on"}, "adapters": "..."}
</subtask>
{templates}
