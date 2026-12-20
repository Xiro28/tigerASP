# City Lifelines

A violent storm has crippled the city.
Emergency Command must dispatch relief convoys from several depots to several hospitals scattered across the area.

The city's street map is provided as a graph: vertices represent intersections, and edges represent streets.

Each convoy must travel along a **clear, simple path** from its assigned depot to its hospital.
However, the streets are so damaged and narrow that **no two convoys can use the same street** (if they do, both will be trapped in the debris).

Not every depot–hospital request can necessarily be served.
You may choose which pairs to serve.
Your task is to select the maximum number of pairs and assign to each a route such that:

- every route is a simple path between its depot and hospital (it never visits an intersection twice), and
- no street is used by more than one route (streets are two-way: a street is used by a route whichever direction the route travels it).

**Goal:** Serve as many depot–hospital pairs as possible using **edge-disjoint routes**. Any one of the optimal solutions is accepted; non-optimal solutions are not.


## Input Format (facts)

- `intersections(N)`: the intersections are labeled `1..N`.
- `street(U,V)`: there is a two-way street between intersections `U` and `V`.
- `request(I,A,B)`: the `I`-th request (`I` from 1 to the number of requests) asks to send a convoy from the depot at intersection `A` to the hospital at intersection `B`.


## Output Format

`route(I,U,V)`: request `I` is served, and its route travels the street between `U` and `V`, from `U` to `V`. For every served request, its `route` atoms form one simple path from its depot to its hospital; a request without `route` atoms is not served.


## Constraints

Instances are guaranteed to satisfy the following constraints:

- `N` does not exceed 196
- the number of streets does not exceed 220
- the number of requests does not exceed 34
