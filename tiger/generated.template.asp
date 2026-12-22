__template__("@dumbo/tree centroids").
    __doc__(
        "Compute, for each node of the tree `node/1`, `link/2`, the size of the largest piece left when the node is removed (`largest_piece(Node,Size)`), and the centroids (`centroid/1`): the nodes whose largest piece has at most half of the nodes (2*Size <= N).",
        "`link/2` gives each edge in one direction or both; the tree must be connected, with N-1 edges. The tree is rooted at its smallest node and each subtree is counted through the descendants, so grounding grows with N times the depth (fine for thousands of nodes, not for a long path of 10^5). For another bound on the pieces use `largest_piece/2` directly."
    ).
    __topic__("graphs").
    __input__(node, 1, "the nodes of the tree").
    __input__(link, 2, "the edges of the tree, in one direction or both").
    __output__(largest_piece, 2, "(Node,Size): the largest piece left when Node is removed has Size nodes").
    __output__(centroid, 1, "the nodes whose largest piece has at most half of the nodes").

    __example__.
        town(a;b;c;d;e). road(a,b). road(b,c). road(c,d). road(d,e).
        __apply_template__("@dumbo/tree centroids", (node, town), (link, road), (centroid, hub)).
        __project__(hub).
        __expect_model__(hub(c)).
    __end_example__.

    __test__("two centroids").
        n(1..4). e(1,2). e(2,3). e(3,4).
        __apply_template__("@dumbo/tree centroids", (node, n), (link, e)).
        __project__(centroid, largest_piece).
        __expect_model__(centroid(2), centroid(3), largest_piece(1,3), largest_piece(2,2), largest_piece(3,2), largest_piece(4,3)).
    __end_test__.

    __test__("a star, edges in both directions").
        n(0..4). e(0,1..4). e(1..4,0).
        __apply_template__("@dumbo/tree centroids", (node, n), (link, e)).
        __project__(centroid).
        __expect_model__(centroid(0)).
    __end_test__.

    __test__("a single node").
        n(7).
        __apply_template__("@dumbo/tree centroids", (node, n), (link, e)).
        __project__(centroid, largest_piece).
        __expect_model__(centroid(7), largest_piece(7,0)).
    __end_test__.

    __edge(X,Y) :- link(X,Y).
    __edge(Y,X) :- link(X,Y).
    __n(N) :- N = #count{X : node(X)}.
    __root(R) :- R = #min{X : node(X)}, node(R).
    __parent(Y,X) :- __root(X), __edge(X,Y).
    __parent(Z,Y) :- __parent(Y,X), __edge(Y,Z), Z != X.
    __below(X,X) :- node(X).
    __below(X,Z) :- __below(X,Y), __parent(Z,Y).
    __size(X,S) :- node(X), S = #count{Y : __below(X,Y)}.
    __piece(X,Y,S) :- __parent(Y,X), __size(Y,S).
    __piece(X,up,N-S) :- __parent(X,_), __size(X,S), __n(N).
    largest_piece(X,M) :- node(X), M = #max{0; S,Y : __piece(X,Y,S)}.
    centroid(X) :- largest_piece(X,M), __n(N), 2*M <= N.
__end__.

__template__("@dumbo/undirected forest").
    __doc__(
        "Require the undirected graph `edge/2` to have no cycle (a forest); `edge/2` can be guessed.",
        "Each edge is given once (in either direction); a self-loop is a cycle, and the same edge in both directions counts once. The check orients each edge with at most one parent per node and no directed cycle: the orientation is a local guess, so one forest has an answer set for each choice of roots (project on the edges to count forests). For directed graphs see `@dumbo/acyclic graph`."
    ).
    __topic__("graphs").
    __input__(edge, 2, "the edges, (A,B) for an edge between A and B").

    __example__.
        shelf(1..4).
        { bracket(A,B) : shelf(A), shelf(B), A < B }.
        :- #count{A,B : bracket(A,B)} != 3.
        :- bracket(1,2), bracket(2,3), bracket(1,3).
        __apply_template__("@dumbo/undirected forest", (edge, bracket)).
        __expect__(sat).
    __end_example__.

    __test__("a triangle is a cycle").
        e(a,b). e(b,c). e(c,a).
        __apply_template__("@dumbo/undirected forest", (edge, e)).
        __expect__(unsat).
    __end_test__.

    __test__("a square with a tail is a cycle").
        e(1,2). e(2,3). e(3,4). e(4,1). e(4,5).
        __apply_template__("@dumbo/undirected forest", (edge, e)).
        __expect__(unsat).
    __end_test__.

    __test__("two trees, one edge given both ways").
        e(1,2). e(2,1). e(2,3). e(4,5).
        __apply_template__("@dumbo/undirected forest", (edge, e)).
        __expect__(sat).
    __end_test__.

    __test__("a self-loop").
        e(1,1).
        __apply_template__("@dumbo/undirected forest", (edge, e)).
        __expect__(unsat).
    __end_test__.

    :- edge(X,X).
    __e(X,Y) :- edge(X,Y), X < Y.
    __e(X,Y) :- edge(Y,X), X < Y.
    { __link(X,Y); __link(Y,X) } = 1 :- __e(X,Y).
    :- __link(_,Y), #count{X : __link(X,Y)} > 1.
    __apply_template__("@dumbo/acyclic graph", (link, __link)).
__end__.

__template__("@dumbo/cells enclosed in grid").
    __doc__(
        "Split the open cells of the grid `grid/2` (those not in `wall/2`) into the cells connected to the border of the grid through orthogonally adjacent open cells (`outside/2`) and the others, enclosed by walls (`inside/2`).",
        "`wall/2` can be guessed (e.g. to build an enclosure: `:- target(R,C), not inside(R,C).`). A border cell is a cell of `grid/2` with fewer than 4 orthogonal neighbours in it, so the grid need not be a rectangle; walls outside the grid are ignored."
    ).
    __topic__("grids").
    __input__(grid, 2, "(Row,Col) of the cells of the grid").
    __input__(wall, 2, "(Row,Col) of the cells that block").
    __output__(outside, 2, "(Row,Col) of the open cells connected to the border").
    __output__(inside, 2, "(Row,Col) of the open cells enclosed by walls").

    __example__.
        field(1..4,1..4).
        fence(1,2). fence(2,1). fence(2,3). fence(3,2).
        __apply_template__("@dumbo/cells enclosed in grid", (grid, field), (wall, fence), (inside, pen)).
        __project__(pen).
        __expect_model__(pen(2,2)).
    __end_example__.

    __test__("a gap in the walls").
        g(1..3,1..3). w(1,2). w(2,1). w(2,3).
        __apply_template__("@dumbo/cells enclosed in grid", (grid, g), (wall, w)).
        __project__(inside).
        __expect_model__.
    __end_test__.

    __test__("every cell of a grid with no walls is outside").
        g(1..2,1..2).
        __apply_template__("@dumbo/cells enclosed in grid", (grid, g), (wall, w)).
        __expect_model__(g(1,1), g(1,2), g(2,1), g(2,2), outside(1,1), outside(1,2), outside(2,1), outside(2,2)).
    __end_test__.

    __apply_template__("@dumbo/adjacent grid cells", (adjacent, __adjacent)).
    __border(R,C) :- grid(R,C), #count{R',C' : __adjacent(R,C,R',C')} < 4.
    outside(R,C) :- __border(R,C), not wall(R,C).
    outside(R',C') :- outside(R,C), __adjacent(R,C,R',C'), not wall(R',C').
    inside(R,C) :- grid(R,C), not wall(R,C), not outside(R,C).
__end__.

__template__("@dumbo/no repeated state").
    __doc__(
        "Require the states at different time steps to differ: no two time steps of `time/1` have the same values of the fluents (`value(Fluent,Value,T)`).",
        "Use it to forbid loops in a plan (a shortest plan never repeats a state). `value/3` is the output of `@dumbo/inertia of multi-valued fluents`; for fluents that are true or false give `value(F,true,T)` for each `holds(F,T)` (absent means false). Grounding grows with the square of the number of time steps."
    ).
    __topic__("planning").
    __input__(time, 1, "the time steps").
    __input__(value, 3, "(Fluent,Value,T): the value of Fluent at T").

    __example__.
        time(0..2).
        { at(robot,R,T) : room(R) } = 1 :- time(T). room(hall;kitchen).
        value(F,V,T) :- at(F,V,T).
        __apply_template__("@dumbo/no repeated state").
        __expect__(unsat).
    __end_example__.

    __test__("all states differ").
        time(0..2). value(x,0,0). value(x,1,1). value(x,2,2). value(y,0,0..2).
        __apply_template__("@dumbo/no repeated state").
        __expect__(sat).
    __end_test__.

    __test__("a fluent missing at one step makes the states differ").
        time(0..1). value(x,0,0). value(x,0,1). value(y,true,0).
        __apply_template__("@dumbo/no repeated state").
        __expect__(sat).
    __end_test__.

    __test__("a state repeated after a different one").
        time(0..2). value(x,0,0). value(x,1,1). value(x,0,2).
        __apply_template__("@dumbo/no repeated state").
        __expect__(unsat).
    __end_test__.

    __differ(T1,T2) :- value(F,V,T1), time(T2), T1 != T2, not value(F,V,T2).
    :- time(T1), time(T2), T1 < T2, not __differ(T1,T2), not __differ(T2,T1).
__end__.

__template__("@dumbo/running total along sequence").
    __doc__(
        "Compute the running total of each sequence: `total(Sequence,Pos,Sum)` is the sum of the values (`value(Sequence,Pos,V)`) at the positions up to Pos.",
        "There is a total at every position of `position/1` (0 before the first value). Values and positions can be guessed (e.g. the order in which items are revealed). With `@dumbo/argmax per group` on the totals at a position, the leaders after each step. Grounding grows with the square of the number of positions."
    ).
    __topic__("ordering").
    __input__(position, 1, "the positions").
    __input__(value, 3, "(Sequence,Pos,Value), integer values").
    __output__(total, 3, "(Sequence,Pos,Sum of the values at positions up to Pos)").

    __example__.
        day(1..3).
        sale(shop,1,5). sale(shop,3,2). sale(kiosk,2,4).
        __apply_template__("@dumbo/running total along sequence", (position, day), (value, sale), (total, so_far)).
        __project__(so_far).
        __expect_model__(so_far(shop,1,5), so_far(shop,2,5), so_far(shop,3,7), so_far(kiosk,1,0), so_far(kiosk,2,4), so_far(kiosk,3,4)).
    __end_example__.

    __test__("negative values").
        p(1..2). v(s,1,3). v(s,2,-5).
        __apply_template__("@dumbo/running total along sequence", (position, p), (value, v)).
        __project__(total).
        __expect_model__(total(s,1,3), total(s,2,-2)).
    __end_test__.

    __sequence(S) :- value(S,_,_).
    total(S,P,T) :- __sequence(S), position(P), T = #sum{V,Q : value(S,Q,V), Q <= P}.
__end__.

__template__("@dumbo/rectangular regions of grid cells").
    __doc__(
        "Require every region of the cells in `cell/2` (a maximal set of orthogonally adjacent cells) to be a filled rectangle.",
        "`cell/2` can be guessed. The check is local: a region is a rectangle exactly when no 2x2 window of the plane holds 3 of its cells, so it grounds a constraint per window. Apply it once for each class of cells (each colour, each kind) that must form rectangles."
    ).
    __topic__("grids").
    __input__(cell, 2, "(Row,Col) of the cells whose regions must be rectangles").

    __example__.
        cell(1..2,1..3).
        { tile(R,C) : cell(R,C) }.
        tile(1,1). tile(2,3).
        :- #count{R,C : tile(R,C)} != 4.
        __apply_template__("@dumbo/rectangular regions of grid cells", (cell, tile)).
        __expect__(sat).
    __end_example__.

    __test__("an L shape").
        c(1,1). c(2,1). c(2,2).
        __apply_template__("@dumbo/rectangular regions of grid cells", (cell, c)).
        __expect__(unsat).
    __end_test__.

    __test__("two rectangles touching at a corner").
        c(1,1). c(1,2). c(2,3). c(3,3).
        __apply_template__("@dumbo/rectangular regions of grid cells", (cell, c)).
        __expect__(sat).
    __end_test__.

    __test__("a ring is not a rectangle").
        c(1,1..3). c(3,1..3). c(2,1). c(2,3).
        __apply_template__("@dumbo/rectangular regions of grid cells", (cell, c)).
        __expect__(unsat).
    __end_test__.

    __d(0..1).
    __window(R-DR,C-DC) :- cell(R,C), __d(DR), __d(DC).
    :- __window(R,C), #count{DR,DC : cell(R+DR,C+DC), __d(DR), __d(DC)} = 3.
__end__.
