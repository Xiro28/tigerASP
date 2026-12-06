# Pipes

I don't know if your name is Mario, Luigi or something else, but it's time to dress your plumber suit!

Look at that mess of pipes!
Put them in a proper order so to form a single, closed circuit.

The pipes lie on an `S`x`S` grid, one pipe per cell. Specifically, the following types of pipes are possibly present, represented by a two-digits number:

```
10 ─  LONG PIPE      (open left and right)
11 │  LONG PIPE      (open up and down)
20 ╮  CORNER TUBE    (open left and down)
21 ╯  CORNER TUBE    (open left and up)
22 ╰  CORNER TUBE    (open up and right)
23 ╭  CORNER TUBE    (open right and down)
30 ╶  CLOSED PIPE    (open right)
31 ╷  CLOSED PIPE    (open down)
32 ╴  CLOSED PIPE    (open left)
33 ╵  CLOSED PIPE    (open up)
50 ┬  T PIPE         (open left, right and down)
51 ┤  T PIPE         (open left, up and down)
52 ┴  T PIPE         (open left, right and up)
53 ├  T PIPE         (open right, up and down)
```

Note that the first digit is the actual type of pipe, and the second digit represents the orientation of the pipe.
For example, `10` is a long pipe with horizontal orientation, and `11` is a long pipe with vertical orientation.
The only action you can do on a pipe is *clockwise rotation*, possibly multiple times.
One clockwise rotation increases the orientation digit by one, wrapping around after the last orientation of the type: `10 → 11 → 10`, `20 → 21 → 22 → 23 → 20`, `30 → 31 → 32 → 33 → 30`, `50 → 51 → 52 → 53 → 50`.
For example, rotating `30` two times, a pipe closed on the left and open on the right, turns it to `32`, a pipe closed on the right and open on the left.

Your task is to form a unique closed circuit: after the rotations, every open side of every pipe must face an open side of the orthogonally adjacent pipe (so no open side faces the border of the grid or a closed side of a neighbor), and all pipes must be connected into a single network.


## Input Format (facts)

- `size(S)`: the grid has `S` rows (`1..S`, from top to bottom) and `S` columns (`1..S`, from left to right).
- `pipe(I,J,P)`: cell `(I,J)` holds the pipe with two-digit code `P` (as in the table above). There is one such fact for every cell of the grid.


## Output Format

`rotate(I,J,K)`: one atom for every cell `(I,J)` of the grid, where `K` (from `0` to `3`) is the number of clockwise rotations applied to the pipe in cell `(I,J)`.

After all rotations are applied, the pipes must form a single closed circuit as described above.

Any solution is accepted.


## Constraints

Instances are guaranteed to satisfy the following constraints:

- `S` between 4 and 40
