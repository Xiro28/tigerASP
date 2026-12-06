# RoBeep!

Hello RoBeep!
You have to program a small robot to turn on some light bulbs.
The robot moves in a grid, but cells may be of different heights.

The robot can move forward, turn left, turn right, jump, and *beep* to turn on/off light bulbs.
Its memory is quite limited, and can accommodate only a few instructions.
For the most challenging scenarios, an additional memory slot is provided to store an additional procedure.

In detail, the main procedure of the robot can execute the following actions:

- `nop`, no operation
- `forward`, move one step forward if the reaching cell is at the same height of the starting cell, otherwise the robot doesn't move
- `jump`, move one step forward if the reaching cell is one level below or above the starting cell, otherwise the robot doesn't move
- `right`, to rotate clockwise
- `left`, to rotate counterclockwise
- `beep`, to change the state of the light bulb in the cell hosting the robot, if any
- `subroutine`, to execute the subroutine from the first to the last instruction

The subroutine procedure is made of the same actions above, but it cannot call itself or the main procedure.


## Input Format (facts)

- `grid_size(R,C)`: the grid has `R` rows (`1..R`, from top to bottom) and `C` columns (`1..C`, from left to right).
- `height(R,C,H)`: cell `(R,C)` has height `H` (`H >= 0`). A cell without a `height` fact is a hole, i.e. an unreachable cell.
- `start(R,C,D)`: the robot is initially in cell `(R,C)`, facing direction `D`: `0` for up (towards decreasing row index), `1` for right (towards increasing column index), `2` for down (towards increasing row index), `3` for left (towards decreasing column index).
- `main_size(M)`: the main procedure stores exactly `M` instructions.
- `sub_size(S)`: the subroutine stores exactly `S` instructions (`S = 0` means that there is no subroutine).
- `bulb(R,C)`: cell `(R,C)` is a target cell, containing a light bulb; all light bulbs are initially turned off.


## Output Format

- `main(I,X)`: the `I`-th instruction of the main procedure is action `X`; one atom for every `I` in `1..M`.
- `sub(I,X)`: the `I`-th instruction of the subroutine is action `X`; one atom for every `I` in `1..S`.

`X` is one of the constants `nop`, `forward`, `jump`, `right`, `left`, `beep`, `subroutine` (`subroutine` only in the main procedure).

The robot executes the main procedure once, from the first to the last instruction; each `subroutine` instruction executes the whole subroutine, from the first to the last instruction, and then the main procedure continues with its next instruction. A `forward` or `jump` towards a hole or outside the grid leaves the robot where it is. At the end of the execution, all light bulbs must be turned on.


## Constraints

Instances are guaranteed to satisfy the following constraints:

- `R` and `C` do not exceed 5
- `M` and `S` do not exceed 12
- `T`, the number of light bulbs, does not exceed 4
- the height of cells does not exceed 4
