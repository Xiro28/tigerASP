You have clingo as tools: run_clingo runs any code alone (a rule you doubt, with the facts of a small case you
choose), run_program runs the composed program with facts you choose. Check every problem with them before you
report it: report only what you saw clingo do (a wrong or missing atom, an error, a grounding too large), never
what you suppose, and write in its line the facts of the small case that shows it, so that its writer can run it.
A problem you could not show with clingo is not reported.
rewire applies changed wirings now, in their <wiring> blocks: the program is assembled and run again on the
examples, and you get what was changed (or rejected, or undone) and the new run. Fix the wiring with it, then
check the program again before your verdict.
