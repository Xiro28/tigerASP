# Water Sort

Water... water everywhere!
Does it remind you of something?

You are given some bottles filled with four shots of *colored water* (pretend it to be water if you are under 21 years old), and some empty bottles.
I don't know if it's the strange smell of this water, or we drunk too much of it, but shots of water of different colors do not mix.
We would like to rearrange those shots so that filled bottles will contain water of the same color.
Can you do it for us?

Each bottle has space for four shots.
You can pour water from a bottle `A` to a different bottle `B` only if `A` is not empty, `B` is not full, and either `B` is empty or the top shot in `B` has the same color of the top shot in `A`.
Moreover, if the top `k` shots of `A` have the same color, all of them are poured on `B` up to the capacity of `B`.
For example, if `A` contains `RED GREEN GREEN GREEN` and `B` contains `YELLOW GREEN`, then after pouring they will respectively contain `RED GREEN` and `YELLOW GREEN GREEN GREEN`, that is, two shots of `GREEN` are poured from `A` to `B`.

At the end, every bottle must be either empty or full with four shots of the same color.


## Input Format (facts)

- `bottles(F,E)`: there are `F` full bottles, numbered `1..F`, and `E` empty bottles, numbered `F+1..F+E`.
- `water(B,P,X)`: in the initial state, the shot at position `P` of bottle `B` has color `X`; positions go from `1` (bottom) to `4` (top). There is one such fact for every position of every full bottle `1..F`.


## Output Format

`pour(K,FROM,TO)`: the `K`-th pour goes from bottle `FROM` to bottle `TO`. The pours are numbered `1..N`, where `N` is the number of pours, with exactly one atom for each `K` in `1..N`.

The sequence of pours, applied in order, must satisfy all rules above, and after the last pour every bottle must be either empty or full with four shots of the same color.

Any solution is accepted.


## Constraints

Instances are guaranteed to satisfy the following constraints:

- `F` between 2 and 5
- `E` between 1 and 3
