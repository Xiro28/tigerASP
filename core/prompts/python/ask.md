Solve this problem with a Python program that searches with backtracking.

{problem}

{plan}Examples of the input, as facts:

{examples}

The program defines:

1. `solve(facts)`: one solution, or None when there is none. When the problem asks for the best solution, it returns a best one.
2. `CONDITIONS`: a dictionary, from the words of each condition of the problem to a function `check(facts, solution)`, which is True when the solution respects that condition, and that condition only. One entry for each condition: do not put two together. Each function looks only at `facts` and `solution`.

`facts` is a dictionary from the name of a predicate to the list of its tuples: `p(1,a). p(2,b).` is `{"p": [(1, "a"), (2, "b")]}`. A predicate the input does not have gives an empty list.
A solution is a list of tuples, the name of the predicate first: `q(1,2). r(a).` is `[("q", 1, 2), ("r", "a")]`. It has all the atoms of the output that problem.md asks for, and no other; `check` gets it as a set.
Numbers are integers, names are strings, a tuple inside an atom is a tuple.

Choose what to decide first, and leave a branch as soon as it breaks a condition: `solve` has {seconds} seconds for each example. Only these modules can be imported: {modules}. The program reads no file and prints nothing.

Answer with one Python code block.
