This step writes the final encoding of the problem from the templates of the subtasks. templates/ holds each template (S1.lp),
its tests and their results, with the seconds and ground rules measured (S1.json). The templates there are, each with its
in and visible predicates as its code writes them:
{templates}
Apply only these: a subtask whose template could not be written has none. Choose which templates to apply: all of them,
or a part of them, adding rules or constraints of your own outside the templates. The code of a template never changes:
you adapt your input to it. Before each call write the rules that give the template its in predicates with their arity
and their form, from your predicates and those of the instance; after the call, when needed, the rules that bring its
visible predicates back to yours. An argument the template does not have (a step T) goes into a tuple with one of its
arguments, so that one call works for every step (when the template never relates two different values of it):
    s1_in((T,X),Y) :- p(T,X,Y).
    __apply_template__("tiger/S1", (in, s1_in), (out, s1_out)).
    q(T,X,Z) :- s1_out((T,X),Z).
Then write the rules that connect the templates to each other and every part no template covers. A template whose tests
fail may still help, or not: you decide.
{direct}
{attempts}
{last}
