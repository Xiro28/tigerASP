# Buttons and Scissors

Your friend Giorgio Arcani is asking for your help, again!

He received a supply of buttons attached to patches, and now someone has to cut them out in order to complete some very expensive suits.
If that weren't enough, buttons in the same patch are also of mixed color, and therefore they must be properly separated after detaching.

Giorgio has no time to waste!
Find a way to detach buttons of the same color with a cut on cardinal directions or along diagonals.
A cut must involve at least two buttons, and all buttons along the cut are detached, so they must have the same color.

The patch is an `S`x`S` grid with a button in every cell. Cuts are made one after the other:

- A cut goes from a button in cell `(I1,J1)` to a different button in cell `(I2,J2)` along a straight line that is horizontal (same row), vertical (same column) or diagonal (`|I1-I2| = |J1-J2|`).
- Both end cells of the cut must still hold a button (not yet detached), and the two end buttons must have the same color.
- Every cell strictly between the two ends along the line must either be empty (its button was detached by an earlier cut) or hold a button of the same color as the end buttons.
- All buttons on the cut (the two ends and the buttons between them) are detached, and their cells become empty.

Given a patch with buttons, can you find a sequence of cuts that detaches all buttons?


## Input Format (facts)

- `size(S)`: the patch has `S` rows (`1..S`, from top to bottom) and `S` columns (`1..S`, from left to right).
- `colors(C)`: the buttons have colors `1..C`.
- `button(I,J,X)`: the button in cell `(I,J)` has color `X`. There is one such fact for every cell of the patch.


## Output Format

`cut(K,I1,J1,I2,J2)`: the `K`-th cut goes from cell `(I1,J1)` to cell `(I2,J2)`. The cuts are numbered `1..N`, where `N` is the number of cuts, with exactly one atom for each `K` in `1..N`.

The sequence of cuts, applied in order, must satisfy all rules above, and after the last cut no button may be left on the patch.

Any solution is accepted.


## Constraints

Instances are guaranteed to satisfy the following constraints:

- `S` between 5 and 7
- `C` between 5 and 6
