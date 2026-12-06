# Ball Sort

Balls... balls everywhere!
Someone messed up with your precious golf balls, and now they are all mixed in colors.
This doesn't satisfy your sense of order, so you have to rearrange them in your containers, ie. bottles with space for four balls.
You will be satisfied when balls of the same color will be in the same bottle.

Don't be hasty!
Your balls are so precious that you are going to move one ball at time.
Luckily, you have some extra bottles to help you in the process, but you must avoid to move a ball on top of a ball of different color.
Remember that each bottle has space for no more than four balls!

Precisely, a move takes the top ball of a bottle `FROM` and puts it on top of the balls in a different bottle `TO`, and it is allowed only if:

- bottle `FROM` is not empty;
- bottle `TO` contains fewer than four balls;
- bottle `TO` is empty, or its top ball has the same color as the moved ball.

At the end, every bottle must be either empty or full with four balls of the same color.


## Input Format (facts)

- `bottles(F,E)`: there are `F` full bottles, numbered `1..F`, and `E` empty bottles, numbered `F+1..F+E`.
- `ball(B,P,X)`: in the initial state, the ball at position `P` of bottle `B` has color `X`; positions go from `1` (bottom) to `4` (top). There is one such fact for every position of every full bottle `1..F`.


## Output Format

`move(K,FROM,TO)`: the `K`-th move takes the top ball of bottle `FROM` and puts it on top of bottle `TO`. The moves are numbered `1..N`, where `N` is the number of moves, with exactly one atom for each `K` in `1..N`.

The sequence of moves, applied in order, must satisfy all rules above, and after the last move every bottle must be either empty or full with four balls of the same color.

Any solution is accepted.


## Constraints

Instances are guaranteed to satisfy the following constraints:

- `F` between 4 and 7
- `E` fixed to 2
