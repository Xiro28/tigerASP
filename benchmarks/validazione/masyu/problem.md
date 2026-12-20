# Masyu

Your friend Enzo Ferrara is asking for your help to sketch a new speed circuit.

You are given a square grid with some cells containing white or black circles.
The grid is essentially the area hosting the circuit, and circles denote already built grandstands (of two types, straight and curved).
Adjacent cells can be connected (representing a piece of the circuit), no crossing or branches are permitted, and one single loop must be constructed.
Additionally, white circles must be passed through in a straight line, but the loop must turn in the previous and/or the next cell;
black circles must be turned upon and the loop must travel straight through the next and the previous cell.
All white and black circles must be part of the loop.

The rules, precisely:

- A connection joins two horizontally or vertically adjacent cells. Every cell has either no connection or exactly two, and the connected cells form one single closed loop. Cells without connections are not part of the loop.
- A cell with a white circle is on the loop and goes straight through it (its two connections are both horizontal or both vertical); moreover, at least one of the two cells adjacent to it along the loop does not go straight through (it turns).
- A cell with a black circle is on the loop and turns (one horizontal and one vertical connection); moreover, both cells adjacent to it along the loop go straight through, continuing in the direction of the connection that reaches them from the black circle.


## Input Format (facts)

- `size(N)`: the grid has `N` rows (`1..N`, from top to bottom) and `N` columns (`1..N`, from left to right).
- `white(R,C)`: cell `(R,C)` holds a white circle.
- `black(R,C)`: cell `(R,C)` holds a black circle.


## Output Format

`link(R,C,D)`: one atom for every connection of the loop, where `D` is its direction:

- `h` (horizontal): the connection joins cell `(R,C)` and cell `(R,C+1)`;
- `v` (vertical): the connection joins cell `(R,C)` and cell `(R+1,C)`.

The instances have a unique solution.


## Constraints

Instances are guaranteed to satisfy the following constraints:

- `N` between 6 and 41
- between 1 and 300 white circles, and between 1 and 300 black circles
