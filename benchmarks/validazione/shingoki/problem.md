# Shingoki

Once again, your friend Enzo Ferrara is asking for your help to sketch a new speed circuit.

You are given a square grid with some cells containing white or black circles; circles also contain numeric clues.
The grid is essentially the area hosting the circuit, and circles denote already built grandstands (of two types, straight and curved).
Numeric clues are associated with the price of a seat, with the rationale that the higher the price, the farther you should see.
That said, adjacent cells can be connected (representing a piece of the circuit), no crossing or branches are permitted, and one single loop must be constructed, traversing all white and black circles.
Additionally, white circles must be passed through in a straight line, and black circles must be turned upon.
Finally, the numeric clues are the sum of the lengths of the two straight lines going out of the associated circle.

The rules, precisely:

- A connection joins two horizontally or vertically adjacent cells. Every cell has either no connection or exactly two, and the connected cells form one single closed loop. Cells without connections are not part of the loop.
- A cell with a white circle is on the loop and goes straight through it (its two connections are both horizontal or both vertical).
- A cell with a black circle is on the loop and turns (one horizontal and one vertical connection).
- From a circle, the loop leaves in two directions. In each of them, the straight line going out of the circle is the sequence of consecutive connections in that same direction, starting at the circle and ending where the loop turns; its length is its number of connections. The number of the circle is the sum of the lengths of its two straight lines.


## Input Format (facts)

- `size(N)`: the grid has `N` rows (`1..N`, from top to bottom) and `N` columns (`1..N`, from left to right).
- `white(R,C,V)`: cell `(R,C)` holds a white circle with number `V`.
- `black(R,C,V)`: cell `(R,C)` holds a black circle with number `V`.


## Output Format

`link(R,C,D)`: one atom for every connection of the loop, where `D` is its direction:

- `h` (horizontal): the connection joins cell `(R,C)` and cell `(R,C+1)`;
- `v` (vertical): the connection joins cell `(R,C)` and cell `(R+1,C)`.

The instances have a unique solution.


## Constraints

Instances are guaranteed to satisfy the following constraints:

- `N` between 6 and 41
- between 1 and 300 white circles, and between 1 and 300 black circles
