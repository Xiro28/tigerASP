---
description: "Applying templates: mapping predicates, putting data in the shape a template takes, reading its output back, applying one several times."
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
