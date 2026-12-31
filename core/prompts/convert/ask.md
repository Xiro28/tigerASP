Below is the statement of a problem. The input and the output it describes are plain text made of numbers and words.

The problem will be solved with Answer Set Programming (clingo), so its input and its output are needed as ASP facts. Do not solve the problem and do not write any ASP rule: only design the predicates, and write the conversions.

- The input facts must keep all the information of an instance that is needed to solve the problem, in a form that is convenient for an ASP encoding.
- The output atoms must describe a solution completely. An answer set is a set: its atoms have no order.
- The arguments are integers or lowercase constants.

=== STATEMENT ===
{statement}
=== END OF THE STATEMENT ===
{example}
Answer with three parts, under these headings:

## Input predicates
One line for each predicate, written as - `name(Arg1,Arg2)`: what it means. For rows, columns and positions, say whether the first one is 0 or 1.

## Output predicates
The same, for the atoms of a solution.

## Conversions
One Python code block with exactly these three functions (standard library only: re, itertools, collections, math; no files, no printing):

def facts(text: str) -> str: from the text of an instance to its ASP facts, each ended by a period.
def atoms(output: str, text: str) -> list[str]: from an output as the statement describes it, and its instance, to the output atoms, without periods.
def answer(atoms: list[str], text: str) -> str: from the output atoms, in any order, and the instance, to the output as the statement describes it.
