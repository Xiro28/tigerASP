# Beer Jugs (Drink Hard 3)

Blue Meth, Blue Sky, Heisenberg Blue...
movie directors often like to adapt scientific (or maybe scientif-ish) concepts in their creations.

You are asked to help some of those fellas, who were impressed by the water jugs riddle in Die Hard 3.

They want to shoot a similar scene, but in a pub, using beer instead of water (obviously, no beer will be wasted, and a drop essentially means that the main actors drink all the beer from a jug).
In order to do the scene as much comical as possible, they ask for the longest sequence of non-repeating configurations that can be achieved using two jugs.

Given the capacities of the two jugs, `A` and `B`, the possible actions are the following:

- `drop_a`, to empty the first jug;
- `drop_b`, to empty the second jug;
- `fill_a`, to fill the first jug;
- `fill_b`, to fill the second jug;
- `a_to_b`, to pour the second jug with the content of the first jug (either until the second jug is full, or until the first jug is empty);
- `b_to_a`, to pour the first jug with the content of the second jug (either until the first jug is full, or until the second jug is empty).

Note that they don't care if the final configuration can be achieved with a shorter sequence...
no one will note, they'll all be drunk for a while anyway.


## Input Format (facts)

- `jugs(A,B)`: the first jug has capacity `A` and the second jug has capacity `B`.


## Output Format

`action(T,X)`: the `T`-th action of the sequence is `X`, one of the constants `drop_a`, `drop_b`, `fill_a`, `fill_b`, `a_to_b`, `b_to_a`. The actions are numbered `1..N`, where `N` is the number of actions, with exactly one atom for each `T` in `1..N`.

Both jugs are initially empty, and the actions are applied in order starting from this configuration. A configuration is the pair of amounts of beer in the first and in the second jug; the configurations of the sequence (the initial one and the one after each action) must all be different. The sequence has at most 70 actions.


## Evaluation

Any sequence of actions satisfying all the rules above is accepted: an optimal (longest) sequence is not strictly required.
Among accepted solutions, better ones have longer sequences of actions.


## Constraints

Instances are guaranteed to satisfy the following constraints:

- `A` and `B` don't exceed 20
- one between `A` and `B` is odd, and one of them is even
- the longest sequence doesn't exceed 70
