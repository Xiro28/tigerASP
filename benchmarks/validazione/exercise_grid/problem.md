# Exercise Grid

We have `S` exercises and `S` students.
We want to assign half of the exercises to every student, assigning different sets of exercises to different students.
To equally assign exercises, we also want that every exercise is assigned to half of the students, where any two exercises should not be assigned to exactly the same set of students.

Moreover, the exercises and students are ordered. To guarantee a fair mix, any three consecutive exercises should neither be all assigned nor all unassigned to the same student. Similarly, every exercise must be assigned to some and unassigned to another among three consecutive students.

Unfortunately, some of the exercises are already assigned to some students, and we also know that we cannot assign specific exercises to some students.
Can you help us for this assignment?

An instance of the problem is essentially a grid with some cells filled in with 0s and 1s.
A cell `(I,J)` is associated with `1` if the exercise `J` is assigned to the student `I`; it is associated with `0` if the exercise `J` is not assigned to the student `I`.
Your task is to complete the grid.

The rules on the completed grid, precisely: every row and every column contains exactly `S/2` ones; no two rows are equal and no two columns are equal; no three consecutive cells of a row, nor three consecutive cells of a column, hold the same value; the cells already filled in keep their value.


## Input Format (facts)

- `size(S)`: the grid has `S` rows (the students `1..S`) and `S` columns (the exercises `1..S`). `S` is even.
- `given(I,J,V)`: cell `(I,J)` is already filled in with `V` (`0` or `1`). A cell without a `given` fact is empty.


## Output Format

`assign(I,J,V)`: one atom for every cell `(I,J)` of the grid (`I` and `J` in `1..S`), where `V` is `1` when exercise `J` is assigned to student `I` and `0` otherwise.

Any solution is accepted.


## Constraints

Instances are guaranteed to satisfy the following constraints:

- `S` is even
- `S` is at least 6
- `S` does not exceed 14
