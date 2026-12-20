# Remote Lights

What the hell!
We ended up in a horror movie, and the Riddler asks us to play a game.

We are in a building with several rooms, each one being a regular square.
Some of the rooms are lit up, and the others are dark.
The Riddler left remote controllers in a few rooms.
Carrying a remote controller from one room to another room flips the state of the light of the latter room, but we must not take a remote controller into a room where there already is one.

We will be free if we find a way to light up all the building, flipping as few lights as possible!

The rules, precisely: the building is a 5x5 grid, and some of its cells are the rooms of the level.
A move carries one remote controller from its room to a horizontally or vertically adjacent room of the level that contains no remote controller; the light of the room it reaches flips (a lit room becomes dark, a dark room becomes lit).
The moves are made one after the other, and after the last move every room of the level must be lit.


## Input Format (facts)

- `room(R,C)`: the cell in row `R` (`1..5`, from top to bottom) and column `C` (`1..5`, from left to right) is a room of the level. Cells without a `room` fact are not part of the level.
- `lit(R,C)`: room `(R,C)` is initially lit. A room without a `lit` fact is initially dark.
- `remote(R,C)`: room `(R,C)` initially contains a remote controller.


## Output Format

`move(K,R,C,R2,C2)`: the `K`-th move carries the remote controller in room `(R,C)` to room `(R2,C2)`. The moves are numbered `1..N`, where `N` is the number of moves, with exactly one atom for each `K` in `1..N`.


## Evaluation

Any sequence of moves satisfying all the rules above is accepted: an optimal (shortest) sequence is not strictly required.
Among accepted solutions, better ones have fewer moves.


## Constraints

Instances are guaranteed to satisfy the following constraints:

- Each instance can be solved with at most 20 moves (but solutions with more than 20 moves are also accepted).
