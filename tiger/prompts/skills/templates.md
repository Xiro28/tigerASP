---
description: "Applying templates: mapping predicates, putting data in the shape a template takes, reading its output back, applying one several times; writing your own in the program, for logic needed twice."
---
# Templates

- A template does one step; your rules do the rest around it (the data shaped before the call, the output read
  back and constrained after it). It need not match a whole part: a guess, a closure, a count, a domain are each
  a template applied with a few rules of yours.
- Read the documentation first (`template`): the predicates it reads (defined by you), those it defines (mapped to
  your names), and what each argument means.
- Map every predicate you give or read: `(its_name, your_name)`. An unmapped predicate keeps the template's name:
  two calls of the same template then share it, and clash.
- Change the shape with a rule before the call, and read the output back with a rule after it:

      value((R,C),V) :- given(R,C,V).
      __apply_template__("NAME", (cell, value), (assign, chosen)).
      out(R,C,V) :- chosen((R,C),V).

- Tuples fill one argument: a cell `(R,C)`, an edge `(X,Y)`.
- One template for many cases (a connectivity check per colour): put the case into the terms,
  `link((K,X),(K,Y)) :- edge(K,X,Y).`, or apply it once per case, each with its own mapping.
- Applying a template twice: map what it defines to different names in each call.
- Check what it does with your mapping: `run` the call alone (`draft: false`, the call in `rules`) on a few facts.
- Every input of a template must be defined, even when empty; its own helpers are local and never clash.

## Your own template, in the program

Logic that the program needs twice (rows and columns, two days, two layers) and that is a few easy rules is
written once, as a template of the program, and applied once per use. When it is hard to get right (a transition,
a path, a recursive count), make it a subproblem instead (`decompose`): it is tested alone,
on small examples of its own, and applied twice the same way. Say it on one generic thing (a day, a group) in predicates of its own; derive
each use's data in that shape and map it. A timetable whose every day obeys the same rules:

    __template__("one day").
        __busy(T,H) :- lesson(C,T,H).
        :- lesson(C1,T,H), lesson(C2,T,H), C1 < C2.               % a teacher in two classes at once
        :- class(C), #count { H : lesson(C,T,H) } > 4.             % at most 4 lessons a class
        :- teacher(T), #count { H : __busy(T,H) } > 5.             % at most 5 hours a teacher
    __end__.

    monday(C,T,H) :- teach(C,T,1,H).
    tuesday(C,T,H) :- teach(C,T,2,H).
    __apply_template__("one day", (lesson, monday)).
    __apply_template__("one day", (lesson, tuesday)).

- Predicates whose name starts with `__` are the template's own: each application gets fresh ones, so two
  applications never clash. The others are its interface: mapped at a call, or read as they are (here `class/1`
  and `teacher/1`, the same for both days).
- A template that declares its interface (`__input__(lesson, 3, "...")`, `__output__(...)`) shares only what it
  declares: every other predicate in it is its own, as in a subproblem, whatever its name. One that declares
  nothing (as above) shares every predicate not starting with `__`.
- Two views of the same data (pairs read either way): say it once on generic predicates, and map one view as it
  is and the other with its arguments swapped (`swapped(B,A) :- pair(A,B).`).
- Write the template before its first use, and decide it before the first draft: a block, then a copy of it with
  other names, is the same logic twice.
- Test it as any part: `run` one application on a few facts (`show` what it defines).
