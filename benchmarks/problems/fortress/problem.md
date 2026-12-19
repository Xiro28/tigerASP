# Fortress

Hello Great Builder!
Your mission is to build some walls to protect a few point-of-interests on a given map.
Each point-of-interest requires some area free-of-walls in order to be functional (for example, barracks require more space than houses).
Building walls is expensive, so the amount of walls must be minimized.
Moreover, we don't really care about locations that are not point-of-interests, as they possibly host people who are not sympathetic to our cause...
at the end of the day, better if they are left to their fate out of our walls!

The map comprises `R`x`C` cells, some of them marked with a positive integer `D` to denote a point-of-interest that requires `D` free-of-walls cells around them;
more specifically, no path of length `D` (Manhattan distance) originating from the point-of-interest can include walls, that is, no cell at Manhattan distance less than `D` from the point-of-interest can hold a wall.
All point-of-interests must be inside the perimeter of the walls, the number of walls must be minimized, and as a second optimization criterion we prefer to minimize the amount of cells inside the perimeter of the walls.


## Input Format (facts)

- `grid_size(R,C)`: the map has `R` rows (`1..R`, from top to bottom) and `C` columns (`1..C`, from left to right).
- `poi(R,C,D)`: cell `(R,C)` is a point-of-interest that requires `D` free-of-walls cells around it (`D > 0`). A cell without a `poi` fact is an ordinary cell.


## Output Format

`wall(R,C)`: one atom for every cell `(R,C)` that holds a wall.

The walls must satisfy all rules:

- Walls are built only on ordinary cells (never on a point-of-interest).
- No wall is at Manhattan distance less than `D` from a point-of-interest that requires `D` free-of-walls cells.
- A cell without a wall is outside the perimeter of the walls if it lies on the border of the map, or if it is orthogonally adjacent (up, down, left, right) to a cell without a wall that is outside the perimeter; every other cell without a wall is inside the perimeter. Every point-of-interest must be inside the perimeter.


## Evaluation

A wrong answer (walls that break a rule above) scores nothing.
A valid answer scores only if no better one is known: better ones have fewer walls and, for the same number of walls, fewer cells inside the perimeter of the walls.
Stated differently, an optimal solution is not strictly required, but the point goes to the best solution: a valid set of walls that is worse than the best known scores nothing.


## Constraints

Instances are guaranteed to satisfy the following constraints:

- `R` and `C` do not exceed 60
- `D` does not exceed 8
- no point-of-interest in the first and last 8 rows and columns
